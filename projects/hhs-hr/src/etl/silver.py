# SPDX-License-Identifier: MPL-2.0
"""Rule evaluation and latest-version split for the silver layer."""

from collections.abc import Mapping, Sequence
from typing import NamedTuple

import polars as pl

RULE_COLUMN = "rejection_rule"
VERSION_ORDER = ["mutatiedatum", "_dlt_load_id", "_dlt_id"]


class SilverSplit(NamedTuple):
    """Valid rows and rejected latest versions."""

    valid: pl.DataFrame
    rejected: pl.DataFrame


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


def split_latest(versions: pl.DataFrame, key: str) -> SilverSplit:
    """Split versions into valid rows and rejected latest versions.

    Args:
        versions: Rows with `RULE_COLUMN` and the columns of `VERSION_ORDER`.
        key: Column that identifies the entity.

    Returns:
        All rows without a violated rule as `valid` (without `RULE_COLUMN`), and the latest
        version per key as `rejected` when that version violates a rule.
    """
    valid = versions.filter(pl.col(RULE_COLUMN).is_null()).drop(RULE_COLUMN)
    latest = latest_versions(versions, key, VERSION_ORDER)
    return SilverSplit(valid=valid, rejected=latest.filter(pl.col(RULE_COLUMN).is_not_null()))
