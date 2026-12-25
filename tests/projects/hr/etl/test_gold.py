# SPDX-License-Identifier: MPL-2.0
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import dagster as dg
import polars as pl
from polars.testing import assert_frame_equal
from tests.projects.hr.etl.conftest import tied_version, with_unit_value, with_version

from etl.gold import (
    CONTRACT_COLUMNS,
    EMPLOYEE_COLUMNS,
    ORGANISATION_COLUMNS,
    build_contracts,
    build_employees,
    build_organisations,
    status_check,
    tree_check,
)
from etl.silver import add_validity, clean_employments, clean_organisations, clean_persons
from seed.bad_rows import BAD_CONTRACTS
from seed.generate import REFERENCE_DATE
from srdp.layers import DELETED_AT_COLUMN

T1 = datetime(2026, 1, 1, tzinfo=UTC)
T2 = datetime(2026, 2, 1, tzinfo=UTC)
T3 = datetime(2026, 3, 1, tzinfo=UTC)
AFTER_SEED = datetime(2026, 12, 15, tzinfo=UTC)


def _versions(stamps: list[datetime]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "id": ["k"] * len(stamps),
            "modified_at": stamps,
            "_dlt_load_id": ["1"] * len(stamps),
            "_dlt_id": [f"id{i}" for i in range(len(stamps))],
        }
    )


def test_validity_links_versions():
    """Each version ends where the next starts; the last stays open."""
    result = add_validity(_versions([T3, T1, T2]), "id")
    assert result["valid_from"].to_list() == [T1, T2, T3]
    assert result["valid_to"].to_list() == [T2, T3, None]
    assert result["is_current"].to_list() == [False, False, True]


def test_validity_drops_duplicate_versions():
    """Two versions with the same key and modified_at become one row."""
    result = add_validity(_versions([T1, T1]), "id")
    assert result.height == 1
    assert result["is_current"].to_list() == [True]


def test_validity_tie_uses_latest_load():
    """Two versions with equal modified_at keep the highest load id, in any row order."""
    frame = pl.DataFrame(
        {
            "id": ["k", "k"],
            "modified_at": [T1, T1],
            "_dlt_load_id": ["1", "2"],
            "_dlt_id": ["a", "b"],
            "v": ["old", "new"],
        }
    )
    for candidate in (frame, frame.reverse()):
        assert add_validity(candidate, "id")["v"].to_list() == ["new"]


def test_organisations_from_seed(silver_tables):
    """The seed gives 21 current rows with the gold columns."""
    result = build_organisations(silver_tables.organisations)
    assert result.height == 21
    assert result.columns == list(ORGANISATION_COLUMNS)
    assert result["is_current"].all()


def test_organisation_derivations(silver_tables):
    """Parent code, type, level, cost centre and path follow from the silver rows."""
    result = build_organisations(silver_tables.organisations)
    ict = result.filter(pl.col("org_unit_id") == "TEC-ICT").row(0, named=True)
    assert ict["parent_org_unit_id"] == "TEC"
    assert ict["org_unit_type"] == "department"
    assert ict["hierarchy_level"] == 2
    assert ict["cost_centre_code"] == "4110"
    assert ict["path"] == "DH/TEC/ICT"
    root = result.filter(pl.col("org_unit_id") == "DH").row(0, named=True)
    assert root["parent_org_unit_id"] is None
    assert root["hierarchy_level"] == 0
    assert root["path"] == "DH"


def test_organisation_keeps_history(bronze_tables, silver_tables):
    """A later version of a unit gives a second row and closes the first."""
    bronze = with_version(bronze_tables.organisation_units, "org_unit_id", "TEC-ICT", {"naam": "ICT"}, T3)
    valid = clean_organisations(bronze, silver_tables.persons).valid
    rows = build_organisations(valid).filter(pl.col("org_unit_id") == "TEC-ICT")
    assert rows.height == 2
    assert rows["is_current"].to_list() == [False, True]
    assert rows["name"].to_list()[1] == "ICT"
    assert rows["valid_to"][0] == rows["valid_from"][1]


def test_modified_at_is_utc(silver_tables):
    """The validity columns are UTC microsecond timestamps."""
    result = build_organisations(silver_tables.organisations)
    assert result.schema["valid_from"] == pl.Datetime("us", "UTC")


def _history_paths(bronze_tables, silver_tables, changes: dict[str, str | None]) -> list[str]:
    bronze = with_version(bronze_tables.organisation_units, "org_unit_id", "TEC-ICT", changes, T3)
    valid = clean_organisations(bronze, silver_tables.persons).valid
    rows = build_organisations(valid).filter(pl.col("org_unit_id") == "TEC-ICT")
    return rows["path"].to_list()


def test_path_follows_current_version(bronze_tables, silver_tables):
    """A renamed short name changes the path on the old version too."""
    paths = _history_paths(bronze_tables, silver_tables, {"afkorting": "IT"})
    assert paths == ["DH/TEC/IT", "DH/TEC/IT"]


def test_path_falls_back_to_org_unit_id(bronze_tables, silver_tables):
    """A unit without short name shows its org_unit_id in the path."""
    paths = _history_paths(bronze_tables, silver_tables, {"afkorting": None})
    assert paths == ["DH/TEC/TEC-ICT", "DH/TEC/TEC-ICT"]


def _contracts_with_version(bronze_tables, silver_tables, changes: dict[str, str | Decimal | None]) -> pl.DataFrame:
    bronze = with_version(bronze_tables.contracts, "contract_id", "100042-1", changes, AFTER_SEED)
    valid = clean_employments(bronze, silver_tables.persons, silver_tables.organisations).valid
    return build_contracts(valid, silver_tables.persons, silver_tables.organisations)


def test_contracts_from_seed(silver_tables):
    """The seed gives 212 current rows with the gold columns and the employer."""
    result = build_contracts(silver_tables.employments, silver_tables.persons, silver_tables.organisations)
    assert result.height == 212
    assert result.columns == list(CONTRACT_COLUMNS)
    assert (result["employer_id"] == "DH").all()
    assert (result["employer_name"] == "Demo Hogeschool").all()
    assert (result["fte_total"] == result["fte"]).all()


def test_contract_codes_replace_uuids(silver_tables):
    """Employee and unit are the source codes, not the silver uuids."""
    result = build_contracts(silver_tables.employments, silver_tables.persons, silver_tables.organisations)
    row = result.filter(pl.col("contract_id") == "100042-1").row(0, named=True)
    assert row["employee_id"] == "100042"
    assert row["org_unit_id"] == "TEC-ICT"


def test_empty_cost_centre_falls_back(bronze_tables, silver_tables):
    """A version without cost centre takes the cost centre of the unit."""
    result = _contracts_with_version(bronze_tables, silver_tables, {"kostenplaats": None})
    current = result.filter((pl.col("contract_id") == "100042-1") & pl.col("is_current")).row(0, named=True)
    assert current["cost_centre_code"] == "4110"


def test_gold_tie_uses_latest_load(bronze_tables, silver_tables):
    """Current unit row and cost centre fallback follow the highest load id, in any row order."""
    units = tied_version(bronze_tables.organisation_units, "org_unit_id", "TEC-ICT", {"kostenplaats": "4999"})
    employments = silver_tables.employments.with_columns(
        pl.when(pl.col("employment_id") == "100042-1")
        .then(None)
        .otherwise("cost_centre_code")
        .alias("cost_centre_code")
    )
    for candidate in (units, units.reverse()):
        organisations = clean_organisations(candidate, silver_tables.persons).valid
        unit = build_organisations(organisations).filter((pl.col("org_unit_id") == "TEC-ICT") & pl.col("is_current"))
        assert unit["cost_centre_code"].to_list() == ["4999"]
        contracts = build_contracts(employments, silver_tables.persons, organisations)
        contract = contracts.filter(pl.col("contract_id") == "100042-1")
        assert contract["cost_centre_code"].to_list() == ["4999"]


def test_history_survives_unit_change(bronze_tables, silver_tables):
    """A unit cost centre change followed by the contract gives two linked gold rows."""
    units = with_version(
        bronze_tables.organisation_units, "org_unit_id", "TEC-ICT", {"kostenplaats": "4999"}, AFTER_SEED
    )
    contracts = with_version(
        bronze_tables.contracts, "contract_id", "100042-1", {"kostenplaats": "4999"}, AFTER_SEED + timedelta(days=1)
    )
    organisations = clean_organisations(units, silver_tables.persons).valid
    valid = clean_employments(contracts, silver_tables.persons, organisations).valid
    result = build_contracts(valid, silver_tables.persons, organisations)
    rows = result.filter(pl.col("contract_id") == "100042-1")
    assert rows["cost_centre_code"].to_list() == ["4110", "4999"]
    assert rows["is_current"].to_list() == [False, True]
    assert rows["valid_to"][0] == rows["valid_from"][1]


def test_fte_mutation_adds_version(bronze_tables, silver_tables):
    """A changed fte gives a second row that closes the first."""
    result = _contracts_with_version(bronze_tables, silver_tables, {"fte": Decimal("1.0")})
    rows = result.filter(pl.col("contract_id") == "100042-1")
    assert rows["fte"].cast(pl.Float64).to_list() == [0.6, 1.0]
    assert rows["is_current"].to_list() == [False, True]
    assert rows["valid_to"][0] == rows["valid_from"][1]


def test_rejected_latest_keeps_valid_version(bronze_tables, silver_tables):
    """A rejected latest version leaves the last valid version current."""
    result = _contracts_with_version(bronze_tables, silver_tables, {"fte": None})
    rows = result.filter(pl.col("contract_id") == "100042-1")
    assert rows.height == 1
    assert float(rows["fte"][0]) == 0.6
    assert rows["is_current"].to_list() == [True]


def test_bad_contracts_stay_out(bronze_tables, silver_tables):
    """Contracts that fail a silver rule do not reach gold."""
    contracts = bronze_tables.contracts
    extra = pl.DataFrame(
        {
            **{name: [bad.injected.model_dump()[name] for bad in BAD_CONTRACTS] for name in contracts.columns[:8]},
            "mutatiedatum": [AFTER_SEED] * len(BAD_CONTRACTS),
            "_dlt_load_id": ["2000.1"] * len(BAD_CONTRACTS),
            "_dlt_id": [f"bad-{i}" for i in range(len(BAD_CONTRACTS))],
        },
        schema=contracts.schema,
    )
    valid = clean_employments(pl.concat([contracts, extra]), silver_tables.persons, silver_tables.organisations).valid
    result = build_contracts(valid, silver_tables.persons, silver_tables.organisations)
    assert result.height == 212
    assert result["contract_id"].is_in([bad.injected.contract_id for bad in BAD_CONTRACTS]).not_().all()


def _employees(persons: pl.DataFrame, employments: pl.DataFrame, organisations: pl.DataFrame) -> pl.DataFrame:
    contracts = build_contracts(employments, persons, organisations)
    return build_employees(persons, contracts, build_organisations(organisations), REFERENCE_DATE)


def _employee(employees: pl.DataFrame, employee_id: str) -> dict[str, object]:
    return employees.filter((pl.col("employee_id") == employee_id) & pl.col("is_current")).row(0, named=True)


def test_employees_from_seed(gold_tables):
    """The seed gives 200 current rows with the gold columns."""
    employees = gold_tables.employees
    assert employees.height == 200
    assert employees.columns == list(EMPLOYEE_COLUMNS)
    assert employees["is_current"].all()


def test_status_matches_seed_on_reference(gold_tables):
    """On the reference date the derived status equals the source status."""
    employees = gold_tables.employees
    assert (employees["employment_status"] == employees["employment_status_source"]).all()
    assert employees["employment_status"].value_counts(sort=True).rows() == [("A", 186), ("U", 9), ("T", 5)]
    result = status_check(employees)
    assert result.passed is True
    assert result.metadata["mismatched"].value == 0


def test_status_check_warns_on_mismatch(silver_tables, gold_tables):
    """After the future start the five T employees are A, three ended ones are U, and the check warns."""
    employees = build_employees(
        silver_tables.persons, gold_tables.contracts, gold_tables.organisations, date(2027, 2, 2)
    )
    future = employees.filter(pl.col("employment_status_source") == "T")
    assert future["employment_status"].to_list() == ["A"] * 5
    ended = employees.filter(pl.col("employee_id").is_in(["100101", "100102", "100126"]))
    assert ended["employment_status"].to_list() == ["U"] * 3
    result = status_check(employees)
    assert result.passed is False
    assert result.severity == dg.AssetCheckSeverity.WARN
    assert result.metadata["mismatched"].value == 8


def _tree_result(silver_tables, units: pl.DataFrame) -> dg.AssetCheckResult:
    """Run silver and gold on the given bronze units and check the tree."""
    valid = clean_organisations(units, silver_tables.persons).valid
    return tree_check(build_organisations(valid))


def test_tree_check_passes_on_seed(gold_tables):
    """The seed tree has one top unit and no cycle."""
    result = tree_check(gold_tables.organisations)
    assert result.passed is True
    assert result.severity == dg.AssetCheckSeverity.ERROR
    assert result.metadata["root_count"].value == 1
    assert result.metadata["cycle_units"].value == ""


def test_tree_check_fails_on_empty(gold_tables):
    """An empty organisation table has no top unit, so the check fails."""
    result = tree_check(gold_tables.organisations.clear())
    assert result.metadata["root_count"].value == 0
    assert result.passed is False


def test_tree_check_finds_cycle(bronze_tables, silver_tables):
    """A top unit under its own grandchild gives zero tops and a cycle of three units."""
    units = with_unit_value(bronze_tables.organisation_units, "DH", "parent_id", "TEC-ICT")
    result = _tree_result(silver_tables, units)
    assert result.passed is False
    assert result.metadata["root_count"].value == 0
    assert result.metadata["cycle_units"].value == "DH, TEC, TEC-ICT"


def test_tree_check_finds_self_loop(bronze_tables, silver_tables):
    """A unit that is its own parent is a cycle of one."""
    units = with_unit_value(bronze_tables.organisation_units, "TEC-ICT", "parent_id", "TEC-ICT")
    result = _tree_result(silver_tables, units)
    assert result.metadata["cycle_units"].value == "TEC-ICT"
    assert result.passed is False


def test_tree_check_counts_two_tops(bronze_tables, silver_tables):
    """A second unit without parent fails the check without a cycle."""
    units = with_unit_value(bronze_tables.organisation_units, "TEC", "parent_id", None)
    result = _tree_result(silver_tables, units)
    assert result.metadata["root_count"].value == 2
    assert result.metadata["cycle_units"].value == ""
    assert result.passed is False


def test_tree_check_counts_orphans(bronze_tables, silver_tables):
    """Grandchildren of a top that was never valid count as extra tops in gold."""
    units = with_unit_value(bronze_tables.organisation_units, "DH", "kostenplaats", " ")
    result = _tree_result(silver_tables, units)
    assert result.metadata["root_count"].value == 15
    assert result.metadata["cycle_units"].value == ""
    assert result.passed is False


def test_active_wins_over_future(bronze_tables, silver_tables):
    """An active contract next to a future one gives status A."""
    contracts = bronze_tables.contracts
    future = contracts.filter(pl.col("contract_id") == "100042-1").with_columns(
        pl.lit("100042-2").alias("contract_id"),
        pl.lit(date(2027, 3, 1)).alias("startdatum"),
        pl.lit("future-contract").alias("_dlt_id"),
    )
    employments = clean_employments(
        pl.concat([contracts, future]), silver_tables.persons, silver_tables.organisations
    ).valid
    employees = _employees(silver_tables.persons, employments, silver_tables.organisations)
    assert _employee(employees, "100042")["employment_status"] == "A"


def test_primary_unit_has_highest_fte(bronze_tables, silver_tables):
    """The active contract with the highest fte gives the primary unit."""
    seed = _employees(silver_tables.persons, silver_tables.employments, silver_tables.organisations)
    assert _employee(seed, "100171")["primary_org_unit_id"] == "ZOR-VED"
    bronze = with_version(bronze_tables.contracts, "contract_id", "100171-1", {"fte": Decimal("0.3")}, AFTER_SEED)
    employments = clean_employments(bronze, silver_tables.persons, silver_tables.organisations).valid
    lowered = _employees(silver_tables.persons, employments, silver_tables.organisations)
    assert _employee(lowered, "100171")["primary_org_unit_id"] == "ZOR-VPK"


def test_own_manager_climbs_to_parent(bronze_tables, silver_tables):
    """A manager of the own primary unit gets the manager of the parent unit."""
    bronze = with_version(
        bronze_tables.organisation_units, "org_unit_id", "TEC-ICT", {"leidinggevende_id": "100042"}, AFTER_SEED
    )
    organisations = clean_organisations(bronze, silver_tables.persons).valid
    employees = _employees(silver_tables.persons, silver_tables.employments, organisations)
    assert _employee(employees, "100042")["manager_employee_id"] == "100002"


def test_employee_without_contracts_is_left(silver_tables):
    """An employee without active contracts is U and has no unit or manager."""
    persons = silver_tables.persons
    employments = silver_tables.employments.join(
        persons.select("personId", pl.col("primaryCode").struct.field("code").alias("code")),
        left_on="person_id",
        right_on="personId",
    )
    employments = employments.filter(pl.col("code") != "100042").drop("code")
    row = _employee(_employees(persons, employments, silver_tables.organisations), "100042")
    assert row["employment_status"] == "U"
    assert row["primary_org_unit_id"] is None
    assert row["manager_employee_id"] is None
    assert row["first_start_date"] is None
    assert row["last_end_date"] is None
    ended = _employee(_employees(persons, employments, silver_tables.organisations), "100187")
    assert ended["employment_status"] == "U"
    assert ended["primary_org_unit_id"] is None
    assert ended["manager_employee_id"] is None


def test_open_contract_gives_no_last_end(gold_tables):
    """An open current contract leaves last_end_date empty; otherwise it is the latest end."""
    row = _employee(gold_tables.employees, "100042")
    assert row["last_end_date"] is None
    assert row["first_start_date"] == date(2019, 9, 1)
    consecutive = _employee(gold_tables.employees, "100177")
    assert consecutive["first_start_date"] == date(2024, 3, 9)
    assert consecutive["last_end_date"] is None
    assert _employee(gold_tables.employees, "100187")["last_end_date"] == date(2026, 7, 9)


def test_modified_at_takes_contract_versions(bronze_tables, silver_tables):
    """A later contract version raises modified_at of the employee without a new row."""
    bronze = with_version(bronze_tables.contracts, "contract_id", "100042-1", {"fte": Decimal("1.0")}, AFTER_SEED)
    employments = clean_employments(bronze, silver_tables.persons, silver_tables.organisations).valid
    employees = _employees(silver_tables.persons, employments, silver_tables.organisations)
    rows = employees.filter(pl.col("employee_id") == "100042")
    assert rows.height == 1
    assert rows["modified_at"].to_list() == [AFTER_SEED]


def test_history_rows_carry_no_derivations(bronze_tables, silver_tables):
    """An old person version has no derivations and the modified_at of the person."""
    bronze = with_version(bronze_tables.employees, "employee_id", "100042", {"achternaam": "Jansen"}, AFTER_SEED)
    persons = clean_persons(bronze).valid
    employees = _employees(persons, silver_tables.employments, silver_tables.organisations)
    rows = employees.filter(pl.col("employee_id") == "100042")
    assert rows["is_current"].to_list() == [False, True]
    assert rows["employment_status"].to_list() == [None, "A"]
    assert rows["primary_org_unit_id"].to_list() == [None, "TEC-ICT"]
    assert rows["modified_at"].to_list() == [AFTER_SEED, AFTER_SEED]
    assert rows["valid_to"][0] == AFTER_SEED
    assert rows["valid_from"][0] < AFTER_SEED
    assert status_check(employees).passed is True


def test_validity_closes_on_deleted_at(silver_tables):
    """A version with deleted_at ends there and is not current."""
    persons = silver_tables.persons.head(2).with_columns(
        pl.when(pl.int_range(pl.len()) == 0).then(pl.col("modified_at") + timedelta(days=1)).alias(DELETED_AT_COLUMN)
    )
    first = persons.row(0, named=True)
    result = add_validity(persons, "personId")
    closed = result.filter(pl.col("personId") == first["personId"]).row(0, named=True)
    assert closed["valid_to"] == first["modified_at"] + timedelta(days=1)
    assert closed["is_current"] is False


def test_validity_same_without_deletions(silver_tables):
    """An all-null deleted_at gives the result without the column."""
    plain = add_validity(silver_tables.employments, "employment_id")
    nulls = silver_tables.employments.with_columns(
        pl.lit(None, dtype=pl.Datetime("us", "UTC")).alias(DELETED_AT_COLUMN)
    )
    assert_frame_equal(add_validity(nulls, "employment_id").drop(DELETED_AT_COLUMN), plain)


def test_modified_at_counts_contract_end(silver_tables):
    """An employee's modified_at includes the valid_to of his contract versions."""
    closed_at = AFTER_SEED + timedelta(days=1)
    employments = silver_tables.employments.with_columns(
        pl.when(pl.col("employment_id") == "100042-1")
        .then(pl.lit(closed_at, dtype=pl.Datetime("us", "UTC")))
        .alias(DELETED_AT_COLUMN)
    )
    contracts = build_contracts(employments, silver_tables.persons, silver_tables.organisations)
    assert contracts.filter(pl.col("contract_id") == "100042-1")["valid_to"].to_list() == [closed_at]
    organisations = build_organisations(silver_tables.organisations)
    employees = build_employees(silver_tables.persons, contracts, organisations, REFERENCE_DATE)
    assert _employee(employees, "100042")["modified_at"] == closed_at


def test_pad_a_modified_at_with_versions(bronze_tables, silver_tables):
    """With three versions of one contract, valid_to adds nothing in pad A."""
    bronze = with_version(bronze_tables.contracts, "contract_id", "100042-1", {"fte": Decimal("1.0")}, AFTER_SEED)
    bronze = with_version(bronze, "contract_id", "100042-1", {"fte": Decimal("0.5")}, AFTER_SEED + timedelta(days=1))
    employments = clean_employments(bronze, silver_tables.persons, silver_tables.organisations).valid
    contracts = build_contracts(employments, silver_tables.persons, silver_tables.organisations)
    assert contracts.filter(pl.col("contract_id") == "100042-1").height == 3
    organisations = build_organisations(silver_tables.organisations)
    employees = build_employees(silver_tables.persons, contracts, organisations, REFERENCE_DATE)
    person_modified = silver_tables.persons.filter(pl.col("primaryCode").struct.field("code") == "100042")[
        "modified_at"
    ].max()
    contract_modified = contracts.filter(pl.col("employee_id") == "100042")["modified_at"].max()
    assert _employee(employees, "100042")["modified_at"] == max(person_modified, contract_modified)
