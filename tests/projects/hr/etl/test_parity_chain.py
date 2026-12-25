# SPDX-License-Identifier: MPL-2.0
"""The comparison run of ``tests/parity`` on local lakes, without the Compose stack of ``just lake-parity``."""

from contextlib import closing
from datetime import UTC, date, datetime
from functools import partial
from typing import TYPE_CHECKING

import pytest
from pydantic import Secret
from tests.parity import chain
from tests.parity.chain import run_route
from tests.parity.report import compare_runs
from tests.projects.hr.etl.cdc_events import SNAPSHOT_TS_MS, EventLog

from etl.routes import pad_a_assets, pad_d_assets
from seed.generate import generate
from seed.settings import SourceSettings
from srdp.io.lake import LakeSettings, get_lake_catalog

if TYPE_CHECKING:
    from srdp.io.lake import LakeCatalog

GOLD_ROWS = {"gold.hr_contract": 212, "gold.hr_employee": 200, "gold.hr_organisation": 21}


@pytest.fixture
def ducklake(ducklake_settings) -> "LakeCatalog":
    """A fresh DuckLake catalog with local data files."""
    return get_lake_catalog(LakeSettings(format="ducklake"))


@pytest.fixture
def source_route(source_dsn):
    """The route from a seeded source database, for a catalog."""
    return partial(pad_a_assets, SourceSettings(dsn=Secret(source_dsn)))


@pytest.fixture
def cdc_route():
    """The route from fake CDC topics with a snapshot of the seed, for a catalog."""
    log = EventLog()
    log.snapshot(generate(), SNAPSHOT_TS_MS)
    return partial(pad_d_assets, log.consumer)


def test_each_run_starts_from_an_empty_lake(ducklake, source_route, cdc_route, tmp_path):
    """A route reads its whole source again, and leaves no table of the route before it."""
    with closing(ducklake.connect(writer=True)) as conn:
        conn.execute("CREATE SCHEMA ducklake.gold")
        conn.execute("CREATE TABLE ducklake.gold.leftover (id INTEGER)")
    first = run_route(ducklake, source_route(ducklake), tmp_path / "first")
    second = run_route(ducklake, source_route(ducklake), tmp_path / "second")
    cdc = run_route(ducklake, cdc_route(ducklake), tmp_path / "cdc")

    for run in (first, second, cdc):
        assert set(run.tables) == run.planned == run.written == {*GOLD_ROWS, "platinum.fte_per_ou"}
        assert {name: run.tables[name].height for name in GOLD_ROWS} == GOLD_ROWS
    assert first.bronze_rows == second.bronze_rows
    assert first.bronze_rows == {
        "bronze.hr_contract": 212,
        "bronze.hr_employee": 200,
        "bronze.hr_organisation_unit": 21,
    }
    assert cdc.bronze_rows == {
        "bronze.hr_cdc_contract": 212, "bronze.hr_cdc_employee": 200, "bronze.hr_cdc_organisation_unit": 21
    }  # fmt: skip


def test_empty_topics_are_a_problem(ducklake, tmp_path):
    """Topics without a message give no table, and the comparison says so."""
    run = run_route(ducklake, pad_d_assets(EventLog().consumer, ducklake), tmp_path)

    problems = compare_runs("CDC topics", run, run).problems

    assert "bronze.hr_cdc_employee: no rows from the source on DuckLake" in problems
    assert "gold.hr_employee: the asset did not run on DuckLake" in problems


def test_run_notes_the_date_at_start_and_end(ducklake, tmp_path, monkeypatch):
    """A run over midnight UTC has two dates, because its assets can have used both."""
    moments = iter([datetime(2026, 12, 25, 23, 59, tzinfo=UTC), datetime(2026, 12, 26, 0, 1, tzinfo=UTC)])

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            return next(moments)

    monkeypatch.setattr(chain, "datetime", Clock)

    run = run_route(ducklake, pad_d_assets(EventLog().consumer, ducklake), tmp_path)

    assert run.dates == {date(2026, 12, 25), date(2026, 12, 26)}


@pytest.mark.lakekeeper
@pytest.mark.parametrize("route", ["source_route", "cdc_route"])
def test_formats_agree_on_the_seed(ducklake, iceberg_lake_allowall, route, request, tmp_path):
    """Both formats give the same gold and platinum from the seed, see ``just iceberg-probe-test``."""
    assets = request.getfixturevalue(route)
    iceberg = iceberg_lake_allowall.writer

    comparison = compare_runs(
        route,
        run_route(ducklake, assets(ducklake), tmp_path / "ducklake"),
        run_route(iceberg, assets(iceberg), tmp_path / "iceberg"),
    )

    assert comparison.problems == []
    rows = {diff.table: (diff.rows_ducklake, diff.rows_iceberg) for diff in comparison.tables}
    assert {name: rows[name] for name in GOLD_ROWS} == {name: (n, n) for name, n in GOLD_ROWS.items()}
    assert rows["platinum.fte_per_ou"][0] > 0
