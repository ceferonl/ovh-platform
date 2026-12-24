# SPDX-License-Identifier: MPL-2.0
"""OpenLineage sensor of the hhs-hr location, with its settings and column lineage helper.

The sensor ``hhs_hr_openlineage_sensor`` (see ``make_lineage_sensor``) sends each successful run to Marquez.
``LineageSettings`` reads the ``MARQUEZ_*`` variables.
``passthrough_lineage`` builds the column lineage of an output that copies one upstream table.
"""

from collections.abc import Mapping, Sequence

import dagster as dg
import polars as pl
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.lake import LakeSettings, lineage_namespace
from srdp.lineage import column_lineage_metadata
from srdp.lineage.openlineage_bridge import emit_openlineage_events

LINEAGE_SENSOR_NAME = "hhs_hr_openlineage_sensor"


class LineageSettings(BaseSettings):
    """Where Marquez is, read from ``MARQUEZ_*`` variables."""

    model_config = SettingsConfigDict(env_prefix="MARQUEZ_", extra="ignore")

    url: str


def passthrough_lineage(
    columns: Sequence[str], upstream: dg.AssetKey, derived: Mapping[str, pl.Expr]
) -> dict[str, dg.MetadataValue]:
    """Build column lineage for an output that copies its columns from one upstream table.

    Args:
        columns: The columns of the output table.
        upstream: The one upstream asset.
        derived: Expressions for the columns that do not copy the upstream column of the same name.

    Returns:
        The ``dagster/column_lineage`` metadata of the output.
    """
    exprs = {column: derived.get(column, pl.col(column)) for column in columns}
    return column_lineage_metadata(exprs, upstream)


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
            namespace=lineage_namespace(LakeSettings().format),
        )

    return hhs_hr_openlineage_sensor
