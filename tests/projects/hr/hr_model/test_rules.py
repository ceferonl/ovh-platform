# SPDX-License-Identifier: MPL-2.0
from datetime import date
from decimal import Decimal

import polars as pl

from hr_model.rules import is_active

REFERENCE = date(2027, 1, 4)


def _frame(start: date, end: date | None, fte: str) -> pl.DataFrame:
    return pl.DataFrame(
        {"start_date": [start], "end_date": [end], "fte": [Decimal(fte)]},
        schema={"start_date": pl.Date, "end_date": pl.Date, "fte": pl.Decimal(5, 4)},
    )


def _active(frame: pl.DataFrame) -> list[bool]:
    return frame.select(is_active(REFERENCE).alias("a"))["a"].to_list()


def test_open_end_is_active() -> None:
    """No end date and positive fte is active."""
    assert _active(_frame(date(2020, 1, 1), None, "1.0")) == [True]


def test_end_on_reference_date_is_active() -> None:
    """The end date is inclusive."""
    assert _active(_frame(date(2026, 1, 5), date(2027, 1, 4), "0.5")) == [True]


def test_ended_before_reference_is_inactive() -> None:
    """An end date before the reference date is inactive."""
    assert _active(_frame(date(2020, 1, 1), date(2027, 1, 3), "1.0")) == [False]


def test_future_start_is_inactive() -> None:
    """A start date after the reference date is inactive."""
    assert _active(_frame(date(2027, 2, 1), None, "1.0")) == [False]


def test_zero_fte_is_inactive() -> None:
    """Zero fte is inactive."""
    assert _active(_frame(date(2020, 1, 1), None, "0")) == [False]


def test_null_start_or_fte_is_inactive() -> None:
    """A null start date or null fte gives False, not null."""
    frame = pl.DataFrame(
        {"start_date": [None, date(2020, 1, 1)], "end_date": [None, None], "fte": [Decimal("1.0"), None]},
        schema={"start_date": pl.Date, "end_date": pl.Date, "fte": pl.Decimal(5, 4)},
    )
    assert _active(frame) == [False, False]
