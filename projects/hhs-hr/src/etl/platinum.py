# SPDX-License-Identifier: MPL-2.0
"""Platinum builders over the current gold rows."""

from datetime import UTC, date, datetime

import dagster as dg
import polars as pl

from etl.gold import GOLD_SCHEMA, HIERARCHY_LEVELS, current_rows
from etl.rules import is_active

PLATINUM_SCHEMA = "platinum"
FTE_PER_OU_COLUMNS: tuple[str, ...] = (
    "reference_date",
    "org_unit_id",
    "org_unit_name",
    "hierarchy_level",
    "parent_org_unit_id",
    "active_employees",
    "total_fte",
)


def _unit_ancestors(units: pl.DataFrame) -> pl.DataFrame:
    """Pair each unit with itself and with every ancestor.

    Args:
        units: Current units with `org_unit_id` and `parent_org_unit_id`.

    Returns:
        Frame with `org_unit_id` and `ancestor_org_unit_id`.
    """
    parents = units.select(
        pl.col("org_unit_id").alias("ancestor_org_unit_id"),
        pl.col("parent_org_unit_id").alias("next_ancestor"),
    )
    pairs = units.select("org_unit_id", pl.col("org_unit_id").alias("ancestor_org_unit_id"))
    walk = units.select("org_unit_id", pl.col("parent_org_unit_id").alias("ancestor_org_unit_id"))
    # A fixed number of joins keeps a cycle in the source from looping.
    for _ in range(len(HIERARCHY_LEVELS) - 1):
        walk = walk.join(parents, on="ancestor_org_unit_id", how="inner")
        pairs = pl.concat([pairs, walk.select("org_unit_id", "ancestor_org_unit_id")])
        walk = walk.select("org_unit_id", pl.col("next_ancestor").alias("ancestor_org_unit_id")).drop_nulls()
    return pairs.unique()


def build_fte_per_ou(contracts: pl.DataFrame, organisations: pl.DataFrame, reference_date: date) -> pl.DataFrame:
    """Build `platinum.fte_per_ou` with employees and fte per unit, rolled up the hierarchy.

    Args:
        contracts: `gold.hr_contract` rows.
        organisations: `gold.hr_organisation` rows.
        reference_date: Date the active rule refers to.

    Returns:
        One row per current unit with the columns of `FTE_PER_OU_COLUMNS`, sorted on `org_unit_id`.
        An employee counts once per unit; fte sums over the contracts.
    """
    units = current_rows(organisations)
    active = current_rows(contracts).filter(is_active(reference_date))
    totals = (
        active.join(_unit_ancestors(units), on="org_unit_id", how="inner")
        .group_by("ancestor_org_unit_id")
        .agg(
            pl.col("employee_id").n_unique().alias("active_employees"),
            pl.col("fte").sum().alias("total_fte"),
        )
        .rename({"ancestor_org_unit_id": "org_unit_id"})
    )
    return (
        units.join(totals, on="org_unit_id", how="left")
        .with_columns(
            pl.col("active_employees").fill_null(0).cast(pl.Int64),
            pl.col("total_fte").fill_null(0),
            pl.lit(reference_date).alias("reference_date"),
            pl.col("name").alias("org_unit_name"),
        )
        .select(*FTE_PER_OU_COLUMNS)
        .sort("org_unit_id")
    )


@dg.asset(
    key=[PLATINUM_SCHEMA, "fte_per_ou"],
    ins={
        "contracts": dg.AssetIn(key=[GOLD_SCHEMA, "hr_contract"]),
        "organisations": dg.AssetIn(key=[GOLD_SCHEMA, "hr_organisation"]),
    },
)
def platinum_fte_per_ou(contracts: pl.LazyFrame, organisations: pl.LazyFrame) -> pl.DataFrame:
    """Build `platinum.fte_per_ou` from the gold contracts and organisations for today."""
    return build_fte_per_ou(contracts.collect(), organisations.collect(), datetime.now(UTC).date())


PLATINUM_ASSETS: list[dg.AssetsDefinition] = [platinum_fte_per_ou]
