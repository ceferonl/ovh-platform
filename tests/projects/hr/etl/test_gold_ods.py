"""The gold_ods asset: the ODS tables, the check against Gold and a materialisation on a real Postgres."""

import importlib
import uuid
from typing import TYPE_CHECKING

import dagster as dg
import polars as pl
import psycopg2
import pytest
from pydantic import SecretStr

from etl.gold_ods import (
    ODS_ASSET_KEY,
    ODS_DROPPED_COLUMNS,
    ODS_TABLES,
    make_gold_ods_asset,
    ods_lineage_metadata,
)
from srdp.layers import GOLD_SCHEMA, current_rows
from srdp.lineage.openlineage_bridge import dataset_identity
from srdp.ods.assets import ODS_CHECK_NAME, ODS_IO_MANAGER_KEY, OdsIOManager, ods_check
from srdp.ods.tables import OdsSettings, read_table

if TYPE_CHECKING:
    from tests.conftest import Postgres

ENTITIES = ("organisation", "contract", "employee")


def _current(gold_tables) -> dict[str, pl.DataFrame]:
    frames = {
        "organisation": gold_tables.organisations,
        "contract": gold_tables.contracts,
        "employee": gold_tables.employees,
    }
    return {entity: current_rows(frame).select(ODS_TABLES[entity].columns) for entity, frame in frames.items()}


def _gold(gold_tables) -> dict[str, pl.DataFrame]:
    return {
        "organisation": gold_tables.organisations,
        "contract": gold_tables.contracts,
        "employee": gold_tables.employees,
    }


def test_ods_check_passes_when_equal(gold_tables) -> None:
    """With the current Gold rows as ODS the check passes."""
    result = ods_check(_gold(gold_tables), _current(gold_tables), ODS_TABLES)

    assert result.passed
    assert result.check_name == ODS_CHECK_NAME
    assert result.metadata["mismatched"].value == ""


def test_ods_check_fails_on_missing_row(gold_tables) -> None:
    """One employee less in the ODS makes the check fail and names the table."""
    ods = _current(gold_tables)
    gold_count = ods["employee"].height
    ods["employee"] = ods["employee"].slice(1)

    result = ods_check(_gold(gold_tables), ods, ODS_TABLES)

    assert not result.passed
    assert result.severity == dg.AssetCheckSeverity.ERROR
    assert result.metadata["mismatched"].value == "employee"
    assert result.metadata["employee_gold_rows"].value == gold_count
    assert result.metadata["employee_ods_rows"].value == gold_count - 1


def test_ods_check_fails_on_changed_value(gold_tables) -> None:
    """Same row count but one changed name makes the check fail."""
    ods = _current(gold_tables)
    ods["organisation"] = ods["organisation"].with_columns(
        pl.when(pl.int_range(pl.len()) == 0).then(pl.lit("Changed")).otherwise(pl.col("name")).alias("name")
    )

    result = ods_check(_gold(gold_tables), ods, ODS_TABLES)

    assert not result.passed
    assert result.metadata["mismatched"].value == "organisation"
    assert result.metadata["organisation_gold_rows"].value == result.metadata["organisation_ods_rows"].value


def test_ods_tables_drop_validity_columns() -> None:
    """No ODS table has valid_from, valid_to or is_current, and each keeps modified_at."""
    assert set(ODS_TABLES) == set(ENTITIES)
    for table in ODS_TABLES.values():
        assert not set(ODS_DROPPED_COLUMNS) & set(table.columns)
        assert "modified_at" in table.columns


def _stub(name: str, frame: pl.DataFrame) -> dg.AssetsDefinition:
    @dg.asset(key=[GOLD_SCHEMA, f"hr_{name}"])
    def stub() -> pl.LazyFrame:
        return frame.lazy()

    return stub


@pytest.fixture
def ods_settings(postgres: "Postgres") -> OdsSettings:
    """Settings of a new empty ODS database on the test Postgres."""
    database = f"ods_{uuid.uuid4().hex[:8]}"
    postgres.createdb(database)
    return OdsSettings(host="127.0.0.1", port=postgres.port, db=database, user="postgres", password=SecretStr("pw"))


def test_gold_ods_projects_and_checks(ods_settings: OdsSettings, gold_tables) -> None:
    """Materialising gold_ods fills the ods database and the check is green."""
    gold = _gold(gold_tables)
    result = dg.materialize(
        [*(_stub(e, gold[e]) for e in ENTITIES), make_gold_ods_asset(ods_settings)],
        resources={"io_manager": dg.InMemoryIOManager(), ODS_IO_MANAGER_KEY: OdsIOManager()},
        raise_on_error=True,
    )

    evaluations = result.get_asset_check_evaluations()
    assert [(e.check_name, e.passed) for e in evaluations if e.asset_key == dg.AssetKey("gold_ods")] == [
        (ODS_CHECK_NAME, True)
    ]
    expected = _current(gold_tables)
    ods_events = [e for e in result.get_asset_materialization_events() if e.asset_key == dg.AssetKey("gold_ods")]
    assert len(ods_events) == 1
    metadata = ods_events[0].materialization.metadata
    assert {entity: metadata[f"{entity}_rows"].value for entity in ENTITIES} == {
        entity: expected[entity].height for entity in ENTITIES
    }
    conn = psycopg2.connect(
        host=ods_settings.host,
        port=ods_settings.port,
        dbname=ods_settings.db,
        user=ods_settings.user,
        password=ods_settings.password.get_secret_value(),
    )
    try:
        with conn.cursor() as cur:
            for entity in ENTITIES:
                cur.execute(f"SELECT count(*) FROM {ODS_TABLES[entity].name}")
                assert cur.fetchone()[0] == expected[entity].height > 0
    finally:
        conn.close()


def test_gold_ods_check_fails_when_row_deleted(ods_settings: OdsSettings, gold_tables) -> None:
    """After a row is deleted from the ODS, read_table + ods_check fails."""
    gold = _gold(gold_tables)
    dg.materialize(
        [*(_stub(e, gold[e]) for e in ENTITIES), make_gold_ods_asset(ods_settings)],
        resources={"io_manager": dg.InMemoryIOManager(), ODS_IO_MANAGER_KEY: OdsIOManager()},
        raise_on_error=True,
    )
    table = ODS_TABLES["employee"]
    conn = psycopg2.connect(
        host=ods_settings.host,
        port=ods_settings.port,
        dbname=ods_settings.db,
        user=ods_settings.user,
        password=ods_settings.password.get_secret_value(),
    )
    try:
        with conn, conn.cursor() as cur:
            cur.execute(f"DELETE FROM {table.name} WHERE {table.key} = (SELECT min({table.key}) FROM {table.name})")
        with conn.cursor() as cur:
            ods = {e: read_table(cur, ODS_TABLES[e], gold[e].select(ODS_TABLES[e].columns).schema) for e in ENTITIES}
    finally:
        conn.close()

    result = ods_check(gold, ods, ODS_TABLES)

    assert not result.passed
    assert result.metadata["mismatched"].value == "employee"


def test_gold_ods_names_its_ods_table(minimal_env) -> None:
    """gold_ods carries the Postgres namespace and the employee table of /persons."""
    node = importlib.reload(importlib.import_module("etl.definitions")).defs.resolve_asset_graph().get(ODS_ASSET_KEY)
    assert dataset_identity(node, namespace="ducklake") == ("postgres://postgres:5432", "ods.public.hr_employee")


def test_ods_name_ends_with_persons_table() -> None:
    """The ODS dataset name ends with the table that /persons reads."""
    name = ods_lineage_metadata(OdsSettings(user="u", password=SecretStr("p")))["openlineage/name"]
    assert name.endswith(ODS_TABLES["employee"].name)


def test_ods_name_follows_other_host() -> None:
    """Another ODS host gives another namespace."""
    settings = OdsSettings(host="pg.example", port=6543, db="x", user="u", password=SecretStr("p"))
    assert ods_lineage_metadata(settings) == {
        "openlineage/namespace": "postgres://pg.example:6543",
        "openlineage/name": "x.public.hr_employee",
    }
