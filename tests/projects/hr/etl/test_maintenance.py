# SPDX-License-Identifier: MPL-2.0
"""Tests for the lake maintenance of the hr code location against the report."""

import os
import time
from contextlib import closing
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import dagster as dg
import duckdb
import psycopg2
from report.data import load_report
from tests.lake_connection import METADATA, _age_catalog, _catalog_files, _files

from seed import source
from srdp.io.lake import LakeSettings, get_lake_catalog
from srdp.maintenance import LakeMaintenanceSettings, make_lake_maintenance_job

AGE_DAYS = 30


def _materialize(defs: dg.Definitions) -> None:
    dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)


def _mutate_fte(source_dsn: str) -> None:
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.mutate_fte(conn)


def _two_states(defs: dg.Definitions, source_dsn: str) -> None:
    _materialize(defs)
    _mutate_fte(source_dsn)
    _materialize(defs)


def _age_lake(conn: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    for table, column in (
        ("ducklake_snapshot", "snapshot_time"),
        ("ducklake_files_scheduled_for_deletion", "schedule_start"),
    ):
        conn.execute(f"UPDATE {METADATA}.{table} SET {column} = {column} - INTERVAL {AGE_DAYS} DAY")
    _age_catalog(conn, timedelta(days=AGE_DAYS))
    then = time.time() - AGE_DAYS * 86400
    for path in (tmp_path / "lake").rglob("*"):
        if path.is_file():
            os.utime(path, (then, then))


def _run_twice(job: dg.JobDefinition, conn: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    """Only the second run deletes the files that the first one released."""
    job.execute_in_process()
    _age_lake(conn, tmp_path)
    job.execute_in_process()


def _write_scratch(conn: duckdb.DuckDBPyConnection, value: int) -> None:
    conn.execute(f"CREATE OR REPLACE TABLE ducklake.bronze.scratch AS SELECT {value} AS v FROM range(1000)")


def _standstill(job: dg.JobDefinition, conn: duckdb.DuckDBPyConnection, tmp_path: Path) -> str:
    """Age the lake 30 days and maintain it. Returns the file of a table that was replaced before that."""
    before = _files(tmp_path)
    _write_scratch(conn, 0)
    (replaced,) = _files(tmp_path) - before
    _write_scratch(conn, 1)
    _age_lake(conn, tmp_path)
    _run_twice(job, conn, tmp_path)
    return replaced


def test_report_keeps_previous_after_standstill(chain_defs, source_dsn, tmp_path):
    """After 30 days without a chain run and two maintenance runs the report still shows the change of 0.4."""
    _two_states(chain_defs, source_dsn)
    catalog = get_lake_catalog(LakeSettings())
    with catalog.connect(writer=True) as conn:
        before = load_report(catalog, conn)
        replaced = _standstill(chain_defs.resolve_job_def("lake_maintenance_job"), conn, tmp_path)
        after = load_report(catalog, conn)
        assert after.rows.equals(before.rows)
        assert after.totals.total_fte - after.totals.previous_total_fte == Decimal("0.4")
        assert replaced not in _files(tmp_path)
        assert _catalog_files(conn) <= _files(tmp_path)


def test_without_kept_versions_previous_is_gone(chain_defs, source_dsn, tmp_path):
    """The same run without kept versions loses the previous state, so the age alone is not enough."""
    _two_states(chain_defs, source_dsn)
    catalog = get_lake_catalog(LakeSettings())
    job = make_lake_maintenance_job(catalog, LakeMaintenanceSettings(), [])
    with catalog.connect(writer=True) as conn:
        assert load_report(catalog, conn).totals.previous_version is not None
        _standstill(job, conn, tmp_path)
        assert load_report(catalog, conn).totals.previous_version is None
