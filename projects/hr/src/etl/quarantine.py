# SPDX-License-Identifier: MPL-2.0
"""Quarantine tables of the rejected latest versions, with a non-blocking WARN check."""

from collections.abc import Iterator, Sequence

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


def quarantine_key(entity: str) -> dg.AssetKey:
    """Return the key of the quarantine table of one entity.

    Args:
        entity: Entity name, such as `person`.

    Returns:
        Asset key `quarantine.hr_<entity>`.
    """
    return dg.AssetKey([QUARANTINE_SCHEMA, f"hr_{entity}"])


def rejected_table(entity: str) -> str:
    """Return the name of the Silver table with the rejected rows of one entity.

    Args:
        entity: Entity name, such as `person`.

    Returns:
        Table name `hr_<entity>_rejected`.
    """
    return f"hr_{entity}_rejected"


def make_quarantine_asset(entity: str, sources: Sequence[str]) -> dg.AssetsDefinition:
    """Build the quarantine asset of one HR entity.

    Args:
        entity: Entity name, such as `person`.
        sources: Names of the Silver tables to read. One source gives the input name `rejected`
            and column lineage. More sources give each input the name of its table.

    Returns:
        Asset `quarantine.hr_<entity>` with the `no_rejected_rows` check, fed by the Silver tables.
    """
    key = quarantine_key(entity)
    upstreams = {name: dg.AssetKey([SILVER_SCHEMA, name]) for name in sources}
    single = len(upstreams) == 1
    ins = {("rejected" if single else name): dg.AssetIn(key=upstream) for name, upstream in upstreams.items()}

    @dg.asset(
        key=key,
        ins=ins,
        check_specs=[
            dg.AssetCheckSpec(CHECK_NAME, asset=key, description=f"Warns when `{key.to_user_string()}` has rows.")
        ],
    )
    def quarantine(
        context: dg.AssetExecutionContext, **rejected: pl.LazyFrame
    ) -> Iterator[dg.Output[pl.DataFrame] | dg.AssetCheckResult]:
        combined = pl.concat([rejected[name] for name in ins], how="diagonal_relaxed")
        frame = quarantine_rows(combined.collect(), context.run.run_id)
        lineage = (
            passthrough_lineage(
                frame.columns, next(iter(upstreams.values())), {RUN_ID_COLUMN: pl.lit(context.run.run_id)}
            )
            if single
            else {}
        )
        yield dg.Output(frame, metadata={REJECTED_COUNT_KEY: frame.height, **lineage})
        yield rejected_check(frame)

    return quarantine


def make_quarantine_assets(employment_sources: Sequence[str]) -> list[dg.AssetsDefinition]:
    """Build the quarantine assets of the three HR entities.

    Args:
        employment_sources: Names of the Silver tables that the employment quarantine reads.

    Returns:
        One asset per entity in the order of `ENTITIES`.
    """
    return [
        make_quarantine_asset(entity, employment_sources if entity == "employment" else [rejected_table(entity)])
        for entity in ENTITIES
    ]


QUARANTINE_ASSETS: list[dg.AssetsDefinition] = make_quarantine_assets([rejected_table("employment")])
