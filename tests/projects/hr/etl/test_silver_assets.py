# SPDX-License-Identifier: MPL-2.0
from contextlib import closing

import dagster as dg
import psycopg2
from tests.lake_connection import connect_lake

from seed import source
from srdp.io.ducklake import DuckLakeSettings

EMPLOYMENT_REJECTED = dg.AssetKey(["silver", "hr_employment_rejected"])


def _materialize(defs: dg.Definitions) -> dg.ExecuteInProcessResult:
    return dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)


def _count(settings: DuckLakeSettings, table: str) -> int:
    with connect_lake(settings) as conn:
        return conn.execute(f"SELECT count(*) FROM ducklake.{table}").fetchone()[0]


def test_chain_separates_bad_contracts(chain_defs, ducklake_settings):
    """With the bad contracts injected, silver rejects exactly those three."""
    result = _materialize(chain_defs)

    with connect_lake(ducklake_settings) as conn:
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
    """After fix-bad and a second run, only superseded contract versions stay rejected."""
    _materialize(chain_defs)
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.fix_bad(conn)

    _materialize(chain_defs)

    with connect_lake(ducklake_settings) as conn:
        superseded = conn.execute("SELECT superseded FROM ducklake.silver.hr_employment_rejected").fetchall()
    assert sorted(superseded) == [(True,)] * 3
    assert _count(ducklake_settings, "silver.hr_employment") == 215
    assert _count(ducklake_settings, "bronze.hr_contract") == 218
