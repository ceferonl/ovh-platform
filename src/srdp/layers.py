# SPDX-License-Identifier: MPL-2.0
"""Names of the lakehouse layers and the row selections that the layers share."""

from collections.abc import Mapping, Sequence

import polars as pl

BRONZE_SCHEMA = "bronze"
SILVER_SCHEMA = "silver"
GOLD_SCHEMA = "gold"
QUARANTINE_SCHEMA = "quarantine"
DELETED_AT_COLUMN = "deleted_at"
DUCKLAKE_IO_MANAGER_KEY = "io_manager"


def first_failed_rule(rules: Mapping[str, pl.Expr]) -> pl.Expr:
    """Build an expression with the name of the first violated rule.

    Args:
        rules: Rule name to violation expression, in priority order.

    Returns:
        Expression that gives the first rule name whose expression is true, else null.
        A null result of a rule counts as not violated.
    """
    return pl.coalesce([pl.when(expr.fill_null(value=False)).then(pl.lit(name)) for name, expr in rules.items()])


def latest_versions(frame: pl.DataFrame, key: str, order_by: Sequence[str]) -> pl.DataFrame:
    """Keep the row with the highest `order_by` values per key.

    Args:
        frame: Rows with several versions per key.
        key: Column that identifies the entity.
        order_by: Columns that order the versions, oldest first.

    Returns:
        One row per key.
    """
    return frame.sort(list(order_by)).unique(subset=key, keep="last", maintain_order=True)


def current_rows(gold: pl.DataFrame) -> pl.DataFrame:
    """Keep the rows with `is_current`."""
    return gold.filter(pl.col("is_current"))
