# SPDX-License-Identifier: MPL-2.0
from contextlib import closing

import dagster as dg
import psycopg2

from etl.gold import TREE_CHECK_NAME, gold_hr_organisation
from seed import source
from srdp.io.ducklake import DuckLakeSettings, setup_ducklake

BAD_CONTRACT_IDS = ("100017-9", "100063-9", "100121-9")
MUTATED_CONTRACT_ID = "100042-1"
MUTATED_EMPLOYEE_ID = "100042"


def _materialize(defs: dg.Definitions) -> dg.ExecuteInProcessResult:
    return dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)


def _query(settings: DuckLakeSettings, sql: str, params: list[str] | None = None) -> list[tuple]:
    with setup_ducklake(settings) as conn:
        return conn.execute(sql, params or []).fetchall()


def _count(settings: DuckLakeSettings, table: str) -> int:
    return _query(settings, f"SELECT count(*) FROM ducklake.{table}")[0][0]


def test_chain_fills_gold(chain_defs, ducklake_settings):
    """After one run gold holds the valid rows and none of the rejected contracts."""
    result = _materialize(chain_defs)

    assert _count(ducklake_settings, "gold.hr_contract") == 212
    assert _count(ducklake_settings, "gold.hr_employee") == 200
    assert _count(ducklake_settings, "gold.hr_organisation") == 21
    rejected = _query(
        ducklake_settings,
        "SELECT contract_id FROM ducklake.gold.hr_contract WHERE contract_id IN (?, ?, ?)",
        list(BAD_CONTRACT_IDS),
    )
    assert rejected == []
    tree = [e for e in result.get_asset_check_evaluations() if e.check_name == TREE_CHECK_NAME]
    assert [e.passed for e in tree] == [True]


def test_tree_check_does_not_block():
    """The tree check on gold.hr_organisation does not block downstream assets."""
    (spec,) = gold_hr_organisation.check_specs
    assert spec.name == TREE_CHECK_NAME
    assert spec.blocking is False


def test_mutate_fte_versions_gold(chain_defs, ducklake_settings, source_dsn):
    """A changed fte adds a second contract version and moves the employee modified_at."""
    _materialize(chain_defs)
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.mutate_fte(conn)

    _materialize(chain_defs)

    assert _count(ducklake_settings, "gold.hr_contract") == 213
    versions = _query(
        ducklake_settings,
        "SELECT fte, is_current, valid_from, valid_to, modified_at FROM ducklake.gold.hr_contract "
        "WHERE contract_id = ? ORDER BY valid_from",
        [MUTATED_CONTRACT_ID],
    )
    assert [(float(fte), current) for fte, current, *_ in versions] == [(0.6, False), (1.0, True)]
    assert versions[0][3] == versions[1][2]
    employees = _query(
        ducklake_settings,
        "SELECT modified_at FROM ducklake.gold.hr_employee WHERE employee_id = ?",
        [MUTATED_EMPLOYEE_ID],
    )
    assert employees == [(versions[1][4],)]


def test_fix_bad_brings_contracts_to_gold(chain_defs, ducklake_settings, source_dsn):
    """After fix-bad and a second run each formerly rejected contract has one gold row."""
    _materialize(chain_defs)
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.fix_bad(conn)

    _materialize(chain_defs)

    rows = _query(
        ducklake_settings,
        "SELECT contract_id, count(*) FROM ducklake.gold.hr_contract WHERE contract_id IN (?, ?, ?) "
        "GROUP BY contract_id ORDER BY contract_id",
        list(BAD_CONTRACT_IDS),
    )
    assert rows == [(contract_id, 1) for contract_id in BAD_CONTRACT_IDS]
