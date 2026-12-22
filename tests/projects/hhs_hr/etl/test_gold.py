# SPDX-License-Identifier: MPL-2.0
from datetime import UTC, datetime

import polars as pl
from tests.projects.hhs_hr.etl.conftest import with_version

from etl.gold import ORGANISATION_COLUMNS, add_validity, build_organisations
from etl.silver import clean_organisations

T1 = datetime(2026, 1, 1, tzinfo=UTC)
T2 = datetime(2026, 2, 1, tzinfo=UTC)
T3 = datetime(2026, 3, 1, tzinfo=UTC)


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
