# SPDX-License-Identifier: MPL-2.0
import uuid

import polars as pl

from etl.silver import (
    ORGANISATION_ID_NAMESPACE,
    PERSON_ID_NAMESPACE,
    RULE_COLUMN,
    clean_organisations,
    clean_persons,
    first_failed_rule,
    split_latest,
)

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


def test_later_valid_version_clears_rejection():
    """A valid later version removes the earlier rejection."""
    split = split_latest(_versions([(T1, "100.1", "fte_missing"), (T2, "200.2", None)]), "id")
    assert split.rejected.height == 0
    assert split.valid["mutatiedatum"].to_list() == [T2]


def test_later_bad_version_keeps_valid_history():
    """A bad later version is rejected while the earlier valid one stays."""
    split = split_latest(_versions([(T1, "100.1", None), (T2, "200.2", "end_before_start")]), "id")
    assert split.valid["mutatiedatum"].to_list() == [T1]
    assert RULE_COLUMN not in split.valid.columns
    assert split.rejected["mutatiedatum"].to_list() == [T2]
    assert split.rejected[RULE_COLUMN].to_list() == ["end_before_start"]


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


def test_rejected_keeps_raw_bronze_row(bronze_tables):
    """A rejected person keeps the bronze columns and raw values."""
    employees = bronze_tables.employees.head(1).with_columns(
        pl.lit("  anna ").alias("voornaam"), pl.lit("Z").alias("status")
    )
    rejected = clean_persons(employees).rejected
    assert rejected.columns == [*employees.columns, RULE_COLUMN]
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
    split = _clean_organisations(bronze_tables, _organisations(bronze_tables, leidinggevende_id=["999999"]))
    assert split.rejected[RULE_COLUMN].to_list() == ["manager_unknown"]
    assert split.valid.height == 20


def test_missing_manager_is_rejected(bronze_tables):
    """A null manager id is rejected, because the manager must be a person."""
    split = _clean_organisations(bronze_tables, _organisations(bronze_tables, leidinggevende_id=[None]))
    assert split.rejected[RULE_COLUMN].to_list() == ["manager_unknown"]


def test_unknown_parent_is_rejected(bronze_tables):
    """A parent id without a unit is rejected as parent_unknown."""
    split = _clean_organisations(bronze_tables, _organisations(bronze_tables, parent_id=[None, "XXX"]))
    assert split.rejected[RULE_COLUMN].to_list() == ["parent_unknown"]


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
    split = _clean_organisations(bronze_tables, _organisations(bronze_tables, kostenplaats=[" "]))
    assert split.rejected[RULE_COLUMN].to_list() == ["cost_centre_missing"]


def test_empty_organisations_keep_columns(bronze_tables):
    """An empty bronze table gives empty frames with the columns."""
    split = _clean_organisations(bronze_tables, bronze_tables.organisation_units.clear())
    assert split.valid.columns == ORGANISATION_COLUMNS
    assert split.valid.height == 0
    assert split.rejected.columns == [*bronze_tables.organisation_units.columns, RULE_COLUMN]
