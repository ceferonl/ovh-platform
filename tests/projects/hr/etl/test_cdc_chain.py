# SPDX-License-Identifier: MPL-2.0
from collections.abc import Sequence
from decimal import Decimal

import dagster as dg
import polars as pl
from polars.testing import assert_frame_equal
from tests.lake_connection import connect_lake
from tests.projects.hr.etl.cdc_events import SNAPSHOT_TS_MS, at

from etl.cdc import CDC_KEYS
from etl.gold_ods import ODS_TABLES
from seed.generate import generate
from seed.lakehouse import drop_cdc_generation
from seed.source import TABLES
from srdp.io.ducklake import DuckLakeSettings
from srdp.io.lake import LakeSettings, get_lake_catalog
from srdp.ods.tables import OdsSettings, connect, read_table

CHANGE_MS = SNAPSHOT_TS_MS + 1000
LATER_CHANGE_MS = SNAPSHOT_TS_MS + 2000
CONTENT_SCHEMAS = ("silver", "quarantine", "gold")
QUARANTINE_TABLES = ("hr_person", "hr_organisation", "hr_employment")
GOLD_TABLES = ("hr_organisation", "hr_contract", "hr_employee")
TIME_COLUMNS = ["modified_at", "valid_from", "valid_to"]
RUN_ID_COLUMN = "run_id"
CONTRACT_FTE = Decimal("0.2")
SEED_EMPLOYEES = 200


def _rows(settings: DuckLakeSettings, query: str, parameters: Sequence[object] = ()) -> list[tuple]:
    with connect_lake(settings) as conn:
        return conn.execute(query, parameters).fetchall()


def _frame(settings: DuckLakeSettings, table: str) -> pl.DataFrame:
    with connect_lake(settings) as conn:
        return conn.sql(f"SELECT * FROM ducklake.{table}").pl()


def _content_tables(settings: DuckLakeSettings) -> list[str]:
    rows = _rows(
        settings,
        "SELECT table_schema || '.' || table_name FROM information_schema.tables "
        "WHERE table_catalog = 'ducklake' AND list_contains(?, table_schema) ORDER BY 1",
        [list(CONTENT_SCHEMAS)],
    )
    return [*(name for (name,) in rows), "platinum.fte_per_ou"]


def _content(settings: DuckLakeSettings) -> dict[str, pl.DataFrame]:
    frames = {table: _frame(settings, table).drop(RUN_ID_COLUMN, strict=False) for table in _content_tables(settings)}
    return {table: frame.sort(frame.columns) for table, frame in frames.items()}


def _current_gold(settings: DuckLakeSettings) -> dict[str, pl.DataFrame]:
    frames = {table: _frame(settings, f"gold.{table}").filter(pl.col("is_current")) for table in GOLD_TABLES}
    return {table: frame.drop(TIME_COLUMNS).sort(pl.all()) for table, frame in frames.items()}


def _quarantine_counts(settings: DuckLakeSettings) -> list[int]:
    return [_rows(settings, f"SELECT count(*) FROM ducklake.quarantine.{table}")[0][0] for table in QUARANTINE_TABLES]


def _ods(entity: str) -> pl.DataFrame:
    conn = connect(OdsSettings())
    try:
        with conn.cursor() as cur:
            return read_table(cur, ODS_TABLES[entity], pl.Schema())
    finally:
        conn.close()


def _ods_surnames(employee_id: str) -> list[str]:
    return _ods("employee").filter(pl.col("employee_id") == employee_id)["surname"].to_list()


def _total_fte(settings: DuckLakeSettings, org_unit_id: str) -> Decimal:
    [(total,)] = _rows(
        settings, "SELECT total_fte FROM ducklake.platinum.fte_per_ou WHERE org_unit_id = ?", [org_unit_id]
    )
    return total


def _validity(settings: DuckLakeSettings, table: str, key_column: str, key: str) -> list[tuple]:
    return _rows(
        settings,
        f"SELECT valid_from, valid_to, is_current FROM ducklake.gold.{table} WHERE {key_column} = ? ORDER BY valid_from",
        [key],
    )


def test_update_without_mutatiedatum_reaches_gold(pad_d, ducklake_settings):
    """An update that keeps mutatiedatum gives a new current employee in Gold and the ODS."""
    pad_d.log.snapshot(generate(), SNAPSHOT_TS_MS)
    pad_d.run()
    pad_d.log.write(
        "employee", {**pad_d.log.row("employee", "100050"), "achternaam": "Verbeek"}, op="u", ts_ms=CHANGE_MS
    )
    pad_d.run()

    rows = _rows(
        ducklake_settings,
        "SELECT surname, is_current FROM ducklake.gold.hr_employee WHERE employee_id = '100050' ORDER BY valid_from",
    )
    assert rows == [("Weerdenburg", False), ("Verbeek", True)]
    assert _ods_surnames("100050") == ["Verbeek"]


def test_delete_closes_employee_everywhere(pad_d, ducklake_settings):
    """A delete closes the employee and his contract, empties the ODS row and drops his fte."""
    pad_d.log.snapshot(generate(), SNAPSHOT_TS_MS)
    pad_d.run()
    fte_before = _total_fte(ducklake_settings, "ZOR-FYS")
    pad_d.log.delete("employee", "100050", CHANGE_MS)
    pad_d.run()

    employee = _validity(ducklake_settings, "hr_employee", "employee_id", "100050")
    assert not any(is_current for _, _, is_current in employee)
    assert employee[-1][1] == at(CHANGE_MS)
    contract = _validity(ducklake_settings, "hr_contract", "contract_id", "100050-1")
    assert contract
    assert not any(is_current for _, _, is_current in contract)
    assert contract[-1][1] == at(CHANGE_MS)
    assert _rows(ducklake_settings, "SELECT contract_id, rejection_rule FROM ducklake.quarantine.hr_employment") == [
        ("100050-1", "person_deleted")
    ]
    ods_employees = _ods("employee")["employee_id"].to_list()
    assert "100050" not in ods_employees
    assert len(ods_employees) == SEED_EMPLOYEES - 1
    assert _total_fte(ducklake_settings, "ZOR-FYS") == fte_before - CONTRACT_FTE


def test_contract_delete_closes_contract(pad_d, ducklake_settings):
    """A delete of only a contract closes it in Gold and drops its fte."""
    pad_d.log.snapshot(generate(), SNAPSHOT_TS_MS)
    pad_d.run()
    fte_before = _total_fte(ducklake_settings, "ZOR-FYS")
    pad_d.log.delete("contract", "100050-1", CHANGE_MS)
    pad_d.run()

    contract = _validity(ducklake_settings, "hr_contract", "contract_id", "100050-1")
    assert not any(is_current for _, _, is_current in contract)
    assert contract[-1][1] == at(CHANGE_MS)
    employee = _validity(ducklake_settings, "hr_employee", "employee_id", "100050")
    assert [is_current for _, _, is_current in employee].count(True) == 1
    assert _rows(ducklake_settings, "SELECT count(*) FROM ducklake.quarantine.hr_employment") == [(0,)]
    assert _total_fte(ducklake_settings, "ZOR-FYS") == fte_before - CONTRACT_FTE


def test_reinsert_after_delete_shows_gap(pad_d, ducklake_settings):
    """An insert of a deleted key gives a new current version after a gap."""
    pad_d.log.snapshot(generate(), SNAPSHOT_TS_MS)
    pad_d.run()
    row = pad_d.log.row("employee", "100050")
    pad_d.log.delete("employee", "100050", CHANGE_MS)
    pad_d.log.write("employee", row, op="c", ts_ms=LATER_CHANGE_MS)
    pad_d.run()

    (_, closed_to, closed_current), (current_from, current_to, is_current) = _validity(
        ducklake_settings, "hr_employee", "employee_id", "100050"
    )
    assert (closed_to, closed_current) == (at(CHANGE_MS), False)
    assert (current_from, current_to, is_current) == (at(LATER_CHANGE_MS), None, True)
    assert current_from > closed_to


def test_invalid_update_then_delete(pad_d, ducklake_settings):
    """An invalid update keeps the last valid version, a later delete closes it."""
    pad_d.log.snapshot(generate(), SNAPSHOT_TS_MS)
    pad_d.run()
    pad_d.log.write("employee", {**pad_d.log.row("employee", "100050"), "achternaam": " "}, op="u", ts_ms=CHANGE_MS)
    pad_d.run()

    current = "SELECT surname FROM ducklake.gold.hr_employee WHERE employee_id = '100050' AND is_current"
    assert _rows(ducklake_settings, current) == [("Weerdenburg",)]
    quarantined = "SELECT employee_id, rejection_rule FROM ducklake.quarantine.hr_person"
    assert _rows(ducklake_settings, quarantined) == [("100050", "surname_missing")]

    pad_d.log.delete("employee", "100050", LATER_CHANGE_MS)
    pad_d.run()

    employee = _validity(ducklake_settings, "hr_employee", "employee_id", "100050")
    assert not any(is_current for _, _, is_current in employee)
    assert employee[-1][1] == at(LATER_CHANGE_MS)
    assert _rows(ducklake_settings, quarantined) == []


def test_two_runs_give_same_content(pad_d, ducklake_settings):
    """A second run on the same events leaves every table equal, apart from run_id."""
    pad_d.log.snapshot(generate(), SNAPSHOT_TS_MS)
    pad_d.run()
    first = _content(ducklake_settings)
    pad_d.run()
    second = _content(ducklake_settings)

    assert first.keys() == second.keys()
    for table, frame in first.items():
        assert_frame_equal(second[table], frame)


def test_reset_and_init_gives_seed_counts(pad_d, ducklake_settings):
    """Deleting every row and inserting the seed again gives the seed as current."""
    seed = generate()
    pad_d.log.snapshot(seed, SNAPSHOT_TS_MS)
    pad_d.run()
    for table, frame in reversed(list(zip(TABLES, seed, strict=True))):
        for key in frame[CDC_KEYS[table]]:
            pad_d.log.delete(table, key, CHANGE_MS)
    for table, frame in zip(TABLES, seed, strict=True):
        for row in frame.iter_rows(named=True):
            pad_d.log.write(table, row, op="c", ts_ms=LATER_CHANGE_MS)
    pad_d.run()

    counts = [
        _rows(ducklake_settings, f"SELECT count(*) FROM ducklake.gold.{table} WHERE is_current")[0][0]
        for table in GOLD_TABLES
    ]
    assert counts == [21, 212, 200]
    assert _quarantine_counts(ducklake_settings) == [0, 0, 0]


def test_resnapshot_keeps_current_content(pad_d, ducklake_settings):
    """A second snapshot of the same rows leaves the current Gold rows equal."""
    pad_d.log.snapshot(generate(), SNAPSHOT_TS_MS)
    pad_d.run()
    before = _current_gold(ducklake_settings)
    assert before["hr_employee"].height == SEED_EMPLOYEES
    pad_d.log.snapshot(generate(), CHANGE_MS)
    pad_d.run()

    after = _current_gold(ducklake_settings)
    for table, frame in before.items():
        assert_frame_equal(after[table], frame)
    assert _quarantine_counts(ducklake_settings) == [0, 0, 0]


def test_empty_topic_skips_downstream(pad_d, ducklake_settings):
    """Without organisation events the run succeeds and Gold is not materialized."""
    for row in generate().employees.iter_rows(named=True):
        pad_d.log.write("employee", row, op="r", ts_ms=SNAPSHOT_TS_MS)
    result = pad_d.run()

    materialized = {event.asset_key for event in result.get_asset_materialization_events()}
    assert result.success
    assert dg.AssetKey(["silver", "hr_person"]) in materialized
    assert dg.AssetKey(["gold", "hr_organisation"]) not in materialized


def test_new_generation_keeps_current_gold(pad_d, ducklake_settings):
    """A reset and a new snapshot from offset 0 keep the current Gold rows equal."""
    pad_d.log.snapshot(generate(), SNAPSHOT_TS_MS)
    pad_d.run()
    before = _current_gold(ducklake_settings)
    drop_cdc_generation(get_lake_catalog(LakeSettings()))
    pad_d.new_generation().snapshot(generate(), CHANGE_MS)
    pad_d.run()

    after = _current_gold(ducklake_settings)
    for table, frame in before.items():
        assert_frame_equal(after[table], frame)


def test_new_generation_drops_vanished_row(pad_d, ducklake_settings):
    """An employee missing from the new snapshot has no current Gold row."""
    seed = generate()
    pad_d.log.snapshot(seed, SNAPSHOT_TS_MS)
    pad_d.run()
    drop_cdc_generation(get_lake_catalog(LakeSettings()))
    without_employee = pl.col("employee_id") != "100050"
    pad_d.new_generation().snapshot(
        seed._replace(
            employees=seed.employees.filter(without_employee), contracts=seed.contracts.filter(without_employee)
        ),
        CHANGE_MS,
    )
    pad_d.run()

    current = _current_gold(ducklake_settings)
    assert "100050" not in current["hr_employee"]["employee_id"]
    assert "100050-1" not in current["hr_contract"]["contract_id"]
    assert current["hr_employee"].height == SEED_EMPLOYEES - 1


def test_mode_switch_keeps_gold(mode_switch, ducklake_settings):
    """Pad A, then CDC from a new generation, then pad A again, give the same current Gold."""
    mode_switch.run_pad_a()
    pad_a = _current_gold(ducklake_settings)
    assert pad_a["hr_employee"].height == SEED_EMPLOYEES
    drop_cdc_generation(get_lake_catalog(LakeSettings()))
    mode_switch.run_pad_d()
    pad_d = _current_gold(ducklake_settings)
    mode_switch.run_pad_a()
    pad_a_again = _current_gold(ducklake_settings)

    for table, frame in pad_a.items():
        assert_frame_equal(pad_d[table], frame)
        assert_frame_equal(pad_a_again[table], frame)
