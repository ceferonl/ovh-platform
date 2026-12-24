# SPDX-License-Identifier: MPL-2.0
"""Run the dashboard page with a stubbed report, without a DuckLake connection."""

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import duckdb
import polars as pl
import pytest
from report import data

from srdp.io.lake import TableVersion

pytest.importorskip("streamlit")
import streamlit as st
from streamlit.testing.v1 import AppTest

APP = Path(data.__file__).with_name("app.py")
DECIMAL = pl.Decimal(10, 2)
# The Streamlit default of 3 s is too short when pytest-xdist workers share the CPU.
APP_TIMEOUT_SECONDS = 30
STUB_CATALOG = SimpleNamespace(connect=lambda: None)


def stub_report(*, previous: bool) -> data.Report:
    """Build a report of a root and one department."""
    rows = pl.DataFrame(
        {
            "reference_date": [date(2026, 12, 1)] * 2,
            "org_unit_id": ["1", "2"],
            "org_unit_name": ["Hogeschool", "ICT"],
            "hierarchy_level": [0, 1],
            "parent_org_unit_id": [None, "1"],
            "active_employees": [2, 2],
            "total_fte": [Decimal("1.50")] * 2,
            "previous_active_employees": [None, None],
            "previous_total_fte": [Decimal("1.00") if previous else None] * 2,
            "total_fte_change": [Decimal("0.50") if previous else None] * 2,
        },
        schema_overrides=dict.fromkeys(("total_fte", "previous_total_fte", "total_fte_change"), DECIMAL),
    )
    version = TableVersion(snapshot_id=1, snapshot_time=datetime(2026, 11, 5, 9, 30, tzinfo=UTC)) if previous else None
    totals = data.report_totals(rows, version)
    return data.Report(rows=rows, totals=totals)


def run_app(monkeypatch: pytest.MonkeyPatch, *, previous: bool) -> AppTest:
    """Run the page with the report load and the connection stubbed."""
    st.cache_data.clear()
    st.cache_resource.clear()
    monkeypatch.setattr(data, "load_report", lambda _catalog, _conn: stub_report(previous=previous))
    monkeypatch.setattr("srdp.io.lake.get_lake_catalog", lambda _settings: STUB_CATALOG)
    return AppTest.from_file(str(APP), default_timeout=APP_TIMEOUT_SECONDS).run()


def test_app_shows_metrics_with_delta(monkeypatch: pytest.MonkeyPatch) -> None:
    """With a previous version the fte metric carries a delta."""
    at = run_app(monkeypatch, previous=True)
    assert not at.exception
    values = {m.label: (m.value, m.delta) for m in at.metric}
    assert values["Totaal FTE"] == ("1.50", "+0.50")
    assert values["Vorige stand"][0] == "05-11-2026 09:30 UTC"


def test_app_shows_geen_without_previous(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a previous version the metric says geen and has no delta."""
    at = run_app(monkeypatch, previous=False)
    assert not at.exception
    values = {m.label: (m.value, m.delta) for m in at.metric}
    assert values["Vorige stand"][0] == "geen"
    assert not values["Totaal FTE"][1]


def test_app_informs_without_platinum_table(monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing platinum table gives an info message instead of a traceback."""

    def missing_table(_catalog: object, _conn: object) -> data.Report:
        msg = "Table with name fte_per_ou does not exist"
        raise duckdb.CatalogException(msg)

    st.cache_data.clear()
    st.cache_resource.clear()
    monkeypatch.setattr(data, "load_report", missing_table)
    monkeypatch.setattr("srdp.io.lake.get_lake_catalog", lambda _settings: STUB_CATALOG)
    at = AppTest.from_file(str(APP), default_timeout=APP_TIMEOUT_SECONDS).run()
    assert not at.exception
    assert [i.value for i in at.info] == ["Nog geen platinumstand; wacht op de eerste run van de keten."]
    assert not at.metric
