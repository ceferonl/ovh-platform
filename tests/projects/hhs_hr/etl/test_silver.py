# SPDX-License-Identifier: MPL-2.0
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import polars as pl
from tests.projects.hhs_hr.etl.conftest import tied_version, with_unit_value, with_version

from etl.rules import ORGANISATION_ID_NAMESPACE, PERSON_ID_NAMESPACE
from etl.silver import (
    EMPLOYMENT_REFERENCE_RULES,
    EMPLOYMENT_ROW_RULES,
    EMPLOYMENT_RULE_ORDER,
    RULE_COLUMN,
    clean_employment_rows,
    clean_employments,
    clean_organisations,
    clean_persons,
    first_failed_rule,
    silver_hr_person,
    split_latest,
)
from seed.bad_rows import BAD_CONTRACTS, ContractRow

T1 = "2026-01-01"
T2 = "2026-02-01"


def _versions(rows: list[tuple[str, str, str | None]]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "id": ["k"] * len(rows),
            "mutatiedatum": [r[0] for r in rows],
            "_dlt_load_id": [r[1] for r in rows],
            "_dlt_id": [f"id{i}" for i in range(len(rows))],
            RULE_COLUMN: [r[2] for r in rows],
        },
        schema_overrides={RULE_COLUMN: pl.String},
    )


def test_first_failed_rule_takes_first_hit():
    """The first rule in mapping order wins; null counts as not violated."""
    frame = pl.DataFrame({"x": [2, 1, 0, None]})
    rules = {"a": pl.col("x") > 1, "b": pl.col("x") > 0}
    result = frame.select(first_failed_rule(rules).alias("r"))["r"].to_list()
    assert result == ["a", "b", None, None]


def test_later_valid_version_supersedes():
    """A valid later version marks the earlier rejection as superseded."""
    split = split_latest(_versions([(T1, "100.1", "fte_missing"), (T2, "200.2", None)]), "id")
    assert split.rejected["superseded"].to_list() == [True]
    assert split.valid["mutatiedatum"].to_list() == [T2]


def test_later_bad_version_keeps_valid_history():
    """A bad later version is rejected while the earlier valid one stays."""
    split = split_latest(_versions([(T1, "100.1", None), (T2, "200.2", "end_before_start")]), "id")
    assert split.valid["mutatiedatum"].to_list() == [T1]
    assert RULE_COLUMN not in split.valid.columns
    assert split.rejected["mutatiedatum"].to_list() == [T2]
    assert split.rejected[RULE_COLUMN].to_list() == ["end_before_start"]


def test_superseded_marks_replaced_rows():
    """A replaced bad version is superseded; bad rows without key are not."""
    bad = "fte_missing"
    frame = _versions([(T1, "100.1", bad), (T2, "200.2", None), (T1, "100.1", bad), (T2, "200.2", bad)])
    frame = frame.with_columns(pl.Series("id", ["k", "k", None, None]))
    rejected = split_latest(frame, "id").rejected.sort("_dlt_id")
    assert rejected["_dlt_id"].to_list() == ["id0", "id2", "id3"]
    assert rejected["superseded"].to_list() == [True, False, False]


def test_tie_on_mutatiedatum_uses_load_id():
    """Equal mutatiedatum falls back to _dlt_load_id, in any row order."""
    frame = _versions([(T1, "100.1", None), (T1, "200.2", "fte_missing")])
    for candidate in (frame, frame.reverse()):
        rejected = split_latest(candidate, "id").rejected
        assert rejected["_dlt_load_id"].to_list() == ["200.2"]


PERSON_COLUMNS = [
    "personId",
    "primaryCode",
    "givenName",
    "surnamePrefix",
    "surname",
    "displayName",
    "affiliations",
    "activeEnrolment",
    "employee_status_source",
    "modified_at",
    "_dlt_load_id",
    "_dlt_id",
]


def test_seed_persons_are_all_valid(bronze_tables):
    """Every seed employee passes the person rules."""
    split = clean_persons(bronze_tables.employees)
    assert split.valid.height == 200
    assert split.rejected.height == 0
    assert split.valid.columns == PERSON_COLUMNS


def test_dirty_names_are_cleaned(bronze_tables):
    """Padded given names are stripped and upper-case surnames are title-cased."""
    persons = clean_persons(bronze_tables.employees).valid
    dirty = persons.filter(pl.col("primaryCode").struct["code"].is_in([str(i) for i in range(100031, 100039)]))
    assert dirty.height == 8
    assert (dirty["givenName"] == dirty["givenName"].str.strip_chars()).all()
    assert not dirty["surname"].str.contains(r"^[^a-z]+$").any()


def test_only_upper_case_names_are_titled(bronze_tables):
    """Only all-caps names are title-cased; other spellings stay as delivered."""
    names = ["McDonald", "Jansen-de Vries", "'t Hart", "GERVAIS", "O'NEILL", "JANSEN-DE VRIES", "anna", " GERVAIS "]
    expected = ["McDonald", "Jansen-de Vries", "'t Hart", "Gervais", "O'Neill", "Jansen-De Vries", "anna", "Gervais"]
    employees = bronze_tables.employees.head(len(names)).with_columns(
        pl.Series("voornaam", names), pl.Series("achternaam", names)
    )
    valid = clean_persons(employees).valid
    assert valid["givenName"].to_list() == expected
    assert valid["surname"].to_list() == expected


def test_person_id_is_stable_uuid(bronze_tables):
    """The personId derives from the employee id, also on a second call."""
    expected = str(uuid.uuid5(PERSON_ID_NAMESPACE, "100001"))
    for _ in range(2):
        persons = clean_persons(bronze_tables.employees).valid
        row = persons.filter(pl.col("primaryCode").struct["code"] == "100001")
        assert row["personId"].to_list() == [expected]
        assert row["primaryCode"].to_list() == [{"codeType": "identifier", "code": "100001"}]
        assert row["affiliations"].to_list() == [["employee"]]
        assert row["activeEnrolment"].to_list() == [False]


def test_blank_surname_is_rejected(bronze_tables):
    """A surname of only spaces is rejected as surname_missing."""
    employees = bronze_tables.employees.head(1).with_columns(pl.lit("  ").alias("achternaam"))
    split = clean_persons(employees)
    assert split.valid.height == 0
    assert split.rejected[RULE_COLUMN].to_list() == ["surname_missing"]


def test_missing_id_and_bad_status_are_rejected(bronze_tables):
    """A null employee id and an unknown status give their own rules."""
    employees = bronze_tables.employees.head(2).with_columns(
        pl.Series("employee_id", [None, "X1"], dtype=pl.String),
        pl.Series("status", ["A", "Z"], dtype=pl.String),
    )
    rules = clean_persons(employees).rejected.sort("_dlt_id")[RULE_COLUMN].to_list()
    assert rules == ["employee_id_missing", "status_unknown"]


def test_empty_bronze_keeps_columns(bronze_tables):
    """An empty bronze table gives empty valid and rejected frames with the columns."""
    split = clean_persons(bronze_tables.employees.clear())
    assert split.valid.columns == PERSON_COLUMNS
    assert split.valid.height == 0
    assert split.rejected.height == 0
    assert RULE_COLUMN in split.rejected.columns


def test_bronze_dtypes_split_latest(bronze_tables):
    """Real bronze dtypes (UTC datetime, string load id) order the versions."""
    first = bronze_tables.employees.head(1)
    newer = first.with_columns(
        pl.col("mutatiedatum") + pl.duration(days=1),
        pl.lit("2000.1").alias("_dlt_load_id"),
    ).with_columns(pl.lit(" ").alias("achternaam"))
    split = clean_persons(pl.concat([first, newer]))
    assert split.valid.height == 1
    assert split.rejected[RULE_COLUMN].to_list() == ["surname_missing"]


def test_metadata_counts_superseded_apart(bronze_tables):
    """The rejected output counts current and superseded rejections apart."""
    employees = bronze_tables.employees
    replaced = employees.head(1).with_columns(pl.lit(" ").alias("achternaam"))
    key = replaced["employee_id"].item()
    replaced = with_version(replaced, "employee_id", key, {"achternaam": "Jansen"}, LATER)
    bad = employees.slice(1, 1).with_columns(pl.lit("Z").alias("status"))
    _, rejected = silver_hr_person(bronze=pl.concat([replaced, bad]).lazy())
    assert rejected.metadata["rejected"].value == 1
    assert rejected.metadata["superseded"].value == 1


def test_rejected_keeps_raw_bronze_row(bronze_tables):
    """A rejected person keeps the bronze columns and raw values."""
    employees = bronze_tables.employees.head(1).with_columns(
        pl.lit("  anna ").alias("voornaam"), pl.lit("Z").alias("status")
    )
    rejected = clean_persons(employees).rejected
    assert rejected.columns == [*employees.columns, RULE_COLUMN, "superseded"]
    assert rejected["voornaam"].to_list() == ["  anna "]


def test_null_and_blank_status_are_rejected(bronze_tables):
    """A null or blank status is status_unknown."""
    employees = bronze_tables.employees.head(2).with_columns(
        pl.Series("status", [None, "  "], dtype=pl.String),
    )
    rejected = clean_persons(employees).rejected
    assert rejected[RULE_COLUMN].to_list() == ["status_unknown"] * 2


def test_padded_id_is_same_key(bronze_tables):
    """A padded and an unpadded id are one key, so the newer bad version wins."""
    first = bronze_tables.employees.head(1)
    newer = first.with_columns(
        pl.lit(" 100001 ").alias("employee_id"),
        pl.col("mutatiedatum") + pl.duration(days=1),
        pl.lit("Z").alias("status"),
    )
    split = clean_persons(pl.concat([first.with_columns(pl.lit("100001").alias("employee_id")), newer]))
    assert split.rejected[RULE_COLUMN].to_list() == ["status_unknown"]
    assert split.rejected["employee_id"].to_list() == [" 100001 "]


def test_every_null_id_row_is_rejected(bronze_tables):
    """Rows without an employee id never supersede each other."""
    employees = bronze_tables.employees.head(2).with_columns(pl.lit(None, dtype=pl.String).alias("employee_id"))
    split = clean_persons(employees)
    assert split.rejected[RULE_COLUMN].to_list() == ["employee_id_missing"] * 2


ORGANISATION_COLUMNS = [
    "organisationId",
    "primaryCode",
    "name",
    "shortName",
    "parentId",
    "organisationType",
    "otherCodes",
    "ext",
    "modified_at",
    "_dlt_load_id",
    "_dlt_id",
]


def _organisations(bronze_tables, **changes: list[str | None]) -> pl.DataFrame:
    """Return the seed units with the given columns replaced from the first row on."""
    units = bronze_tables.organisation_units
    return units.with_columns(
        *(pl.Series(name, values + units[name].to_list()[len(values) :]) for name, values in changes.items())
    )


def _clean_organisations(bronze_tables, units: pl.DataFrame | None = None):
    persons = clean_persons(bronze_tables.employees).valid
    return clean_organisations(bronze_tables.organisation_units if units is None else units, persons)


def test_seed_organisations_are_all_valid(bronze_tables):
    """Every seed unit passes the organisation rules, with one top unit."""
    split = _clean_organisations(bronze_tables)
    assert split.valid.height == 21
    assert split.rejected.height == 0
    assert split.valid.columns == ORGANISATION_COLUMNS
    assert split.valid["parentId"].null_count() == 1
    row = split.valid.row(0, named=True)
    assert row["organisationId"] == str(uuid.uuid5(ORGANISATION_ID_NAMESPACE, "DH"))
    assert row["primaryCode"] == {"codeType": "organisation_id", "code": "DH"}


def test_cost_centre_is_in_other_codes(bronze_tables):
    """The cost centre is the only item of otherCodes."""
    split = _clean_organisations(bronze_tables)
    first = bronze_tables.organisation_units.row(0, named=True)
    row = split.valid.row(0, named=True)
    assert row["otherCodes"] == [{"codeType": "x-cost_centre", "code": first["kostenplaats"]}]
    assert row["ext"] == {"manager_person_id": first["leidinggevende_id"]}


def test_parent_id_is_uuid_of_parent_code(bronze_tables):
    """ParentId equals the organisationId of the parent unit."""
    valid = _clean_organisations(bronze_tables).valid
    child = valid.filter(pl.col("primaryCode").struct["code"] == "TEC-ICT")
    parent = valid.filter(pl.col("primaryCode").struct["code"] == "TEC")
    assert child["parentId"].to_list() == parent["organisationId"].to_list()


def test_unknown_manager_is_rejected(bronze_tables):
    """A manager id that is no valid person is rejected as manager_unknown."""
    split = _clean_organisations(
        bronze_tables, with_unit_value(bronze_tables.organisation_units, "TEC-ICT", "leidinggevende_id", "999999")
    )
    assert split.rejected[RULE_COLUMN].to_list() == ["manager_unknown"]
    assert split.valid.height == 20


def test_missing_manager_is_rejected(bronze_tables):
    """A null manager id is rejected, because the manager must be a person."""
    split = _clean_organisations(
        bronze_tables, with_unit_value(bronze_tables.organisation_units, "TEC-ICT", "leidinggevende_id", None)
    )
    assert split.rejected[RULE_COLUMN].to_list() == ["manager_unknown"]


def test_unknown_parent_is_rejected(bronze_tables):
    """A parent id without a unit is rejected as parent_unknown."""
    split = _clean_organisations(bronze_tables, _organisations(bronze_tables, parent_id=[None, "XXX"]))
    assert split.rejected[RULE_COLUMN].to_list() == ["parent_unknown"]


def test_invalid_parent_rejects_children(bronze_tables):
    """Children of a unit without a valid version are parent_unknown; grandchildren stay valid."""
    units = with_unit_value(bronze_tables.organisation_units, "DH", "kostenplaats", " ")
    split = _clean_organisations(bronze_tables, units)
    assert split.rejected[RULE_COLUMN].value_counts(sort=True).rows() == [
        ("parent_unknown", 5),
        ("cost_centre_missing", 1),
    ]
    assert split.valid.height == 15
    valid_ids = set(split.valid["organisationId"].to_list())
    assert not set(split.valid["parentId"].drop_nulls().to_list()) <= valid_ids


def test_bad_manager_rejects_children(bronze_tables):
    """A unit with an unknown manager has no valid version, so its children are parent_unknown."""
    units = with_unit_value(bronze_tables.organisation_units, "DH", "leidinggevende_id", "999999")
    split = _clean_organisations(bronze_tables, units)
    assert split.rejected[RULE_COLUMN].value_counts(sort=True).rows() == [
        ("parent_unknown", 5),
        ("manager_unknown", 1),
    ]
    assert split.valid.height == 15


def test_bad_parent_version_keeps_children(bronze_tables):
    """A later invalid version of a parent keeps its children valid."""
    units = with_version(bronze_tables.organisation_units, "org_unit_id", "TEC", {"kostenplaats": " "}, LATER)
    split = _clean_organisations(bronze_tables, units)
    assert split.rejected[RULE_COLUMN].to_list() == ["cost_centre_missing"]
    assert split.valid.height == 21


def test_unit_rules_apply_in_order(bronze_tables):
    """Missing id, name, type and cost centre give their own rules."""
    units = _organisations(
        bronze_tables,
        org_unit_id=[None, "A", "B", "C"],
        naam=["x", " ", "x", "x"],
        type=["root", "root", "campus", None],
        kostenplaats=["1", "1", "1", " "],
    ).head(4)
    split = _clean_organisations(bronze_tables, units)
    rules = split.rejected.sort("_dlt_id")[RULE_COLUMN].to_list()
    assert rules == ["org_unit_id_missing", "name_missing", "type_unknown", "type_unknown"]


def test_blank_cost_centre_is_rejected(bronze_tables):
    """A cost centre of only spaces is rejected as cost_centre_missing."""
    split = _clean_organisations(
        bronze_tables, with_unit_value(bronze_tables.organisation_units, "TEC-ICT", "kostenplaats", " ")
    )
    assert split.rejected[RULE_COLUMN].to_list() == ["cost_centre_missing"]


def test_empty_organisations_keep_columns(bronze_tables):
    """An empty bronze table gives empty frames with the columns."""
    split = _clean_organisations(bronze_tables, bronze_tables.organisation_units.clear())
    assert split.valid.columns == ORGANISATION_COLUMNS
    assert split.valid.height == 0
    assert split.rejected.columns == [*bronze_tables.organisation_units.columns, RULE_COLUMN, "superseded"]


EMPLOYMENT_COLUMNS = [
    "employment_id",
    "person_id",
    "organisation_id",
    "cost_centre_code",
    "employment_type",
    "fte",
    "fte_total",
    "employer_id",
    "start_date",
    "end_date",
    "modified_at",
    "_dlt_load_id",
    "_dlt_id",
]
LATER = datetime(2027, 1, 1, tzinfo=UTC)
LATEST = datetime(2027, 2, 1, tzinfo=UTC)


def _contract_rows(bronze_tables, rows: list[ContractRow], modified: datetime, load_id: str) -> pl.DataFrame:
    """Return the seed contracts plus the given rows as later bronze versions."""
    contracts = bronze_tables.contracts
    extra = pl.DataFrame(
        {
            **{name: [row.model_dump()[name] for row in rows] for name in ContractRow.model_fields},
            "mutatiedatum": [modified] * len(rows),
            "_dlt_load_id": [load_id] * len(rows),
            "_dlt_id": [f"{load_id}-{i}" for i in range(len(rows))],
        },
        schema=contracts.schema,
    )
    return pl.concat([contracts, extra])


def _contracts_with(bronze_tables, **changes: list) -> pl.DataFrame:
    """Return the seed contracts with the given columns replaced from the first row on."""
    contracts = bronze_tables.contracts
    return contracts.with_columns(
        *(
            pl.Series(name, values + contracts[name].to_list()[len(values) :], dtype=contracts.schema[name])
            for name, values in changes.items()
        )
    )


def _clean_employments(
    bronze_tables,
    contracts: pl.DataFrame | None = None,
    persons: pl.DataFrame | None = None,
    units: pl.DataFrame | None = None,
):
    all_persons = clean_persons(bronze_tables.employees).valid
    organisations = clean_organisations(bronze_tables.organisation_units if units is None else units, all_persons).valid
    return clean_employments(
        bronze_tables.contracts if contracts is None else contracts,
        all_persons if persons is None else persons,
        organisations,
    )


def test_seed_contracts_are_all_valid(bronze_tables):
    """Every seed contract passes, with the silver columns and ids."""
    split = _clean_employments(bronze_tables)
    assert split.valid.columns == EMPLOYMENT_COLUMNS
    assert split.valid.height == bronze_tables.contracts.height
    assert split.rejected.height == 0
    assert split.valid.schema["fte"] == pl.Decimal(5, 4)
    row = split.valid.row(0, named=True)
    source = bronze_tables.contracts.row(0, named=True)
    assert row["person_id"] == str(uuid.uuid5(PERSON_ID_NAMESPACE, source["employee_id"]))
    assert row["organisation_id"] == str(uuid.uuid5(ORGANISATION_ID_NAMESPACE, source["org_unit_id"]))
    assert row["employer_id"] == "DH"
    assert row["fte_total"] == row["fte"]


def test_injected_contracts_are_rejected(bronze_tables):
    """The three injected seed errors are rejected with their rules."""
    contracts = _contract_rows(bronze_tables, [bad.injected for bad in BAD_CONTRACTS], LATER, "2000.1")
    split = _clean_employments(bronze_tables, contracts)
    assert split.valid.height == 212
    assert dict(split.rejected.select("contract_id", RULE_COLUMN).iter_rows()) == {
        "100017-9": "fte_missing",
        "100063-9": "end_before_start",
        "100121-9": "cost_centre_unknown",
    }


def _fixed_contracts(bronze_tables) -> pl.DataFrame:
    """Return the seed contracts with the injected errors and their later fixed versions."""
    injected = _contract_rows(bronze_tables, [bad.injected for bad in BAD_CONTRACTS], LATER, "2000.1")
    fixed = [bad.fixed for bad in BAD_CONTRACTS]
    return pl.concat([injected, _contract_rows(bronze_tables, fixed, LATEST, "3000.1").tail(len(fixed))])


def test_fixed_contracts_replace_injected(bronze_tables):
    """A later fixed version marks each rejection as superseded."""
    split = _clean_employments(bronze_tables, _fixed_contracts(bronze_tables))
    assert split.rejected["superseded"].to_list() == [True] * 3
    assert split.valid.height == 215
    ids = [bad.fixed.contract_id for bad in BAD_CONTRACTS]
    rows = split.valid.filter(pl.col("employment_id").is_in(ids)).sort("employment_id")
    assert rows["employment_id"].to_list() == sorted(ids)
    assert rows["fte"].to_list() == [Decimal("0.4000"), Decimal("0.2000"), Decimal("0.2000")]


def test_every_version_has_one_output(bronze_tables):
    """Each bronze contract version lands in valid or rejected exactly once."""
    contracts = _fixed_contracts(bronze_tables)
    split = _clean_employments(bronze_tables, contracts)
    outputs = split.valid["_dlt_id"].to_list() + split.rejected["_dlt_id"].to_list()
    assert sorted(outputs) == sorted(contracts["_dlt_id"].to_list())


def test_fte_bounds(bronze_tables):
    """Fte 1.2 is valid, 0 and 1.2001 are out of range."""
    fte = [Decimal("1.2"), Decimal(0), Decimal("1.2001")]
    split = _clean_employments(bronze_tables, _contracts_with(bronze_tables, fte=fte))
    assert split.rejected[RULE_COLUMN].sort().to_list() == ["fte_out_of_range"] * 2
    assert Decimal("1.2000") in split.valid["fte"].to_list()


def test_fte_rounds_before_range_check(bronze_tables):
    """Fte 0.00004 rounds to 0 in silver, so it is out of range."""
    contracts = _contracts_with(bronze_tables, fte=[Decimal("0.00004")])
    split = _clean_employments(bronze_tables, contracts)
    assert split.rejected[RULE_COLUMN].to_list() == ["fte_out_of_range"]
    assert (split.valid["fte"] > 0).all()


def test_empty_cost_centre_is_valid(bronze_tables):
    """An empty cost centre is valid, with a null cost_centre_code."""
    split = _clean_employments(bronze_tables, _contracts_with(bronze_tables, kostenplaats=[""]))
    assert split.rejected.height == 0
    assert split.valid["cost_centre_code"].null_count() == 1


def test_contract_of_unknown_person(bronze_tables):
    """Contracts of a person that is not valid are person_unknown."""
    persons = clean_persons(bronze_tables.employees).valid
    persons = persons.filter(pl.col("primaryCode").struct["code"] != "100001")
    split = _clean_employments(bronze_tables, persons=persons)
    assert split.rejected.height >= 1
    assert set(split.rejected[RULE_COLUMN]) == {"person_unknown"}
    assert set(split.rejected["employee_id"]) == {"100001"}


def test_contract_types_are_mapped(bronze_tables):
    """The source contract types become permanent or temporary_fixed."""
    split = _clean_employments(bronze_tables)
    assert set(split.valid["employment_type"]) == {"permanent", "temporary_fixed"}


def test_contract_type_and_end_date_rules(bronze_tables):
    """A bad type, a fixed term without end date and a missing start date are rejected."""
    contracts = _contracts_with(
        bronze_tables,
        contracttype=["X", None, "tijdelijk", "T"],
        einddatum=[None, None, None, None],
        startdatum=[None, None, None, date(2026, 1, 1)],
    ).head(4)
    split = _clean_employments(bronze_tables, contracts)
    rules = split.rejected.sort("_dlt_id")[RULE_COLUMN].to_list()
    assert rules == ["contract_type_unknown", "contract_type_unknown", "start_date_missing", "end_date_missing"]


def test_missing_contract_id_is_rejected(bronze_tables):
    """A null or blank contract id is rejected as contract_id_missing."""
    contracts = _contracts_with(bronze_tables, contract_id=[None, "  "]).head(2)
    split = _clean_employments(bronze_tables, contracts)
    assert split.rejected[RULE_COLUMN].to_list() == ["contract_id_missing"] * 2


def test_unit_that_is_no_department(bronze_tables):
    """A contract at a faculty is organisation_not_department."""
    contracts = _contracts_with(bronze_tables, org_unit_id=["TEC"])
    split = _clean_employments(bronze_tables, contracts)
    assert split.rejected[RULE_COLUMN].to_list() == ["organisation_not_department"]


def test_rejected_contract_keeps_raw_values(bronze_tables):
    """A rejected contract keeps its padded id as delivered."""
    contracts = _contracts_with(bronze_tables, contract_id=[" 100001-1 "], fte=[Decimal(0)]).head(1)
    split = _clean_employments(bronze_tables, contracts)
    assert split.rejected["contract_id"].to_list() == [" 100001-1 "]
    assert split.rejected.columns == [*bronze_tables.contracts.columns, RULE_COLUMN, "superseded"]


def test_empty_contracts_keep_columns(bronze_tables):
    """An empty bronze table gives empty frames with the columns."""
    split = _clean_employments(bronze_tables, bronze_tables.contracts.clear())
    assert split.valid.columns == EMPLOYMENT_COLUMNS
    assert split.valid.height == 0
    assert split.valid.schema["fte"] == pl.Decimal(5, 4)
    assert split.rejected.columns == [*bronze_tables.contracts.columns, RULE_COLUMN, "superseded"]


UNIT_CHANGE = datetime(2026, 12, 15, tzinfo=UTC)
CONTRACT_CHANGE = datetime(2026, 12, 16, tzinfo=UTC)
UNIT = "TEC-ICT"
CONTRACT = "100042-1"


def _unit_version(bronze_tables, changes: dict[str, str | None], mutated_at: datetime) -> pl.DataFrame:
    """Return the seed units plus a version of the test unit with `changes`."""
    return with_version(bronze_tables.organisation_units, "org_unit_id", UNIT, changes, mutated_at)


def _contract_version(bronze_tables, changes: dict[str, str | Decimal | None], mutated_at: datetime) -> pl.DataFrame:
    """Return the seed contracts plus a version of the test contract with `changes`."""
    return with_version(bronze_tables.contracts, "contract_id", CONTRACT, changes, mutated_at)


def _all_unit_versions(bronze_tables, column: str, value: datetime | str) -> pl.DataFrame:
    """Return the seed units with `column` set to `value` on every version of the test unit."""
    units = bronze_tables.organisation_units
    replaced = pl.when(pl.col("org_unit_id") == UNIT).then(pl.lit(value)).otherwise(pl.col(column))
    return units.with_columns(replaced.cast(units.schema[column]).alias(column))


def test_contract_uses_unit_of_own_date(bronze_tables):
    """Each contract version is checked against the unit cost centre of its own date."""
    units = _unit_version(bronze_tables, {"kostenplaats": "4999"}, UNIT_CHANGE)
    contracts = _contract_version(bronze_tables, {"kostenplaats": "4999"}, CONTRACT_CHANGE)
    split = _clean_employments(bronze_tables, contracts, units=units)
    assert split.rejected.height == 0
    rows = split.valid.filter(pl.col("employment_id") == CONTRACT).sort("modified_at")
    assert rows["cost_centre_code"].to_list() == ["4110", "4999"]


def test_unchanged_contract_survives_unit(bronze_tables):
    """A later cost centre change of the unit keeps the older contracts valid."""
    units = _unit_version(bronze_tables, {"kostenplaats": "4999"}, UNIT_CHANGE)
    split = _clean_employments(bronze_tables, units=units)
    assert split.rejected.height == 0
    assert split.valid.height == 212


def test_first_unit_version_reaches_back(bronze_tables):
    """A unit whose versions are all newer than the contracts still covers them."""
    units = _all_unit_versions(bronze_tables, "mutatiedatum", datetime(2027, 6, 1, tzinfo=UTC))
    split = _clean_employments(bronze_tables, units=units)
    assert split.rejected.height == 0
    assert split.valid.height == 212


def test_unit_change_applies_from_its_date(bronze_tables):
    """A contract version at the exact date of a unit change uses the new unit version."""
    units = _unit_version(bronze_tables, {"type": "faculty"}, UNIT_CHANGE)
    contracts = _contract_version(bronze_tables, {"fte": Decimal("0.5")}, UNIT_CHANGE)
    split = _clean_employments(bronze_tables, contracts, units=units)
    assert split.rejected["contract_id"].to_list() == [CONTRACT]
    assert split.rejected[RULE_COLUMN].to_list() == ["organisation_not_department"]
    assert split.valid.height == 212


def test_unit_version_counts_on_its_date(bronze_tables):
    """A contract version at the exact date of a unit change may use the new cost centre."""
    units = _unit_version(bronze_tables, {"kostenplaats": "4999"}, UNIT_CHANGE)
    contracts = _contract_version(bronze_tables, {"kostenplaats": "4999"}, UNIT_CHANGE)
    split = _clean_employments(bronze_tables, contracts, units=units)
    assert split.rejected.height == 0
    assert split.valid.height == 213


def test_invalid_unit_version_keeps_reference(bronze_tables):
    """An invalid later unit version leaves the last valid version as reference."""
    units = _unit_version(bronze_tables, {"type": "campus"}, UNIT_CHANGE)
    contracts = _contract_version(bronze_tables, {"fte": Decimal("0.5")}, CONTRACT_CHANGE)
    split = _clean_employments(bronze_tables, contracts, units=units)
    assert split.rejected.height == 0
    assert split.valid.height == 213


def test_unit_without_valid_version_rejects(bronze_tables):
    """A unit without valid version rejects its contracts and its cost centre elsewhere."""
    units = _all_unit_versions(bronze_tables, "naam", " ")
    rejected = _clean_employments(bronze_tables, units=units).rejected
    at_unit = rejected.filter(pl.col("org_unit_id") == UNIT)
    elsewhere = rejected.filter(pl.col("org_unit_id") != UNIT)
    assert at_unit.height == bronze_tables.contracts.filter(pl.col("org_unit_id") == UNIT).height
    assert set(at_unit[RULE_COLUMN]) == {"organisation_not_department"}
    assert set(elsewhere[RULE_COLUMN]) == {"cost_centre_unknown"}
    assert set(elsewhere["kostenplaats"]) == {"4110"}


def test_unit_tie_uses_latest_load(bronze_tables):
    """A unit tie on mutatiedatum uses the latest load, in any row order."""
    units = tied_version(bronze_tables.organisation_units, "org_unit_id", UNIT, {"kostenplaats": "4999"})
    heights = set()
    for candidate in (units, units.reverse()):
        rejected = _clean_employments(bronze_tables, units=candidate).rejected
        rule = rejected.filter(pl.col("contract_id") == CONTRACT)[RULE_COLUMN].to_list()
        assert rule == ["cost_centre_unknown"]
        heights.add(rejected.height)
    assert len(heights) == 1


def test_employment_rule_order_is_fixed():
    """The pad A contract rules keep their order."""
    assert EMPLOYMENT_RULE_ORDER == (
        "contract_id_missing",
        "person_unknown",
        "organisation_not_department",
        "contract_type_unknown",
        "fte_missing",
        "fte_out_of_range",
        "start_date_missing",
        "end_before_start",
        "end_date_missing",
        "cost_centre_unknown",
    )
    assert set(EMPLOYMENT_RULE_ORDER) == set(EMPLOYMENT_ROW_RULES) | set(EMPLOYMENT_REFERENCE_RULES)
    assert not set(EMPLOYMENT_ROW_RULES) & set(EMPLOYMENT_REFERENCE_RULES)


def test_row_rules_skip_references(bronze_tables):
    """A contract of an unknown employee passes clean_employment_rows."""
    contracts = _contracts_with(bronze_tables, employee_id=["999999"])
    split = clean_employment_rows(contracts)
    assert split.rejected.is_empty()
    assert split.valid.height == contracts.height


def test_unknown_person_wins_over_empty_fte(bronze_tables):
    """An unknown employee with an empty fte gets person_unknown."""
    contracts = _contracts_with(bronze_tables, employee_id=["999999"], fte=[None])
    split = _clean_employments(bronze_tables, contracts)
    assert split.rejected[RULE_COLUMN].to_list() == ["person_unknown"]
