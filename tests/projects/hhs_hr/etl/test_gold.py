# SPDX-License-Identifier: MPL-2.0
from datetime import UTC, datetime
from decimal import Decimal

import polars as pl
from tests.projects.hhs_hr.etl.conftest import with_version

from etl.gold import CONTRACT_COLUMNS, ORGANISATION_COLUMNS, add_validity, build_contracts, build_organisations
from etl.silver import clean_employments, clean_organisations
from seed.bad_rows import BAD_CONTRACTS

T1 = datetime(2026, 1, 1, tzinfo=UTC)
T2 = datetime(2026, 2, 1, tzinfo=UTC)
T3 = datetime(2026, 3, 1, tzinfo=UTC)
AFTER_SEED = datetime(2026, 12, 15, tzinfo=UTC)


def _versions(stamps: list[datetime]) -> pl.DataFrame:
    return pl.DataFrame({"id": ["k"] * len(stamps), "modified_at": stamps})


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
