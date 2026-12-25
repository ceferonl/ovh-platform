# SPDX-License-Identifier: MPL-2.0
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import polars as pl
import polars.selectors as cs
import pytest
from tests.projects.hr.etl.cdc_events import LOAD_ID, SNAPSHOT_TS_MS, EventLog, at

from etl.cdc import CDC_KEYS
from etl.cdc_silver import cdc_employments, cdc_organisations, cdc_persons, change_versions, link_employments
from etl.silver import SilverSplit
from seed.generate import generate
from srdp.cdc import parse_change
from srdp.quarantine import quarantine_rows

FIXTURES = Path(__file__).parent / "fixtures" / "debezium"
UNIT = "ZOR-FYS"
UNKNOWN_EMPLOYEE = "777777"


def _seed_log() -> EventLog:
    log = EventLog()
    log.snapshot(generate(), SNAPSHOT_TS_MS)
    return log


def _recorded_bronze(table: str) -> pl.DataFrame:
    messages = json.loads((FIXTURES / f"{table}.json").read_text())
    rows = [
        {
            **parse_change(json.dumps(message["value"]).encode(), CDC_KEYS[table], 0, offset),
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
    versions = change_versions(twice, "employee_id")
    assert versions.height == bronze.height
    assert not versions["_dlt_id"].str.ends_with("-again").any()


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


def _link(log: EventLog) -> SilverSplit:
    changes = log.bronze("contract")
    persons = cdc_persons(log.bronze("employee")).valid
    organisations = cdc_organisations(log.bronze("organisation_unit"), persons).valid
    return link_employments(changes, cdc_employments(changes).valid, persons, organisations)


def _linked_ids(split: SilverSplit) -> set[str]:
    return set(split.valid["employment_id"])


def _unlinked(split: SilverSplit) -> list[tuple[str, str]]:
    return split.rejected.filter(~pl.col("superseded")).select("contract_id", "rejection_rule").rows()


def _seed_unit(unit_id: str) -> dict[str, object]:
    return generate().organisation_units.filter(pl.col("org_unit_id") == unit_id).row(0, named=True)


def _other_department() -> dict[str, object]:
    units = generate().organisation_units
    return units.filter((pl.col("type") == "department") & (pl.col("org_unit_id") != UNIT)).row(0, named=True)


def _faculty_of_unit() -> str:
    faculty = _seed_unit(str(_seed_unit(UNIT)["parent_id"]))
    assert faculty["type"] == "faculty"
    return str(faculty["org_unit_id"])


def _contract_rows(split: SilverSplit, contract_id: str) -> pl.DataFrame:
    return split.valid.filter(pl.col("employment_id") == contract_id)


def test_link_person_unknown():
    """A contract of an employee without a valid version is unlinked."""
    log = _seed_log()
    log.write(
        "contract",
        {**log.row("contract", "100050-1"), "contract_id": "777777-1", "employee_id": UNKNOWN_EMPLOYEE},
        op="c",
        ts_ms=SNAPSHOT_TS_MS + 1000,
    )
    split = _link(log)
    assert ("777777-1", "person_unknown") in _unlinked(split)
    assert "777777-1" not in _linked_ids(split)


def test_link_person_deleted_closes():
    """A contract of a deleted employee stays as history, closed at the delete."""
    log = _seed_log()
    log.delete("employee", "100050", SNAPSHOT_TS_MS + 1000)
    split = _link(log)
    assert _unlinked(split) == [("100050-1", "person_deleted")]
    row = _contract_rows(split, "100050-1").row(0, named=True)
    assert row["deleted_at"] == at(SNAPSHOT_TS_MS + 1000)


def test_link_after_delete_not_in_gold():
    """A contract version from after the employee's delete is not linked."""
    log = _seed_log()
    log.delete("employee", "100050", SNAPSHOT_TS_MS + 1000)
    log.write("contract", {**log.row("contract", "100050-1"), "fte": 0.4}, op="u", ts_ms=SNAPSHOT_TS_MS + 2000)
    split = _link(log)
    assert _contract_rows(split, "100050-1")["modified_at"].to_list() == [at(SNAPSHOT_TS_MS)]
    unlinked = split.rejected.filter(~pl.col("superseded"))
    assert unlinked.select("contract_id", "rejection_rule").rows() == [("100050-1", "person_deleted")]
    assert unlinked["mutatiedatum"].to_list() == [at(SNAPSHOT_TS_MS + 2000)]


def test_link_org_not_department():
    """A contract on a faculty is unlinked with organisation_not_department."""
    log = _seed_log()
    contract = {**log.row("contract", "100050-1"), "org_unit_id": _faculty_of_unit()}
    log.write("contract", contract, op="u", ts_ms=SNAPSHOT_TS_MS + 1000)
    split = _link(log)
    assert _unlinked(split) == [("100050-1", "organisation_not_department")]
    assert _contract_rows(split, "100050-1")["modified_at"].to_list() == [at(SNAPSHOT_TS_MS)]


def test_link_org_deleted_closes():
    """A contract of a deleted unit gets organisation_deleted and is closed."""
    log = _seed_log()
    log.delete("organisation_unit", UNIT, SNAPSHOT_TS_MS + 1000)
    split = _link(log)
    unit_contracts = set(generate().contracts.filter(pl.col("org_unit_id") == UNIT)["contract_id"])
    assert unit_contracts
    assert sorted(_unlinked(split)) == sorted((cid, "organisation_deleted") for cid in unit_contracts)
    closed = split.valid.filter(pl.col("employment_id").is_in(unit_contracts))
    assert set(closed["employment_id"]) == unit_contracts
    assert closed["deleted_at"].to_list() == [at(SNAPSHOT_TS_MS + 1000)] * len(unit_contracts)


def test_link_cost_centre_unknown():
    """A filled cost centre of no unit is unlinked with cost_centre_unknown."""
    log = _seed_log()
    log.write(
        "contract", {**log.row("contract", "100050-1"), "kostenplaats": "0000"}, op="u", ts_ms=SNAPSHOT_TS_MS + 1000
    )
    split = _link(log)
    assert _unlinked(split) == [("100050-1", "cost_centre_unknown")]
    assert _contract_rows(split, "100050-1")["modified_at"].to_list() == [at(SNAPSHOT_TS_MS)]


def test_cost_centre_unit_delete_is_ignored():
    """Deleting the unit behind a contract's cost centre leaves it linked and open."""
    department = _other_department()
    log = _seed_log()
    contract = {**log.row("contract", "100050-1"), "kostenplaats": department["kostenplaats"]}
    log.write("contract", contract, op="u", ts_ms=SNAPSHOT_TS_MS + 1000)
    log.delete("organisation_unit", str(department["org_unit_id"]), SNAPSHOT_TS_MS + 2000)
    split = _link(log)
    assert "100050-1" not in {contract_id for contract_id, _ in _unlinked(split)}
    rows = _contract_rows(split, "100050-1")
    assert rows.height == 2
    assert rows["deleted_at"].is_null().all()


def test_late_person_links_contract():
    """A contract that came before its employee is linked once he arrives."""
    log = _seed_log()
    log.write(
        "contract",
        {**log.row("contract", "100050-1"), "contract_id": "777777-1", "employee_id": UNKNOWN_EMPLOYEE},
        op="c",
        ts_ms=SNAPSHOT_TS_MS + 1000,
    )
    log.write(
        "employee",
        {**log.row("employee", "100050"), "employee_id": UNKNOWN_EMPLOYEE},
        op="c",
        ts_ms=SNAPSHOT_TS_MS + 2000,
    )
    split = _link(log)
    assert _unlinked(split) == []
    assert _contract_rows(split, "777777-1")["deleted_at"].to_list() == [None]


def test_unit_gone_and_back_links_again():
    """A unit that is deleted and inserted again gives an open contract."""
    log = _seed_log()
    log.delete("organisation_unit", UNIT, SNAPSHOT_TS_MS + 1000)
    log.write("organisation_unit", log.row("organisation_unit", UNIT), op="c", ts_ms=SNAPSHOT_TS_MS + 2000)
    split = _link(log)
    assert _unlinked(split) == []
    assert _contract_rows(split, "100050-1")["deleted_at"].to_list() == [None]


def test_contract_in_unit_gap_links_again():
    """A contract version from while its unit was gone is linked once it returns."""
    log = _seed_log()
    log.delete("organisation_unit", UNIT, SNAPSHOT_TS_MS + 1000)
    log.write("contract", {**log.row("contract", "100050-1"), "fte": 0.4}, op="u", ts_ms=SNAPSHOT_TS_MS + 1500)
    log.write("organisation_unit", log.row("organisation_unit", UNIT), op="c", ts_ms=SNAPSHOT_TS_MS + 2000)
    split = _link(log)
    assert _unlinked(split) == []
    assert _contract_rows(split, "100050-1")["modified_at"].to_list() == [at(SNAPSHOT_TS_MS), at(SNAPSHOT_TS_MS + 1500)]


def test_unlinked_then_rejected_is_superseded():
    """An unlinked version followed by a rejected version is superseded."""
    log = _seed_log()
    contract = {**log.row("contract", "100050-1"), "employee_id": UNKNOWN_EMPLOYEE}
    log.write("contract", contract, op="u", ts_ms=SNAPSHOT_TS_MS + 1000)
    log.write("contract", {**contract, "fte": None}, op="u", ts_ms=SNAPSHOT_TS_MS + 2000)
    split = _link(log)
    unlinked = split.rejected.filter(pl.col("contract_id") == "100050-1")
    assert unlinked.select("rejection_rule", "superseded").rows() == [("person_unknown", True)]
    rejected = cdc_employments(log.bronze("contract")).rejected
    quarantined = quarantine_rows(pl.concat([rejected, split.rejected]), "run-1")
    assert quarantined.select("contract_id", "rejection_rule").rows() == [("100050-1", "fte_missing")]


def test_unlinked_then_deleted_is_superseded():
    """An unlinked version whose contract is deleted afterwards is superseded."""
    log = _seed_log()
    log.delete("employee", "100050", SNAPSHOT_TS_MS + 1000)
    log.delete("contract", "100050-1", SNAPSHOT_TS_MS + 2000)
    split = _link(log)
    assert _unlinked(split) == []
    assert split.rejected.select("contract_id", "rejection_rule").rows() == [("100050-1", "person_deleted")]


def test_deleted_parent_keeps_child_unit():
    """Deleting a parent unit keeps its child unit valid in Silver."""
    log = _seed_log()
    log.delete("organisation_unit", _faculty_of_unit(), SNAPSHOT_TS_MS + 1000)
    persons = cdc_persons(log.bronze("employee")).valid
    valid = cdc_organisations(log.bronze("organisation_unit"), persons).valid
    child = valid.filter(pl.col("primaryCode").struct.field("code") == UNIT)
    assert child.height == 1
    assert child["deleted_at"].is_null().all()


def test_link_reads_ducklake_time_zone():
    """Silver frames in the session time zone give the same links as in UTC."""
    log = _seed_log()
    log.delete("employee", "100050", SNAPSHOT_TS_MS + 1000)
    changes = log.bronze("contract")
    persons = cdc_persons(log.bronze("employee")).valid
    organisations = cdc_organisations(log.bronze("organisation_unit"), persons).valid
    frames = [cdc_employments(changes).valid, persons, organisations]
    local = [
        frame.with_columns(cs.datetime(time_zone="*").dt.convert_time_zone("Europe/Amsterdam")) for frame in frames
    ]
    assert link_employments(changes, *local).valid.equals(link_employments(changes, *frames).valid)
