# SPDX-License-Identifier: MPL-2.0
"""The sensor that posts the OpenLineage events of each successful run to the OpenMetadata batch endpoint."""

import logging
from collections.abc import Sequence

import attrs
import dagster as dg
from openlineage.client.event_v2 import RunEvent
from openlineage.client.serde import Serde
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from srdp.lineage.openlineage_bridge import build_run_events
from srdp.openmetadata.client import (
    ADMIN_EMAIL,
    OpenMetadataClient,
    OpenMetadataError,
    OpenMetadataSettings,
    credentials,
    login,
)

OPENMETADATA_SENSOR_NAME = "hr_openmetadata_sensor"
BATCH_PATH = "/api/v1/openlineage/lineage/batch"


class BatchSummary(BaseModel):
    """The top-level fields of ``OpenLineageResponse`` (openLineageResponse.json) that the check uses."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    failed_events: list[JsonValue] = Field(default_factory=list, alias="failedEvents")
    unresolved_datasets: list[JsonValue] = Field(default_factory=list, alias="unresolvedDatasets")
    unresolved_jobs: list[JsonValue] = Field(default_factory=list, alias="unresolvedJobs")


def _describe_entity(entity: JsonValue) -> str:
    """Name an unresolved entity of the batch response as ``namespace:name (reason)``."""
    if isinstance(entity, dict) and "name" in entity:
        return f"{entity.get('namespace')}:{entity['name']} ({entity.get('reason')})"
    return str(entity)


def check_batch_summary(summary: BatchSummary) -> None:
    """Fail on failed events or unresolved datasets.

    Unresolved jobs pass.

    Args:
        summary: The summary of one batch.

    Raises:
        OpenMetadataError: If an event failed or a dataset has no table in OpenMetadata.
    """
    if not summary.failed_events and not summary.unresolved_datasets:
        return
    datasets = ", ".join(_describe_entity(dataset) for dataset in summary.unresolved_datasets) or "none"
    message = f"OpenMetadata batch: {len(summary.failed_events)} failed events, unresolved datasets: {datasets}"
    raise OpenMetadataError(message)


def batch_body(events: Sequence[RunEvent]) -> JsonValue:
    """Build the body of the batch endpoint.

    Args:
        events: The OpenLineage events.

    Returns:
        The object ``{"events": [...]}``.
    """
    return {"events": [Serde.to_dict(event) for event in events]}


def ducklake_datasets_only(events: Sequence[RunEvent], namespace: str) -> list[RunEvent]:
    """Drop the datasets that OpenMetadata cannot resolve from each event.

    Args:
        events: The OpenLineage events.
        namespace: The lineage namespace of the lake tables.

    Returns:
        A copy of each event with only the inputs and outputs in `namespace`.
    """
    return [
        attrs.evolve(
            event,
            inputs=[d for d in event.inputs or [] if d.namespace == namespace],
            outputs=[d for d in event.outputs or [] if d.namespace == namespace],
        )
        for event in events
    ]


def push_run_events(settings: OpenMetadataSettings, events: Sequence[RunEvent], log: logging.Logger) -> None:
    """Post the events of one run to OpenMetadata.

    Args:
        settings: The OpenMetadata settings.
        events: The events of the run. An empty sequence sends nothing.
        log: The logger of the caller.

    Raises:
        OpenMetadataError: If a call fails or the batch reports failed events or unresolved datasets.
    """
    if not events:
        log.info("Run has no materializations, so nothing goes to OpenMetadata")
        return
    base_url, password = credentials(settings)
    token = login(base_url, ADMIN_EMAIL, password)
    response = OpenMetadataClient(base_url, token).call("POST", BATCH_PATH, batch_body(events))
    summary = BatchSummary.model_validate(response)
    log.info(
        "OpenMetadata batch of %s events: %s failed, %s unresolved datasets, %s unresolved jobs",
        len(events),
        len(summary.failed_events),
        len(summary.unresolved_datasets),
        len(summary.unresolved_jobs),
    )
    check_batch_summary(summary)


def make_openmetadata_sensor(settings: OpenMetadataSettings, namespace: str) -> dg.SensorDefinition:
    """Build the sensor that posts OpenLineage events to OpenMetadata for every successful run.

    Args:
        settings: The OpenMetadata settings.
        namespace: The lineage namespace of the lake tables.

    Returns:
        A run-status sensor on SUCCESS that is running by default, or stopped when ``sensor_autostart`` is false.
    """
    default_status = dg.DefaultSensorStatus.RUNNING if settings.sensor_autostart else dg.DefaultSensorStatus.STOPPED

    @dg.run_status_sensor(
        name=OPENMETADATA_SENSOR_NAME,
        run_status=dg.DagsterRunStatus.SUCCESS,
        default_status=default_status,
    )
    def hr_openmetadata_sensor(context: dg.RunStatusSensorContext) -> None:
        events = build_run_events(
            context.dagster_run,
            context.instance,
            # The daemon always sets repository_def. It is None only in a context that a test builds.
            context.repository_def,  # ty: ignore[invalid-argument-type]
            namespace=namespace,
        )
        push_run_events(settings, ducklake_datasets_only(events, namespace), context.log)

    return hr_openmetadata_sensor
