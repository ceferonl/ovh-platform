# SPDX-License-Identifier: MPL-2.0
import uuid
from collections.abc import Sequence

import dagster as dg
import pytest
from dagster import DagsterInstance, EventLogRecord
from dagster._core.definitions.assets.graph.base_asset_graph import BaseAssetGraph
from openlineage.client.generated.base import RunEvent
from tests.delivery.fakes import ROUTE

from srdp.delivery.lineage_sensor import (
    DeliveryLineageError,
    delivery_lineage_events,
    make_delivery_lineage_sensor,
)
from srdp.delivery.model import DeliveryLineageSettings, make_delivery_assets

CE_ID = "3417c8a5-1430-48af-badb-9518dc7ccccb:gold/roster"
OTHER_CE_ID = "4417c8a5-1430-48af-badb-9518dc7ccccb:gold/roster"
SETTINGS = DeliveryLineageSettings(
    sftp_lineage_namespace="sftp://receiver.example.test:2222",
    oeapi_lineage_namespace="https://api.example.test",
)
UPSTREAM_SPEC = dg.AssetSpec(
    ROUTE.upstream_asset_key,
    metadata={"openlineage/namespace": "postgres://db.example.test:5432", "openlineage/name": "store.public.roster"},
)
TABLE_SPEC = dg.AssetSpec(["gold", "roster"])
DEFS = dg.Definitions(assets=[UPSTREAM_SPEC, *make_delivery_assets(ROUTE, SETTINGS)])


def _graph() -> BaseAssetGraph:
    return DEFS.resolve_asset_graph()


def _deliver(dagster_instance: DagsterInstance, ce_id: str) -> None:
    metadata = {"edu/ce_id": dg.MetadataValue.text(ce_id), "dagster/row_count": dg.MetadataValue.int(1)}
    dagster_instance.report_runless_asset_event(
        dg.AssetMaterialization(asset_key=ROUTE.delivery_asset_key, metadata=metadata)
    )


def _records(dagster_instance: DagsterInstance) -> Sequence[EventLogRecord]:
    return dagster_instance.fetch_materializations(ROUTE.delivery_asset_key, limit=10, ascending=True).records


def _tick(dagster_instance: DagsterInstance, emit, cursor: str | None = None) -> dg.SensorResult:
    sensor = make_delivery_lineage_sensor(ROUTE, emit, "iceberg")
    context = dg.build_sensor_context(
        instance=dagster_instance, cursor=cursor, repository_def=DEFS.get_repository_def()
    )
    return sensor(context)


def test_two_events_per_delivery(dagster_instance):
    """One delivery gives the API job event and the delivery job event."""
    _deliver(dagster_instance, CE_ID)
    (record,) = _records(dagster_instance)

    api, delivery = delivery_lineage_events(record, _graph(), ROUTE, "ducklake")

    assert (api.job.name, delivery.job.name) == ("roster_api/students", "edu/roster_delivery")
    assert [(i.namespace, i.name) for i in api.inputs] == [("postgres://db.example.test:5432", "store.public.roster")]
    assert [(o.namespace, o.name) for o in api.outputs] == [("https://api.example.test", "/students")]
    assert [(i.namespace, i.name) for i in delivery.inputs] == [("https://api.example.test", "/students")]
    assert [(o.namespace, o.name) for o in delivery.outputs] == [("sftp://receiver.example.test:2222", "/upload/edu")]
    assert delivery.outputs[0].outputFacets["outputStatistics"].rowCount == 1
    assert (api.job.namespace, api.eventType.value, api.eventTime) == ("srdp", "COMPLETE", delivery.eventTime)


def test_run_id_follows_gold_ce_id(dagster_instance):
    """Both run ids derive from edu/ce_id and their asset key."""
    _deliver(dagster_instance, CE_ID)
    (record,) = _records(dagster_instance)

    api, delivery = delivery_lineage_events(record, _graph(), ROUTE, "ducklake")

    assert api.run.runId == str(uuid.uuid5(uuid.NAMESPACE_URL, f"{CE_ID}:roster_api/students"))
    assert delivery.run.runId == str(uuid.uuid5(uuid.NAMESPACE_URL, f"{CE_ID}:edu/roster_delivery"))


def test_sensor_reads_every_delivery_in_order(dagster_instance):
    """Two deliveries between ticks give four events, oldest first, and the last storage id as cursor."""
    _deliver(dagster_instance, CE_ID)
    _deliver(dagster_instance, OTHER_CE_ID)
    last_storage_id = _records(dagster_instance)[-1].storage_id
    emitted: list[RunEvent] = []

    result = _tick(dagster_instance, emitted.append)

    assert [e.job.name for e in emitted] == ["roster_api/students", "edu/roster_delivery"] * 2
    assert emitted[0].run.runId == lineage_id(CE_ID, "roster_api/students")
    assert emitted[2].run.runId == lineage_id(OTHER_CE_ID, "roster_api/students")
    assert result.cursor == str(last_storage_id)


def test_sensor_skips_deliveries_before_cursor(dagster_instance):
    """A tick with the cursor of the last delivery emits nothing and keeps the cursor."""
    _deliver(dagster_instance, CE_ID)
    cursor = str(_records(dagster_instance)[-1].storage_id)
    emitted: list[RunEvent] = []

    result = _tick(dagster_instance, emitted.append, cursor)

    assert emitted == []
    assert result.cursor == cursor


def test_sensor_properties():
    """The sensor runs by default, every 30 seconds, under the name of the route."""
    sensor = make_delivery_lineage_sensor(ROUTE, lambda _event: None, "ducklake")

    assert sensor.name == "edu_lineage_sensor"
    assert sensor.minimum_interval_seconds == 30
    assert sensor.default_status == dg.DefaultSensorStatus.RUNNING


def test_materialization_without_ce_id_fails(dagster_instance):
    """A materialization without <prefix>/ce_id names the missing key."""
    dagster_instance.report_runless_asset_event(dg.AssetMaterialization(asset_key=ROUTE.delivery_asset_key))

    with pytest.raises(DeliveryLineageError, match="edu/ce_id"):
        _tick(dagster_instance, lambda _event: None)


def test_sensor_uses_given_namespace(dagster_instance):
    """A lake table parent of the API asset gets the namespace that the sensor received."""
    api, delivery = make_delivery_assets(ROUTE.model_copy(update={"upstream_asset_key": TABLE_SPEC.key}), SETTINGS)
    repository = dg.Definitions(assets=[TABLE_SPEC, api, delivery]).get_repository_def()
    _deliver(dagster_instance, CE_ID)
    emitted: list[RunEvent] = []

    sensor = make_delivery_lineage_sensor(ROUTE, emitted.append, "iceberg")
    sensor(dg.build_sensor_context(instance=dagster_instance, repository_def=repository))

    assert [i.namespace for i in emitted[0].inputs] == ["iceberg"]


def test_emit_failure_names_ce_id(dagster_instance):
    """A failing emit raises DeliveryLineageError with the ce_id."""
    _deliver(dagster_instance, CE_ID)

    def failing_emit(_event: RunEvent) -> None:
        msg = "marquez down"
        raise ConnectionError(msg)

    with pytest.raises(DeliveryLineageError, match=CE_ID) as raised:
        _tick(dagster_instance, failing_emit)
    assert isinstance(raised.value.__cause__, ConnectionError)


def lineage_id(ce_id: str, asset: str) -> str:
    """Return the expected lineage run id."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{ce_id}:{asset}"))
