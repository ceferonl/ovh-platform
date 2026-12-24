# SPDX-License-Identifier: MPL-2.0
from contextlib import closing

import dagster as dg
import polars as pl
import psycopg2
from tests.lake_connection import connect_lake

from etl.quarantine import make_quarantine_assets, quarantine_key, rejected_table
from seed import source
from srdp.io.ducklake import DuckLakeSettings
from srdp.quarantine import CHECK_NAME

EMPLOYMENT = dg.AssetKey(["quarantine", "hr_employment"])
BAD_CONTRACTS = {"100017-9": "fte_missing", "100063-9": "end_before_start", "100121-9": "cost_centre_unknown"}


def _materialize(defs: dg.Definitions) -> dg.ExecuteInProcessResult:
    return dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)


def _query(settings: DuckLakeSettings, sql: str) -> list[tuple]:
    with connect_lake(settings) as conn:
        return conn.execute(sql).fetchall()


def _passed_by_asset(result: dg.ExecuteInProcessResult) -> dict[dg.AssetKey, bool]:
    return {e.asset_key: e.passed for e in result.get_asset_check_evaluations()}


def test_bad_rows_land_in_quarantine(chain_defs, ducklake_settings) -> None:
    """One run quarantines the three bad contracts and keeps them out of silver."""
    result = _materialize(chain_defs)

    rows = _query(
        ducklake_settings, "SELECT contract_id, rejection_rule, run_id FROM ducklake.quarantine.hr_employment"
    )
    assert set(rows) == {(contract, rule, result.run_id) for contract, rule in BAD_CONTRACTS.items()}
    silver = {r[0] for r in _query(ducklake_settings, "SELECT employment_id FROM ducklake.silver.hr_employment")}
    assert silver
    assert silver.isdisjoint(BAD_CONTRACTS)
    assert result.success is True


def test_check_warns_on_bad_rows(chain_defs) -> None:
    """The employment check warns without failing the run, the others pass."""
    result = _materialize(chain_defs)

    evaluations = {e.asset_key: e for e in result.get_asset_check_evaluations()}
    assert evaluations[EMPLOYMENT].check_name == CHECK_NAME
    assert evaluations[EMPLOYMENT].passed is False
    assert evaluations[EMPLOYMENT].severity == dg.AssetCheckSeverity.WARN
    assert evaluations[dg.AssetKey(["quarantine", "hr_person"])].passed is True
    assert evaluations[dg.AssetKey(["quarantine", "hr_organisation"])].passed is True


def test_empty_quarantine_has_columns(chain_defs, ducklake_settings) -> None:
    """An entity without rejected rows still gets a table with run_id and rejection_rule."""
    _materialize(chain_defs)

    assert _query(ducklake_settings, "SELECT run_id, rejection_rule FROM ducklake.quarantine.hr_person") == []


def test_rerun_replaces_quarantine(chain_defs, ducklake_settings) -> None:
    """A second run without fix keeps three rows, all with the second run id."""
    _materialize(chain_defs)
    second = _materialize(chain_defs)

    count = _query(ducklake_settings, "SELECT count(*) FROM ducklake.quarantine.hr_employment")[0][0]
    run_ids = _query(ducklake_settings, "SELECT DISTINCT run_id FROM ducklake.quarantine.hr_employment")
    assert count == 3
    assert run_ids == [(second.run_id,)]


def test_fix_bad_empties_quarantine(chain_defs, ducklake_settings, source_dsn) -> None:
    """After fix-bad and a second run, quarantine is empty and the check passes."""
    _materialize(chain_defs)
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.fix_bad(conn)

    second = _materialize(chain_defs)

    assert _query(ducklake_settings, "SELECT count(*) FROM ducklake.quarantine.hr_employment")[0][0] == 0
    silver = {r[0] for r in _query(ducklake_settings, "SELECT employment_id FROM ducklake.silver.hr_employment")}
    assert set(BAD_CONTRACTS) <= silver
    assert _passed_by_asset(second)[EMPLOYMENT] is True


UNLINKED = "hr_employment_unlinked"


class _MemoryIOManager(dg.IOManager):
    def __init__(self) -> None:
        self.frames: dict[dg.AssetKey, pl.DataFrame] = {}

    def handle_output(self, context: dg.OutputContext, obj: pl.DataFrame) -> None:
        self.frames[context.asset_key] = obj

    def load_input(self, context: dg.InputContext) -> pl.LazyFrame:
        return self.frames[context.asset_key].lazy()


def _employment_sources() -> list[str]:
    return [rejected_table("employment"), UNLINKED]


def test_employment_reads_both_sources() -> None:
    """With two sources the employment quarantine has both silver tables as parents."""
    assets = make_quarantine_assets(_employment_sources())

    employment = next(a for a in assets if quarantine_key("employment") in a.keys)
    assert set(employment.dependency_keys) == {
        dg.AssetKey(["silver", "hr_employment_rejected"]),
        dg.AssetKey(["silver", UNLINKED]),
    }


def test_two_sources_are_concatenated() -> None:
    """Rows of both sources land in the output without superseded and without lineage."""
    io_manager = _MemoryIOManager()
    rejected_key = dg.AssetKey(["silver", "hr_employment_rejected"])
    unlinked_key = dg.AssetKey(["silver", UNLINKED])
    io_manager.frames[rejected_key] = pl.DataFrame(
        {"employment_id": ["a"], "rejection_rule": ["fte_missing"], "superseded": [False]}
    )
    io_manager.frames[unlinked_key] = pl.DataFrame(
        {"employment_id": ["b", "c"], "rejection_rule": ["person_unknown"] * 2, "superseded": [False, True]}
    )
    employment = next(
        a for a in make_quarantine_assets(_employment_sources()) if quarantine_key("employment") in a.keys
    )

    result = dg.materialize(
        [dg.AssetSpec(rejected_key), dg.AssetSpec(unlinked_key), employment],
        resources={"io_manager": io_manager},
        raise_on_error=True,
    )

    frame = io_manager.frames[quarantine_key("employment")]
    assert frame.sort("employment_id").select("employment_id", "rejection_rule").rows() == [
        ("a", "fte_missing"),
        ("b", "person_unknown"),
    ]
    assert "superseded" not in frame.columns
    metadata = result.get_asset_materialization_events()[0].materialization.metadata
    assert "dagster/column_lineage" not in metadata
