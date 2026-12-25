# SPDX-License-Identifier: MPL-2.0
"""Compare one table as read from DuckLake and from Iceberg, on values only."""

import polars as pl
import polars.selectors as cs
from pydantic import BaseModel

FLOAT_DECIMALS = 6
UTC_ZONE = "UTC"


class TableDiff(BaseModel):
    """Outcome of the comparison of one table."""

    table: str
    rows_ducklake: int
    rows_iceberg: int
    equal: bool
    first_difference: str | None


def normalize(frame: pl.DataFrame) -> pl.DataFrame:
    """Cast a table to the shared types and put columns and rows in a fixed order.

    Args:
        frame: Table as read from one of the lake formats.

    Returns:
        The table with sorted column names, `Datetime("us", "UTC")` timestamps (a naive one
        counts as UTC), `Int64` integers, `Float64` numbers rounded to `FLOAT_DECIMALS`,
        sorted on all columns.
    """
    timestamps = [
        (pl.col(name).dt.replace_time_zone(UTC_ZONE) if dtype.time_zone is None else pl.col(name))
        .dt.convert_time_zone(UTC_ZONE)
        .dt.cast_time_unit("us")
        for name, dtype in frame.schema.items()
        if isinstance(dtype, pl.Datetime)
    ]
    return (
        frame.with_columns(
            *timestamps,
            cs.integer().cast(pl.Int64),
            (cs.decimal() | cs.float()).cast(pl.Float64).round(FLOAT_DECIMALS),
        )
        .select(sorted(frame.columns))
        .sort(sorted(frame.columns))
    )


def _first_difference(ducklake: pl.DataFrame, iceberg: pl.DataFrame) -> str | None:
    """Describe the first difference between two normalized tables, or return `None`.

    Both tables are sorted, so the two values of a sorted row can come from two different source rows.
    """
    if unmatched := set(ducklake.columns) ^ set(iceberg.columns):
        name = min(unmatched)
        side = "Iceberg" if name in ducklake.columns else "DuckLake"
        return f"column {name} is missing on {side}"
    if ducklake.height != iceberg.height:
        return f"number of rows: {ducklake.height} on DuckLake, {iceberg.height} on Iceberg"
    for name in ducklake.columns:
        left, right = ducklake[name], iceberg[name]
        if left.dtype != right.dtype:
            return f"column {name}: type {left.dtype} on DuckLake, {right.dtype} on Iceberg"
        rows = left.ne_missing(right).arg_true()
        if not rows.is_empty():
            row = rows[0]
            return f"column {name}, sorted row {row + 1}: {left[row]!r} on DuckLake, {right[row]!r} on Iceberg"
    return None


def compare_tables(ducklake: pl.DataFrame, iceberg: pl.DataFrame, table: str) -> TableDiff:
    """Compare the values of one table on both lake formats.

    Args:
        ducklake: The table as read from DuckLake.
        iceberg: The table as read from Iceberg.
        table: Name of the table, such as `gold.hr_employee`.

    Returns:
        The row counts, whether the tables hold the same rows, and otherwise the first difference.
    """
    difference = _first_difference(normalize(ducklake), normalize(iceberg))
    return TableDiff(
        table=table,
        rows_ducklake=ducklake.height,
        rows_iceberg=iceberg.height,
        equal=difference is None,
        first_difference=difference,
    )
