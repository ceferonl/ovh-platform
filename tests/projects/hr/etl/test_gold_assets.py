# SPDX-License-Identifier: MPL-2.0
from contextlib import closing
from datetime import UTC, datetime

import dagster as dg
import polars as pl
import psycopg2
from dagster import MetadataValue
from tests.lake_connection import connect_lake

from etl.events import MAX_MODIFIED_AT_KEY, format_utc_micros
from etl.gold import TREE_CHECK_NAME, gold_hr_organisation, make_gold_assets, watermark_metadata
from seed import source
from srdp.io.ducklake import DuckLakeSettings

BAD_CONTRACT_IDS = ("100017-9", "100063-9", "100121-9")
MUTATED_CONTRACT_ID = "100042-1"
MUTATED_EMPLOYEE_ID = "100042"


def _materialize(defs: dg.Definitions) -> dg.ExecuteInProcessResult:
    return dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)


def _query(settings: DuckLakeSettings, sql: str, params: list[str] | None = None) -> list[tuple]:
    with connect_lake(settings) as conn:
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


def test_watermark_null_for_empty_frame():
    """An empty frame gives a null watermark."""
    frame = pl.DataFrame(schema={"modified_at": pl.Datetime("us", "UTC")})

    assert isinstance(watermark_metadata(frame)[MAX_MODIFIED_AT_KEY], dg.NullMetadataValue)


def test_watermark_is_max_modified_at():
    """The watermark is the highest modified_at with microseconds and a Z suffix."""
    frame = pl.DataFrame(
        {"modified_at": [datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC)]}
    )

    assert watermark_metadata(frame)[MAX_MODIFIED_AT_KEY] == MetadataValue.text("2026-01-02T03:04:05.678901Z")


def test_gold_sets_max_modified_at(chain_defs, ducklake_settings):
    """Each gold materialization carries the watermark; hr_employee matches its table."""
    with dg.instance_for_test() as instance:
        dg.materialize(list(chain_defs.assets), resources=chain_defs.resources, instance=instance, raise_on_error=True)
        gold_keys = [dg.AssetKey(["gold", f"hr_{name}"]) for name in ("organisation", "contract", "employee")]
        metadata = {
            key: instance.get_latest_materialization_event(key).asset_materialization.metadata for key in gold_keys
        }

    assert all(MAX_MODIFIED_AT_KEY in value for value in metadata.values())
    latest = _query(ducklake_settings, "SELECT max(modified_at) FROM ducklake.gold.hr_employee")[0][0]
    employee_key = dg.AssetKey(["gold", "hr_employee"])
    assert metadata[employee_key][MAX_MODIFIED_AT_KEY].text == format_utc_micros(latest)


def test_contract_asset_reads_other_silver():
    """make_gold_assets points gold.hr_contract at the given silver employments."""
    contract = make_gold_assets("employment_linked")[1]
    parents = set(contract.asset_deps[dg.AssetKey(["gold", "hr_contract"])])
    assert dg.AssetKey(["silver", "hr_employment_linked"]) in parents
    assert dg.AssetKey(["silver", "hr_employment"]) not in parents
