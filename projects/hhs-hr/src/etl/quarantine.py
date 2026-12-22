# SPDX-License-Identifier: MPL-2.0
"""Quarantine tables of the rejected latest versions, with a non-blocking WARN check."""

from collections.abc import Iterator

import dagster as dg
import polars as pl

from etl.lineage import passthrough_lineage
from etl.silver import REJECTED_COUNT_KEY, SILVER_SCHEMA, SUPERSEDED_COLUMN

QUARANTINE_SCHEMA = "quarantine"
RUN_ID_COLUMN = "run_id"
CHECK_NAME = "no_rejected_rows"
ENTITIES = ["person", "organisation", "employment"]


def quarantine_rows(rejected: pl.DataFrame, run_id: str) -> pl.DataFrame:
    """Keep the rejected rows that are not superseded and add the run id.

    Args:
        rejected: Rejected versions with their rejection rule and `SUPERSEDED_COLUMN`.
        run_id: Id of the run that writes the quarantine table.

    Returns:
        The rows with `SUPERSEDED_COLUMN` false, without that column, with a constant
        `RUN_ID_COLUMN` column of type String.
    """
    current = rejected.filter(~pl.col(SUPERSEDED_COLUMN)).drop(SUPERSEDED_COLUMN)
    return current.with_columns(pl.lit(run_id, dtype=pl.Utf8).alias(RUN_ID_COLUMN))


def rejected_check(quarantined: pl.DataFrame) -> dg.AssetCheckResult:
    """Build the WARN check result of a quarantine table.

    Args:
        quarantined: The quarantined rows.

    Returns:
        A result that passes when there are no rows and otherwise warns without blocking.
    """
    return dg.AssetCheckResult(
        check_name=CHECK_NAME,
        passed=quarantined.height == 0,
        severity=dg.AssetCheckSeverity.WARN,
        metadata={REJECTED_COUNT_KEY: quarantined.height},
    )


def make_quarantine_asset(entity: str) -> dg.AssetsDefinition:
    """Build the quarantine asset of one HR entity.

    Args:
        entity: Entity name, such as `person`.

    Returns:
        Asset `quarantine.hr_<entity>` with the `no_rejected_rows` check, fed by `silver.hr_<entity>_rejected`.
    """
    key = dg.AssetKey([QUARANTINE_SCHEMA, f"hr_{entity}"])
    upstream = dg.AssetKey([SILVER_SCHEMA, f"hr_{entity}_rejected"])

    @dg.asset(
        key=key,
        ins={"rejected": dg.AssetIn(key=upstream)},
        check_specs=[
            dg.AssetCheckSpec(CHECK_NAME, asset=key, description=f"Warns when `{key.to_user_string()}` has rows.")
        ],
    )
    def quarantine(
        context: dg.AssetExecutionContext, rejected: pl.LazyFrame
    ) -> Iterator[dg.Output[pl.DataFrame] | dg.AssetCheckResult]:
        frame = quarantine_rows(rejected.collect(), context.run.run_id)
        lineage = passthrough_lineage(frame.columns, upstream, {RUN_ID_COLUMN: pl.lit(context.run.run_id)})
        yield dg.Output(frame, metadata={REJECTED_COUNT_KEY: frame.height, **lineage})
        yield rejected_check(frame)

    return quarantine


QUARANTINE_ASSETS: list[dg.AssetsDefinition] = [make_quarantine_asset(entity) for entity in ENTITIES]
