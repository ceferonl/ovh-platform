# SPDX-License-Identifier: MPL-2.0
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest
from tests.projects.hhs_hr.etl.cdc_events import LOAD_ID, SNAPSHOT_TS_MS, EventLog, at

from etl.cdc import parse_change
from etl.cdc_silver import cdc_employments, cdc_persons, change_versions
from seed.generate import generate

FIXTURES = Path(__file__).parent / "fixtures" / "debezium"


def _seed_log() -> EventLog:
    log = EventLog()
    log.snapshot(generate(), SNAPSHOT_TS_MS)
    return log


def _recorded_bronze(table: str) -> pl.DataFrame:
    messages = json.loads((FIXTURES / f"{table}.json").read_text())
    rows = [
        {
            **parse_change(json.dumps(message["key"]).encode(), json.dumps(message["value"]).encode(), 0, offset),
            "_dlt_load_id": LOAD_ID,
            "_dlt_id": f"{table}-{offset}",
        }
        for offset, message in enumerate(messages)
    ]
    return pl.DataFrame(rows, infer_schema_length=None)


def test_recorded_tie_keeps_update_first():
    """In the recorded events the update of 999001 comes before its delete in time."""
    versions = change_versions(_recorded_bronze("employee"), "employee_id").filter(pl.col("employee_id") == "999001")
    assert versions["_cdc_op"].to_list() == ["c", "u"]
    created, updated = versions.iter_rows(named=True)
    assert created["mutatiedatum"] < updated["mutatiedatum"] < updated["deleted_at"]
    assert created["deleted_at"] == updated["deleted_at"]


def test_versions_rise_when_clock_goes_back():
    """A later offset with an earlier source time is one microsecond later."""
    log = _seed_log()
    log.write("employee", {**log.row("employee", "100050"), "achternaam": "Twee"}, op="u", ts_ms=SNAPSHOT_TS_MS - 5)
    versions = change_versions(log.bronze("employee"), "employee_id").filter(pl.col("employee_id") == "100050")
    first, second = versions["mutatiedatum"]
    assert second - first == timedelta(microseconds=1)


def test_duplicate_offset_is_one_version():
    """A message loaded twice gives one version."""
    bronze = _seed_log().bronze("employee")
    twice = pl.concat([bronze, bronze.with_columns(pl.col("_dlt_id") + "-again")])
    assert change_versions(twice, "employee_id").height == bronze.height


def test_insert_after_delete_is_live():
    """Versions before a delete carry its time, a new insert after it has none."""
    log = _seed_log()
    log.delete("employee", "100050", SNAPSHOT_TS_MS + 1000)
    log.write("employee", log.row("employee", "100050"), op="c", ts_ms=SNAPSHOT_TS_MS + 2000)
    versions = change_versions(log.bronze("employee"), "employee_id").filter(pl.col("employee_id") == "100050")
    assert versions["deleted_at"].is_null().to_list() == [False, True]


def test_source_mutatiedatum_is_kept():
    """The source mutatiedatum moves to source_mutatiedatum."""
    employees = generate().employees
    source = employees.filter(pl.col("employee_id") == "100050")["mutatiedatum"].item()
    versions = change_versions(_seed_log().bronze("employee"), "employee_id").filter(pl.col("employee_id") == "100050")
    assert versions.columns[-2:] == ["source_mutatiedatum", "deleted_at"]
    assert versions["source_mutatiedatum"].to_list() == [source]
    assert versions["mutatiedatum"].to_list() == [at(SNAPSHOT_TS_MS)]


def test_missing_null_column_is_added():
    """A bronze frame without tussenvoegsel still cleans, with a null prefix."""
    bronze = _seed_log().bronze("employee").drop("tussenvoegsel")
    split = cdc_persons(bronze)
    assert split.rejected.is_empty()
    assert split.valid["surnamePrefix"].is_null().all()


def test_person_rows_carry_deleted_at():
    """The valid persons of pad D end with deleted_at, filled for a deleted one."""
    log = _seed_log()
    log.delete("employee", "100050", SNAPSHOT_TS_MS + 1000)
    valid = cdc_persons(log.bronze("employee")).valid
    assert valid.columns[-1] == "deleted_at"
    deleted = valid.filter(pl.col("primaryCode").struct.field("code") == "100050")["deleted_at"]
    assert deleted.to_list() == [at(SNAPSHOT_TS_MS + 1000)]


@pytest.mark.parametrize(
    ("rule", "changes"),
    [
        ("contract_id_missing", {"contract_id": " "}),
        ("contract_type_unknown", {"contracttype": "X"}),
        ("fte_missing", {"fte": None}),
        ("fte_out_of_range", {"fte": Decimal("1.5")}),
        ("start_date_missing", {"startdatum": None}),
        ("end_before_start", {"einddatum": date(1990, 1, 1)}),
        ("end_date_missing", {"contracttype": "T", "einddatum": None}),
    ],
)
def test_row_rule_rejects_cdc_contract(rule, changes):
    """Each row rule rejects a contract event in pad D."""
    log = _seed_log()
    log.write("contract", {**log.row("contract", "100050-1"), **changes}, op="u", ts_ms=SNAPSHOT_TS_MS + 1000)
    rejected = cdc_employments(log.bronze("contract")).rejected
    assert rejected.filter(~pl.col("superseded"))["rejection_rule"].to_list() == [rule]


def test_rejected_then_deleted_is_superseded():
    """A rejected version whose contract is deleted afterwards is superseded."""
    log = _seed_log()
    log.write("contract", {**log.row("contract", "100050-1"), "fte": None}, op="u", ts_ms=SNAPSHOT_TS_MS + 1000)
    log.delete("contract", "100050-1", SNAPSHOT_TS_MS + 2000)
    rejected = cdc_employments(log.bronze("contract")).rejected
    assert rejected.select("contract_id", "rejection_rule", "superseded").rows() == [("100050-1", "fte_missing", True)]
