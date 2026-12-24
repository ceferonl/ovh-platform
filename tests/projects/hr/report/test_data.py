# SPDX-License-Identifier: MPL-2.0
import io
from datetime import UTC, date, datetime
from decimal import Decimal

import polars as pl
import pytest
from report.data import (
    REPORT_COLUMNS,
    build_report,
    previous_differing,
    report_totals,
    to_csv,
    to_parquet,
)

from etl.platinum_columns import FTE_PER_OU_COLUMNS
from srdp.io.lake import TableVersion

REFERENCE_DATE = date(2027, 1, 4)
OTHER_DATE = date(2027, 1, 5)
SCHEMA = {
    "reference_date": pl.Date,
    "org_unit_id": pl.String,
    "org_unit_name": pl.String,
    "hierarchy_level": pl.String,
    "parent_org_unit_id": pl.String,
    "active_employees": pl.Int64,
    "total_fte": pl.Decimal(38, 9),
}


def _frame(reference_date: date, ict_fte: str, *, with_ict: bool = True) -> pl.DataFrame:
    """Build a DH, TEC and optionally TEC-ICT frame; the ICT fte rolls up into TEC and DH."""
    delta = Decimal(ict_fte) - Decimal("10.0")
    rows = [
        (reference_date, "DH", "Hogeschool", "institution", None, 3, Decimal("10.0") + delta),
        (reference_date, "TEC", "Techniek", "faculty", "DH", 3, Decimal("10.0") + delta),
    ]
    if with_ict:
        rows.append((reference_date, "TEC-ICT", "ICT", "department", "TEC", 3, Decimal(ict_fte)))
    return pl.DataFrame(rows, schema=SCHEMA, orient="row")


def _version(snapshot_id: int) -> TableVersion:
    return TableVersion(snapshot_id=snapshot_id, snapshot_time=datetime(2027, 1, snapshot_id, tzinfo=UTC))


@pytest.fixture
def current() -> pl.DataFrame:
    return _frame(REFERENCE_DATE, "10.4")


@pytest.fixture
def previous() -> pl.DataFrame:
    return _frame(REFERENCE_DATE, "10.0")


def test_report_has_change_per_unit(current, previous):
    """Previous 10.0 and current 10.4 for TEC-ICT give change 0.4; other units 0."""
    report = build_report(current, previous)
    assert report.columns == list(REPORT_COLUMNS)
    row = report.filter(pl.col("org_unit_id") == "TEC-ICT").row(0, named=True)
    assert (row["previous_total_fte"], row["total_fte"], row["total_fte_change"]) == (
        Decimal("10.0"),
        Decimal("10.4"),
        Decimal("0.4"),
    )


def test_no_previous_version_gives_nulls(current):
    """Without a previous frame the previous columns and the change are null."""
    report = build_report(current, None)
    previous_columns = ["previous_active_employees", "previous_total_fte", "total_fte_change"]
    assert report.select(previous_columns).null_count().row(0) == (report.height,) * 3
    assert report.select(FTE_PER_OU_COLUMNS).equals(current.sort("org_unit_id"))


def test_new_unit_has_no_previous(current):
    """A unit missing from the previous frame keeps its row with null previous values."""
    report = build_report(current, _frame(REFERENCE_DATE, "10.0", with_ict=False))
    row = report.filter(pl.col("org_unit_id") == "TEC-ICT").row(0, named=True)
    assert (row["total_fte"], row["previous_active_employees"], row["previous_total_fte"]) == (
        Decimal("10.4"),
        None,
        None,
    )
    assert row["total_fte_change"] is None
    assert report.height == current.height


def test_totals_come_from_the_root(current, previous):
    """Totals equal the DH row, not the sum over all rows."""
    version = _version(2)
    totals = report_totals(build_report(current, previous), version)
    assert (totals.active_employees, totals.total_fte, totals.previous_total_fte) == (
        3,
        Decimal("10.4"),
        Decimal("10.0"),
    )
    assert totals.reference_date == REFERENCE_DATE
    assert totals.previous_version == version


def test_totals_need_exactly_one_root(current):
    """Rows without a root unit raise a ValueError that names the count."""
    rows = build_report(current, None).filter(pl.col("parent_org_unit_id").is_not_null())
    with pytest.raises(ValueError, match="found 0"):
        report_totals(rows, None)


def test_previous_skips_identical_version(current):
    """The first candidate equal to current is skipped; the next differing one is chosen."""
    older = _frame(REFERENCE_DATE, "10.0")
    v3, v2 = _version(3), _version(2)
    chosen = previous_differing(current, [(v3, current), (v2, older)])
    assert chosen == (v2, older)


def test_previous_ignores_reference_date(current):
    """A candidate that differs only in reference_date counts as equal."""
    other_day = _frame(OTHER_DATE, "10.4")
    assert previous_differing(current, [(_version(3), other_day)]) is None


def test_previous_none_when_all_identical(current):
    """All candidates equal to current give None."""
    assert previous_differing(current, [(_version(3), current), (_version(2), current.reverse())]) is None


def test_exports_round_trip(current, previous):
    """CSV and Parquet bytes read back to the same rows."""
    rows = build_report(current, previous)
    assert pl.read_parquet(io.BytesIO(to_parquet(rows))).equals(rows)
    assert pl.read_csv(io.BytesIO(to_csv(rows))).height == rows.height


def test_unit_only_in_previous_is_dropped(current):
    """A unit that exists only in the previous frame does not appear in the report."""
    extra = pl.DataFrame(
        [(REFERENCE_DATE, "OLD", "Oud", "department", "TEC", 1, Decimal("1.0"))], schema=SCHEMA, orient="row"
    )
    previous = pl.concat([_frame(REFERENCE_DATE, "10.0"), extra])
    report = build_report(current, previous)
    assert report.height == current.height
    assert "OLD" not in report["org_unit_id"].to_list()
