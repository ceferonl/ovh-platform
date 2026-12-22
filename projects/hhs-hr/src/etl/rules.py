# SPDX-License-Identifier: MPL-2.0
"""Business rules shared by the gold and platinum layers."""

from datetime import date

import polars as pl


def is_active(reference_date: date) -> pl.Expr:
    """Build the expression that marks a row as active on a reference date.

    A row is active when `start_date` is on or before the reference date,
    `end_date` is null or on or after it, and `fte` is above zero.

    Args:
        reference_date: Date to test against.

    Returns:
        Boolean expression without nulls.
    """
    return (
        (pl.col("start_date") <= reference_date)
        & (pl.col("end_date").is_null() | (pl.col("end_date") >= reference_date))
        & (pl.col("fte") > 0)
    ).fill_null(value=False)
