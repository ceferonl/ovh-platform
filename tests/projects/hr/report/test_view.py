# SPDX-License-Identifier: MPL-2.0
"""Tests for the display preparation of the HR report."""

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import polars as pl
from report.data import ReportTotals
from report.view import (
    COLUMN_LABELS,
    department_chart_rows,
    fte_delta_label,
    previous_version_label,
    table_rows,
)

from srdp.io.lake import TableVersion

DECIMAL = pl.Decimal(10, 2)


def make_rows() -> pl.DataFrame:
    """Build a root, one faculty and two departments."""
    return pl.DataFrame(
        {
            "org_unit_name": ["Hogeschool", "Techniek", "ICT", "HR"],
            "org_unit_id": ["1", "2", "3", "4"],
            "parent_org_unit_id": [None, "1", "2", "1"],
            "active_employees": [3, 2, 2, 1],
            "total_fte": [Decimal("2.50"), Decimal("1.50"), Decimal("1.50"), Decimal("1.00")],
            "previous_total_fte": [Decimal("2.00"), Decimal("1.00"), None, Decimal("1.00")],
            "total_fte_change": [Decimal("0.50"), Decimal("0.50"), None, Decimal("0.00")],
        },
        schema_overrides=dict.fromkeys(("total_fte", "previous_total_fte", "total_fte_change"), DECIMAL),
    )


def make_totals(previous_fte: Decimal | None, version: TableVersion | None) -> ReportTotals:
    """Build totals with the given previous values."""
    return ReportTotals(
        reference_date=date(2026, 12, 1),
        active_employees=3,
        total_fte=Decimal("2.50"),
        previous_total_fte=previous_fte,
        previous_version=version,
    )


def test_chart_rows_keep_only_leaf_units() -> None:
    """Root and faculty roll up their children, so only the departments are charted."""
    assert department_chart_rows(make_rows())["org_unit_name"].to_list() == ["ICT", "HR"]


def test_chart_rows_cast_fte_to_float() -> None:
    """Decimal columns are cast, so the chart gets a plain float."""
    assert department_chart_rows(make_rows()).schema["total_fte"] == pl.Float64


def test_table_rows_use_dutch_headings_and_floats() -> None:
    """The table has the labelled columns and no Decimal."""
    table = table_rows(make_rows())
    assert table.columns == list(COLUMN_LABELS.values())
    assert table.schema["FTE"] == pl.Float64
    assert table["Verschil FTE"].to_list() == [0.5, 0.5, None, 0.0]


def test_fte_delta_is_signed() -> None:
    """The delta is the current total minus the previous total."""
    assert fte_delta_label(make_totals(Decimal("2.00"), None)) == "+0.50"
    assert fte_delta_label(make_totals(Decimal("3.00"), None)) == "-0.50"


def test_fte_delta_is_none_without_previous() -> None:
    """No previous total gives no delta."""
    assert fte_delta_label(make_totals(None, None)) is None


def test_previous_label_formats_the_snapshot_time() -> None:
    """The label holds the time of the previous version in UTC."""
    version = TableVersion(snapshot_id=3, snapshot_time=datetime(2026, 11, 5, 9, 30, tzinfo=UTC))
    assert previous_version_label(make_totals(Decimal("2.00"), version)) == "05-11-2026 09:30 UTC"


def test_previous_label_is_geen_without_version() -> None:
    """No previous version gives the text geen."""
    assert previous_version_label(make_totals(None, None)) == "geen"


def test_previous_label_converts_to_utc() -> None:
    """A snapshot time with another offset is shown in UTC."""
    plus_one = timezone(timedelta(hours=1))
    version = TableVersion(snapshot_id=3, snapshot_time=datetime(2026, 11, 5, 10, 30, tzinfo=plus_one))
    assert previous_version_label(make_totals(Decimal("2.00"), version)) == "05-11-2026 09:30 UTC"
