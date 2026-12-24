# SPDX-License-Identifier: MPL-2.0
"""OpenLineage run sensor of a code location, with its settings.

The sensor ``hr_openlineage_sensor`` (see ``make_lineage_sensor``) sends each successful run to Marquez.
``LineageSettings`` reads the ``MARQUEZ_*`` variables.
"""

import dagster as dg
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.lake import LakeSettings, lineage_namespace
from srdp.lineage.openlineage_bridge import emit_openlineage_events

LINEAGE_SENSOR_NAME = "hr_openlineage_sensor"


class LineageSettings(BaseSettings):
    """Where Marquez is, read from ``MARQUEZ_*`` variables."""

    model_config = SettingsConfigDict(env_prefix="MARQUEZ_", extra="ignore")

    url: str


def make_lineage_sensor(settings: LineageSettings) -> dg.SensorDefinition:
    """Build the sensor that emits OpenLineage events for every successful run.

    Args:
        settings: The Marquez settings.

    Returns:
        A run-status sensor on SUCCESS that is running by default.
    """

    @dg.run_status_sensor(
        name=LINEAGE_SENSOR_NAME,
        run_status=dg.DagsterRunStatus.SUCCESS,
        default_status=dg.DefaultSensorStatus.RUNNING,
    )
    def hr_openlineage_sensor(context: dg.RunStatusSensorContext) -> None:
        emit_openlineage_events(
            dagster_run=context.dagster_run,
            instance=context.instance,
            # The daemon always sets repository_def. It is None only in a context that a test builds.
            repository_def=context.repository_def,  # ty: ignore[invalid-argument-type]
            marquez_url=settings.url,
            namespace=lineage_namespace(LakeSettings().format),
        )

    return hr_openlineage_sensor
