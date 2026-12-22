from pathlib import Path

import polars as pl
import pytest
import yaml

from etl.gold import CONTRACT_COLUMNS, EMPLOYEE_COLUMNS, GOLD_SCHEMA, ORGANISATION_COLUMNS

CONTRACTS_DIR = Path(__file__).parents[4] / "projects" / "hhs-hr" / "contracts"
TABLES = [
    ("hr_employee", EMPLOYEE_COLUMNS),
    ("hr_contract", CONTRACT_COLUMNS),
    ("hr_organisation", ORGANISATION_COLUMNS),
]
FRAME_ATTRIBUTES = {"hr_employee": "employees", "hr_contract": "contracts", "hr_organisation": "organisations"}


def _load(table: str) -> dict:
    return yaml.safe_load((CONTRACTS_DIR / f"{table}.yaml").read_text())


def _expected_logical_type(dtype: pl.DataType) -> str:
    if dtype == pl.String:
        return "string"
    if dtype == pl.Date:
        return "date"
    if isinstance(dtype, pl.Datetime):
        return "timestamp"
    if dtype == pl.Decimal:
        return "number"
    if dtype.is_integer():
        return "integer"
    if dtype == pl.Boolean:
        return "boolean"
    message = f"unmapped dtype {dtype}"
    raise AssertionError(message)


@pytest.mark.parametrize(("table", "columns"), TABLES)
def test_contract_has_odcs_header(table, columns):
    """The file declares ODCS v3.0.2 with one schema item for the gold table."""
    contract = _load(table)
    assert contract["apiVersion"] == "v3.2.0"
    assert contract["kind"] == "DataContract"
    assert [(item["name"], item["physicalName"]) for item in contract["schema"]] == [(table, f"{GOLD_SCHEMA}.{table}")]


@pytest.mark.parametrize(("table", "columns"), TABLES)
def test_contract_lists_gold_columns(table, columns):
    """The property names equal the gold column tuple, in order."""
    properties = _load(table)["schema"][0]["properties"]
    assert tuple(prop["name"] for prop in properties) == columns


@pytest.mark.parametrize(("table", "columns"), TABLES)
def test_every_property_is_described(table, columns):
    """Every property has a business name and a description."""
    for prop in _load(table)["schema"][0]["properties"]:
        assert prop.get("businessName", "").strip(), prop["name"]
        assert prop.get("description", "").strip(), prop["name"]


@pytest.mark.parametrize(("table", "columns"), TABLES)
def test_logical_types_match_gold(table, columns, gold_tables):
    """Every logical type fits the dtype of the gold column."""
    frame = getattr(gold_tables, FRAME_ATTRIBUTES[table])
    for prop in _load(table)["schema"][0]["properties"]:
        assert prop["logicalType"] == _expected_logical_type(frame.schema[prop["name"]]), prop["name"]


def test_contract_type_has_labels():
    """The contract type property names both labels."""
    prop = next(p for p in _load("hr_contract")["schema"][0]["properties"] if p["name"] == "contract_type")
    assert "vast (onbepaalde tijd)" in prop["description"]
    assert "tijdelijk (bepaalde tijd)" in prop["description"]


BIV = {"hr_employee": "m·h·h", "hr_contract": "l·m·m", "hr_organisation": "l·m·l"}


@pytest.mark.parametrize(("table", "columns"), TABLES)
def test_classification_is_the_biv(table, columns):
    """The table carries the BIV of its HORA object."""
    assert _load(table)["schema"][0]["classification"] == BIV[table]


@pytest.mark.parametrize(("table", "columns"), TABLES)
def test_table_has_dutch_synonyms(table, columns):
    """The table lists at least one Dutch synonym."""
    synonyms = _load(table)["schema"][0]["synonyms"]
    assert synonyms
    assert all(item["locale"] == "nl" for item in synonyms)


def test_contract_type_enum_matches_gold(gold_tables):
    """The enum values of contract_type equal the values in gold."""
    prop = next(p for p in _load("hr_contract")["schema"][0]["properties"] if p["name"] == "contract_type")
    assert {item["value"] for item in prop["enum"]} == set(gold_tables.contracts["contract_type"])
    assert all(item["label"] for item in prop["enum"])


@pytest.mark.parametrize(("table", "columns"), TABLES)
def test_relationships_point_at_gold_columns(table, columns):
    """Every relationship target is an existing gold table and column."""
    targets = {name: cols for name, cols in TABLES}
    for prop in _load(table)["schema"][0]["properties"]:
        for relationship in prop.get("relationships", []):
            target_table, target_column = relationship["to"].split(".")
            assert target_column in targets[target_table], relationship["to"]


def test_contract_has_sql_quality_rules():
    """The hr_contract contract checks the end date and the fte range in SQL."""
    rules = [r for r in _load("hr_contract")["schema"][0]["quality"] if r["type"] == "sql"]
    queries = " ".join(r["query"] for r in rules)
    assert "end_date >= start_date" in queries
    assert "fte" in queries
    assert "1.2" in queries


@pytest.mark.parametrize(("table", "columns"), TABLES)
def test_every_property_has_lineage(table, columns):
    """Every property names its source objects and its derivation."""
    for prop in _load(table)["schema"][0]["properties"]:
        assert prop.get("transformSourceObjects"), prop["name"]
        assert prop.get("transformLogic", "").strip(), prop["name"]
