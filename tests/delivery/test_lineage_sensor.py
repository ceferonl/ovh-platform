# SPDX-License-Identifier: MPL-2.0
import uuid
from collections.abc import Iterator, Sequence

import dagster as dg
import pytest
from dagster import DagsterInstance, EventLogRecord
from dagster._core.definitions.assets.graph.base_asset_graph import BaseAssetGraph
from openlineage.client.generated.base import RunEvent

from etl.gold_ods import ODS_ASSET_KEY
from etl.uc3 import DELIVERY_ASSET_KEY, make_uc3_assets
from srdp.delivery.lineage_sensor import (
    LINEAGE_SENSOR_NAME,
    Uc3LineageError,
    delivery_lineage_events,
    make_uc3_lineage_sensor,
)
from srdp.delivery.model import Uc3LineageSettings

CE_ID = "3417c8a5-1430-48af-badb-9518dc7ccccb:gold/hr_employee"
OTHER_CE_ID = "4417c8a5-1430-48af-badb-9518dc7ccccb:gold/hr_employee"
SETTINGS = Uc3LineageSettings(
    sftp_lineage_namespace="sftp://uc3-sftp-receiver:2222",
    oeapi_lineage_namespace="https://api.example.test",
)
ODS_SPEC = dg.AssetSpec(
    ODS_ASSET_KEY,
    metadata={"openlineage/namespace": "postgres://postgres:5432", "openlineage/name": "ods.public.hr_employee"},
)
DEFS = dg.Definitions(assets=[ODS_SPEC, *make_uc3_assets(SETTINGS)])


@pytest.fixture
def instance() -> Iterator[DagsterInstance]:
    """An ephemeral Dagster instance that is closed after the test."""
    with DagsterInstance.ephemeral() as ephemeral:
        yield ephemeral


def _graph() -> BaseAssetGraph:
    return DEFS.resolve_asset_graph()


def _deliver(instance: DagsterInstance, ce_id: str) -> None:
    metadata = {"uc3/ce_id": dg.MetadataValue.text(ce_id), "dagster/row_count": dg.MetadataValue.int(1)}
    instance.report_runless_asset_event(dg.AssetMaterialization(asset_key=DELIVERY_ASSET_KEY, metadata=metadata))


def _records(instance: DagsterInstance) -> Sequence[EventLogRecord]:
    return instance.fetch_materializations(DELIVERY_ASSET_KEY, limit=10, ascending=True).records


def _tick(instance: DagsterInstance, emit, cursor: str | None = None) -> dg.SensorResult:
    sensor = make_uc3_lineage_sensor(emit)
    context = dg.build_sensor_context(instance=instance, cursor=cursor, repository_def=DEFS.get_repository_def())
    return sensor(context)


def test_two_events_per_delivery(instance):
    """One delivery gives the API job event and the delivery job event."""
    _deliver(instance, CE_ID)
    (record,) = _records(instance)

    api, delivery = delivery_lineage_events(record, _graph(), "ducklake")

    assert (api.job.name, delivery.job.name) == ("oeapi/oeapi_persons", "uc3/hr_csv_delivery")
    assert [(i.namespace, i.name) for i in api.inputs] == [("postgres://postgres:5432", "ods.public.hr_employee")]
    assert [(o.namespace, o.name) for o in api.outputs] == [("https://api.example.test", "/persons")]
    assert [(i.namespace, i.name) for i in delivery.inputs] == [("https://api.example.test", "/persons")]
    assert [(o.namespace, o.name) for o in delivery.outputs] == [("sftp://uc3-sftp-receiver:2222", "/upload/hr")]
    assert delivery.outputs[0].outputFacets["outputStatistics"].rowCount == 1
    assert (api.job.namespace, api.eventType.value, api.eventTime) == ("srdp", "COMPLETE", delivery.eventTime)


def test_run_id_follows_gold_ce_id(instance):
    """Both run ids derive from uc3/ce_id and their asset key."""
    _deliver(instance, CE_ID)
    (record,) = _records(instance)

    api, delivery = delivery_lineage_events(record, _graph(), "ducklake")

    assert api.run.runId == str(uuid.uuid5(uuid.NAMESPACE_URL, f"{CE_ID}:oeapi/oeapi_persons"))
    assert delivery.run.runId == str(uuid.uuid5(uuid.NAMESPACE_URL, f"{CE_ID}:uc3/hr_csv_delivery"))


def test_sensor_reads_every_delivery_in_order(instance):
    """Two deliveries between ticks give four events, oldest first, and the last storage id as cursor."""
    _deliver(instance, CE_ID)
    _deliver(instance, OTHER_CE_ID)
    last_storage_id = _records(instance)[-1].storage_id
    emitted: list[RunEvent] = []

    result = _tick(instance, emitted.append)

    assert [e.job.name for e in emitted] == ["oeapi/oeapi_persons", "uc3/hr_csv_delivery"] * 2
    assert emitted[0].run.runId == lineage_id(CE_ID, "oeapi/oeapi_persons")
    assert emitted[2].run.runId == lineage_id(OTHER_CE_ID, "oeapi/oeapi_persons")
    assert result.cursor == str(last_storage_id)


def test_sensor_skips_deliveries_before_cursor(instance):
    """A tick with the cursor of the last delivery emits nothing and keeps the cursor."""
    _deliver(instance, CE_ID)
    cursor = str(_records(instance)[-1].storage_id)
    emitted: list[RunEvent] = []

    result = _tick(instance, emitted.append, cursor)

    assert emitted == []
    assert result.cursor == cursor


def test_sensor_properties():
    """The sensor runs by default, every 30 seconds, under its fixed name."""
    sensor = make_uc3_lineage_sensor(lambda _event: None)

    assert sensor.name == LINEAGE_SENSOR_NAME == "uc3_lineage_sensor"
    assert sensor.minimum_interval_seconds == 30
    assert sensor.default_status == dg.DefaultSensorStatus.RUNNING


def test_emit_failure_names_ce_id(instance):
    """A failing emit raises Uc3LineageError with the ce_id."""
    _deliver(instance, CE_ID)

    def failing_emit(_event: RunEvent) -> None:
        msg = "marquez down"
        raise ConnectionError(msg)

    with pytest.raises(Uc3LineageError, match=CE_ID) as raised:
        _tick(instance, failing_emit)
    assert isinstance(raised.value.__cause__, ConnectionError)


def lineage_id(ce_id: str, asset: str) -> str:
    """Return the expected lineage run id."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{ce_id}:{asset}"))
