# SPDX-License-Identifier: MPL-2.0
"""Delivery lineage sensor: turns each delivery materialization into OpenLineage events for Marquez.

The sensor (see ``make_delivery_lineage_sensor``) reads the runless materializations of the
delivery asset. The cursor is the last ``storage_id`` read.
"""

from collections.abc import Callable
from datetime import UTC, datetime

import dagster as dg
from dagster import EventLogRecord
from dagster._core.definitions.assets.graph.base_asset_graph import BaseAssetGraph
from openlineage.client.event_v2 import InputDataset, Job, OutputDataset, Run, RunEvent, RunState

from srdp.delivery.model import SENSOR_INTERVAL_SECONDS, DeliveryRoute
from srdp.lineage.openlineage_bridge import (
    OPENLINEAGE_PRODUCER,
    dataset_identity,
    lineage_run_id,
    materialization_events,
)

FETCH_LIMIT = 25
JOB_NAMESPACE = "srdp"


class DeliveryLineageError(RuntimeError):
    """Sending the lineage of one delivery failed. The message names the ``ce_id``."""


def _ce_id(record: EventLogRecord, route: DeliveryRoute) -> str:
    """Read ``<prefix>/ce_id`` from the materialization of a record."""
    key = f"{route.metadata_prefix}/ce_id"
    materialization = record.asset_materialization
    value = None if materialization is None else materialization.metadata.get(key)
    if value is None:
        msg = f"materialization {record.storage_id} of {route.delivery_asset_key.to_user_string()} has no {key}"
        raise DeliveryLineageError(msg)
    return str(value.value)


def delivery_lineage_events(
    record: EventLogRecord, asset_graph: BaseAssetGraph, route: DeliveryRoute, namespace: str
) -> list[RunEvent]:
    """Build the two OpenLineage events of one delivery.

    Args:
        record: The materialization record of the delivery asset.
        asset_graph: Gives the parents and dataset identity of the API and delivery assets.
        route: The API asset, the delivery asset and the metadata prefix.
        namespace: The lineage namespace of the lake tables.

    Returns:
        The COMPLETE event of the API job, then the events of the delivery job.

    Raises:
        DeliveryLineageError: The materialization has no ``<prefix>/ce_id``.
    """
    ce_id = _ce_id(record, route)
    api_node = asset_graph.get(route.api_asset_key)
    api_namespace, name = dataset_identity(api_node, namespace=namespace)
    parents = (dataset_identity(parent, namespace=namespace) for parent in asset_graph.get_parents(api_node))
    api_event = RunEvent(
        eventTime=datetime.fromtimestamp(record.timestamp, tz=UTC).isoformat().replace("+00:00", "Z"),
        producer=OPENLINEAGE_PRODUCER,
        run=Run(runId=lineage_run_id(ce_id, route.api_asset_key)),
        job=Job(namespace=JOB_NAMESPACE, name=route.api_asset_key.to_user_string()),
        eventType=RunState.COMPLETE,
        inputs=[
            InputDataset(namespace=parent_namespace, name=parent_name) for parent_namespace, parent_name in parents
        ],
        outputs=[OutputDataset(namespace=api_namespace, name=name)],
    )
    return [api_event, *materialization_events(record, asset_graph, ce_id, namespace=namespace)]


def make_delivery_lineage_sensor(
    route: DeliveryRoute, emit: Callable[[RunEvent], None], namespace: str
) -> dg.SensorDefinition:
    """Build the sensor that sends the lineage of each delivery.

    Args:
        route: The names of the delivery chain.
        emit: Sends one event to the OpenLineage backend.
        namespace: The lineage namespace of the lake tables.

    Returns:
        A sensor whose cursor is the last ``storage_id`` read, as text.
    """

    @dg.sensor(
        name=route.lineage_sensor_name,
        default_status=dg.DefaultSensorStatus.RUNNING,
        minimum_interval_seconds=SENSOR_INTERVAL_SECONDS,
    )
    def delivery_lineage_sensor(context: dg.SensorEvaluationContext) -> dg.SensorResult:
        records = context.instance.fetch_materializations(
            dg.AssetRecordsFilter(
                asset_key=route.delivery_asset_key,
                after_storage_id=int(context.cursor) if context.cursor else None,
            ),
            limit=FETCH_LIMIT,
            ascending=True,
        ).records
        repository_def = context.repository_def
        if repository_def is None:
            msg = f"{route.lineage_sensor_name} needs a repository definition"
            raise DeliveryLineageError(msg)
        asset_graph = repository_def.asset_graph
        for record in records:
            events = delivery_lineage_events(record, asset_graph, route, namespace)
            try:
                for event in events:
                    emit(event)
            except Exception as err:
                msg = f"lineage of delivery {_ce_id(record, route)} was not sent"
                raise DeliveryLineageError(msg) from err
        return dg.SensorResult(cursor=str(records[-1].storage_id) if records else context.cursor)

    return delivery_lineage_sensor
