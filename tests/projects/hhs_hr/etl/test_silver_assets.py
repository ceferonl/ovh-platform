# SPDX-License-Identifier: MPL-2.0
import importlib
from contextlib import closing

import dagster as dg
import psycopg2
import pytest

from seed import source
from srdp.io.ducklake import DuckLakeSettings, setup_ducklake

EMPLOYMENT_REJECTED = dg.AssetKey(["silver", "hr_employment_rejected"])


@pytest.fixture
def chain_defs(source_dsn, ducklake_settings, monkeypatch):
    """The hhs-hr definitions against the seeded source with the three bad contracts."""
    monkeypatch.setenv("HR_SOURCE_DSN", source_dsn)
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.inject_bad(conn)
    return importlib.reload(importlib.import_module("etl.definitions")).defs


def _materialize(defs: dg.Definitions) -> dg.ExecuteInProcessResult:
    return dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)


def _count(settings: DuckLakeSettings, table: str) -> int:
    with setup_ducklake(settings) as conn:
        return conn.execute(f"SELECT count(*) FROM ducklake.{table}").fetchone()[0]


def test_chain_separates_bad_contracts(chain_defs, ducklake_settings):
    """With the bad contracts injected, silver rejects exactly those three."""
    result = _materialize(chain_defs)

    with setup_ducklake(ducklake_settings) as conn:
        rejected = conn.execute("SELECT contract_id, rejection_rule FROM ducklake.silver.hr_employment_rejected")
        rules = dict(rejected.fetchall())
    assert rules == {
        "100017-9": "fte_missing",
        "100063-9": "end_before_start",
        "100121-9": "cost_centre_unknown",
    }
    assert _count(ducklake_settings, "silver.hr_employment") == 212
    assert _count(ducklake_settings, "silver.hr_person") == 200
    assert _count(ducklake_settings, "silver.hr_organisation") == 21
    assert _count(ducklake_settings, "silver.hr_person_rejected") == 0
    assert _count(ducklake_settings, "silver.hr_organisation_rejected") == 0
    events = {e.asset_key: e.materialization for e in result.get_asset_materialization_events()}
    assert events[EMPLOYMENT_REJECTED].metadata["rejected"].value == 3


def test_fix_bad_empties_rejected(chain_defs, ducklake_settings, source_dsn):
    """After fix-bad and a second run, no contract is rejected any more."""
    _materialize(chain_defs)
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.fix_bad(conn)

    _materialize(chain_defs)

    assert _count(ducklake_settings, "silver.hr_employment_rejected") == 0
    assert _count(ducklake_settings, "silver.hr_employment") == 215
    assert _count(ducklake_settings, "bronze.hr_contract") == 218
