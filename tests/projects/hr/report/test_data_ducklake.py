# SPDX-License-Identifier: MPL-2.0
from contextlib import closing
from decimal import Decimal

import dagster as dg
import polars as pl
import psycopg2
from report.data import load_report

from seed import lakehouse, source
from srdp.io.lake import LakeSettings, get_lake_catalog

CHANGED_UNITS = {"TEC-ICT", "TEC", "DH"}
FTE_DELTA = Decimal("0.4")


def _materialize(defs: dg.Definitions) -> dg.ExecuteInProcessResult:
    return dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)


def _mutate_fte(source_dsn: str) -> None:
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.mutate_fte(conn)


def test_report_equals_platinum(chain_defs):
    """After one run the report columns equal platinum.fte_per_ou and there is no previous version."""
    _materialize(chain_defs)
    catalog = get_lake_catalog(LakeSettings())
    with catalog.connect() as conn:
        report = load_report(catalog, conn)
        # An independent literal query, not CURRENT_SQL, so a wrong CURRENT_SQL fails the test.
        platinum = conn.sql(
            "SELECT org_unit_id, active_employees, total_fte FROM ducklake.platinum.fte_per_ou ORDER BY org_unit_id"
        ).pl()
        root = conn.execute(
            "SELECT active_employees, total_fte FROM ducklake.platinum.fte_per_ou WHERE parent_org_unit_id IS NULL"
        ).fetchone()
    assert report.rows.select("org_unit_id", "active_employees", "total_fte").equals(platinum)
    assert (report.totals.active_employees, report.totals.total_fte) == root
    assert report.totals.previous_version is None


def test_report_shows_mutate_fte(chain_defs, source_dsn):
    """mutate-fte and a run give TEC-ICT, TEC and DH a change of 0.4 against the run before."""
    _materialize(chain_defs)
    _mutate_fte(source_dsn)
    _materialize(chain_defs)
    # The schedule run without a change must not hide the difference.
    _materialize(chain_defs)
    catalog = get_lake_catalog(LakeSettings())
    with catalog.connect() as conn:
        report = load_report(catalog, conn)
    changed = report.rows.filter(pl.col("total_fte_change") != 0)
    assert set(changed["org_unit_id"]) == CHANGED_UNITS
    assert set(changed["total_fte_change"]) == {FTE_DELTA}
    assert report.totals.total_fte - report.totals.previous_total_fte == FTE_DELTA


def test_report_reads_read_only(chain_defs, source_dsn, monkeypatch):
    """A read-only attach (the reader's DUCKLAKE_READ_ONLY) loads the report with a previous version."""
    _materialize(chain_defs)
    _mutate_fte(source_dsn)
    _materialize(chain_defs)
    monkeypatch.setenv("DUCKLAKE_READ_ONLY", "true")
    reader = get_lake_catalog(LakeSettings())
    with reader.connect() as conn:
        report = load_report(reader, conn)
    assert report.totals.previous_version is not None
    assert report.totals.total_fte - report.totals.previous_total_fte == FTE_DELTA


def test_report_ignores_versions_before_reset(chain_defs, source_dsn):
    """After seed reset's drop of the lakehouse schemas and a new run there is no previous version."""
    _materialize(chain_defs)
    _mutate_fte(source_dsn)
    _materialize(chain_defs)
    lakehouse.drop_schemas(get_lake_catalog(LakeSettings()))
    lakehouse.drop_pipeline_state()
    _materialize(chain_defs)
    catalog = get_lake_catalog(LakeSettings())
    with catalog.connect() as conn:
        report = load_report(catalog, conn)
    assert report.totals.previous_version is None
    assert (
        report.rows.select(["previous_active_employees", "previous_total_fte", "total_fte_change"]).null_count().row(0)
        == (report.rows.height,) * 3
    )
