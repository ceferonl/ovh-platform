# SPDX-License-Identifier: MPL-2.0
"""UC3 lineage sensor: turns each delivery materialization into two OpenLineage events for Marquez.

The sensor ``hhs_uc3_lineage_sensor`` (see ``make_uc3_lineage_sensor``) reads the runless
materializations of ``hhs_uc3/hr_csv_delivery``. The cursor is the last ``storage_id`` read.
"""

from collections.abc import Callable
from datetime import UTC, datetime

import dagster as dg
from dagster import EventLogRecord
from dagster._core.definitions.assets.graph.base_asset_graph import BaseAssetGraph
from openlineage.client.event_v2 import InputDataset, Job, OutputDataset, Run, RunEvent, RunState

from etl.uc3 import API_ASSET_KEY, DELIVERY_ASSET_KEY, UC3_SENSOR_INTERVAL_SECONDS
from srdp.io.lake import LakeSettings, lineage_namespace
from srdp.lineage.openlineage_bridge import (
    OPENLINEAGE_PRODUCER,
    dataset_identity,
    lineage_run_id,
    materialization_events,
)

LINEAGE_SENSOR_NAME = "hhs_uc3_lineage_sensor"
FETCH_LIMIT = 25
CE_ID_KEY = "uc3/ce_id"
JOB_NAMESPACE = "srdp"


class Uc3LineageError(RuntimeError):
    """Sending the lineage of one delivery failed. The message names the ``ce_id``."""


def _ce_id(record: EventLogRecord) -> str:
    """Read ``uc3/ce_id`` from the materialization of a record."""
    materialization = record.asset_materialization
    value = None if materialization is None else materialization.metadata.get(CE_ID_KEY)
    if value is None:
        msg = f"materialization {record.storage_id} of {DELIVERY_ASSET_KEY.to_user_string()} has no {CE_ID_KEY}"
        raise Uc3LineageError(msg)
    return str(value.value)


def delivery_lineage_events(record: EventLogRecord, asset_graph: BaseAssetGraph, namespace: str) -> list[RunEvent]:
    """Build the two OpenLineage events of one delivery.

    Args:
        record: The materialization record of the delivery asset.
        asset_graph: Gives the parents and dataset identity of the API and delivery assets.
        namespace: The lineage namespace of the lake tables.

    Returns:
        The COMPLETE event of the API job, then the events of the delivery job.

    Raises:
        Uc3LineageError: The materialization has no ``uc3/ce_id``.
    """
    ce_id = _ce_id(record)
    api_node = asset_graph.get(API_ASSET_KEY)
    api_namespace, name = dataset_identity(api_node, namespace=namespace)
    parents = (dataset_identity(parent, namespace=namespace) for parent in asset_graph.get_parents(api_node))
    api_event = RunEvent(
        eventTime=datetime.fromtimestamp(record.timestamp, tz=UTC).isoformat().replace("+00:00", "Z"),
        producer=OPENLINEAGE_PRODUCER,
        run=Run(runId=lineage_run_id(ce_id, API_ASSET_KEY)),
        job=Job(namespace=JOB_NAMESPACE, name=API_ASSET_KEY.to_user_string()),
        eventType=RunState.COMPLETE,
        inputs=[
            InputDataset(namespace=parent_namespace, name=parent_name) for parent_namespace, parent_name in parents
        ],
        outputs=[OutputDataset(namespace=api_namespace, name=name)],
    )
    return [api_event, *materialization_events(record, asset_graph, ce_id, namespace=namespace)]


def make_uc3_lineage_sensor(emit: Callable[[RunEvent], None]) -> dg.SensorDefinition:
    """Build the sensor that sends the lineage of each delivery.

    Args:
        emit: Sends one event to the OpenLineage backend.

    Returns:
        A sensor whose cursor is the last ``storage_id`` read, as text.
    """

    @dg.sensor(
        name=LINEAGE_SENSOR_NAME,
        default_status=dg.DefaultSensorStatus.RUNNING,
        minimum_interval_seconds=UC3_SENSOR_INTERVAL_SECONDS,
    )
    def uc3_lineage_sensor(context: dg.SensorEvaluationContext) -> dg.SensorResult:
        records = context.instance.fetch_materializations(
            dg.AssetRecordsFilter(
                asset_key=DELIVERY_ASSET_KEY,
                after_storage_id=int(context.cursor) if context.cursor else None,
            ),
            limit=FETCH_LIMIT,
            ascending=True,
        ).records
        repository_def = context.repository_def
        if repository_def is None:
            msg = f"{LINEAGE_SENSOR_NAME} needs a repository definition"
            raise Uc3LineageError(msg)
        asset_graph = repository_def.asset_graph
        namespace = lineage_namespace(LakeSettings().format)
        for record in records:
            events = delivery_lineage_events(record, asset_graph, namespace)
            try:
                for event in events:
                    emit(event)
            except Exception as err:
                msg = f"lineage of delivery {_ce_id(record)} was not sent"
                raise Uc3LineageError(msg) from err
        return dg.SensorResult(cursor=str(records[-1].storage_id) if records else context.cursor)

    return uc3_lineage_sensor
