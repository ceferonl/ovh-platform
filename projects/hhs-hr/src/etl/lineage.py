# SPDX-License-Identifier: MPL-2.0
"""Run-status sensor that sends each successful run of the hhs-hr location to Marquez."""

import dagster as dg
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.lineage.openlineage_bridge import emit_openlineage_events

LINEAGE_SENSOR_NAME = "hhs_hr_openlineage_sensor"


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
    def hhs_hr_openlineage_sensor(context: dg.RunStatusSensorContext) -> None:
        emit_openlineage_events(
            dagster_run=context.dagster_run,
            instance=context.instance,
            repository_def=context.repository_def,
            marquez_url=settings.url,
        )

    return hhs_hr_openlineage_sensor
