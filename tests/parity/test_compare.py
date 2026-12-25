# SPDX-License-Identifier: MPL-2.0
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import polars as pl
import pytest
from tests.parity.compare import TableDiff, compare_tables, normalize

INSTANT = datetime(2026, 3, 1, 12, 30, 15, 123456)  # noqa: DTZ001


def test_normalize_aligns_timestamp_and_decimal() -> None:
    """A naive us timestamp and a UTC ns timestamp of one instant compare equal."""
    naive = pl.DataFrame(
        {"at": [INSTANT], "fte": [Decimal("0.800000000")]},
        schema={"at": pl.Datetime("us"), "fte": pl.Decimal(38, 9)},
    )
    aware = pl.DataFrame(
        {"at": [INSTANT.replace(tzinfo=UTC)], "fte": [0.8]},
        schema={"at": pl.Datetime("ns", "UTC"), "fte": pl.Float64},
    )

    assert compare_tables(naive, aware, "gold.hr_contract").equal
    assert normalize(naive).schema == pl.Schema({"at": pl.Datetime("us", "UTC"), "fte": pl.Float64})


def test_compare_converts_time_zones() -> None:
    """A timestamp in Amsterdam time equals the same instant in UTC."""
    local = datetime(2026, 3, 1, 13, 30, 15, 123456, tzinfo=ZoneInfo("Europe/Amsterdam"))
    amsterdam = pl.DataFrame({"at": [local]}, schema={"at": pl.Datetime("us", "Europe/Amsterdam")})
    utc = pl.DataFrame({"at": [INSTANT]})

    assert compare_tables(amsterdam, utc, "t").equal


def test_compare_ignores_integer_width() -> None:
    """An Int32 column equals an Int64 column with the same values."""
    narrow = pl.DataFrame({"hierarchy_level": [1, None]}, schema={"hierarchy_level": pl.Int32})
    wide = pl.DataFrame({"hierarchy_level": [1, None]}, schema={"hierarchy_level": pl.Int64})

    assert compare_tables(narrow, wide, "t").equal


def test_compare_rounds_floats_to_six_decimals() -> None:
    """A float sum equals the decimal of the same number."""
    summed = pl.DataFrame({"total_fte": [0.1 + 0.2]})
    decimal = pl.DataFrame({"total_fte": [Decimal("0.3")]}, schema={"total_fte": pl.Decimal(38, 9)})

    assert compare_tables(summed, decimal, "t").equal


def test_compare_ignores_row_and_column_order() -> None:
    """The same rows in another row and column order are equal."""
    ducklake = pl.DataFrame({"id": ["a", "b"], "n": [2, 1]})
    iceberg = pl.DataFrame({"n": [1, 2], "id": ["b", "a"]})

    assert compare_tables(ducklake, iceberg, "gold.hr_employee") == TableDiff(
        table="gold.hr_employee", rows_ducklake=2, rows_iceberg=2, equal=True, first_difference=None
    )


def test_compare_reports_first_difference() -> None:
    """Two frames that differ in one value give equal=False and name the column and the place in the sorted table."""
    ducklake = pl.DataFrame({"id": ["a", "b"], "surname": ["Jansen", "Bakker"]})
    iceberg = pl.DataFrame({"id": ["a", "b"], "surname": ["Jansen", "Baker"]})

    diff = compare_tables(ducklake, iceberg, "gold.hr_employee")

    assert not diff.equal
    assert diff.first_difference == "column surname, sorted row 2: 'Bakker' on DuckLake, 'Baker' on Iceberg"


def test_compare_reports_null_against_value() -> None:
    """A null on one side and a value on the other is a difference."""
    ducklake = pl.DataFrame({"end_date": [None]}, schema={"end_date": pl.String})
    iceberg = pl.DataFrame({"end_date": ["x"]})

    diff = compare_tables(ducklake, iceberg, "t")

    assert diff.first_difference == "column end_date, sorted row 1: None on DuckLake, 'x' on Iceberg"


@pytest.mark.parametrize(
    ("ducklake", "iceberg", "expected"),
    [
        ({"id": [1], "fte": [1]}, {"id": [1]}, "column fte is missing on Iceberg"),
        ({"id": [1]}, {"id": [1], "fte": [1]}, "column fte is missing on DuckLake"),
    ],
)
def test_compare_names_missing_column(
    ducklake: dict[str, list[int]], iceberg: dict[str, list[int]], expected: str
) -> None:
    """A column on one side only is named with the side that lacks it."""
    diff = compare_tables(pl.DataFrame(ducklake), pl.DataFrame(iceberg), "t")

    assert (diff.equal, diff.first_difference) == (False, expected)


def test_compare_counts_duplicate_rows() -> None:
    """An extra duplicate row is a difference in the number of rows."""
    once = pl.DataFrame({"id": ["a"]})
    twice = pl.DataFrame({"id": ["a", "a"]})

    assert compare_tables(once, twice, "t") == TableDiff(
        table="t",
        rows_ducklake=1,
        rows_iceberg=2,
        equal=False,
        first_difference="number of rows: 1 on DuckLake, 2 on Iceberg",
    )


def test_compare_counts_each_duplicate() -> None:
    """Equal row counts with other multiplicities are a difference."""
    ducklake = pl.DataFrame({"id": ["a", "a", "b"]})
    iceberg = pl.DataFrame({"id": ["a", "b", "b"]})

    diff = compare_tables(ducklake, iceberg, "t")

    assert diff.first_difference == "column id, sorted row 2: 'a' on DuckLake, 'b' on Iceberg"


def test_compare_reports_type_difference() -> None:
    """A column with types without a shared cast is reported, not raised."""
    text = pl.DataFrame({"id": ["1"]})
    number = pl.DataFrame({"id": [1]})

    diff = compare_tables(text, number, "t")

    assert diff.first_difference == "column id: type String on DuckLake, Int64 on Iceberg"
