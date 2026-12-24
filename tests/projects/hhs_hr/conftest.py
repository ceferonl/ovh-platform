import importlib
import uuid
from contextlib import closing
from typing import NamedTuple

import polars as pl
import psycopg2
import pytest

from etl.gold import build_contracts, build_employees, build_organisations
from etl.silver import clean_employments, clean_organisations, clean_persons
from seed import source
from seed.generate import REFERENCE_DATE, SourceTables, generate
from srdp.io.ducklake import DuckLakeSettings
from srdp.io.lake import LakeSettings, get_lake_catalog


def _as_bronze(frame: pl.DataFrame) -> pl.DataFrame:
    """Add the dlt load columns to a seed frame."""
    frame = frame.with_columns(
        pl.lit("1000.1").alias("_dlt_load_id"),
        pl.int_range(pl.len()).cast(pl.String).alias("_dlt_id"),
    )
    if "fte" in frame.columns:
        frame = frame.with_columns(pl.col("fte").cast(pl.Decimal(38, 9)))
    return frame


@pytest.fixture
def bronze_tables() -> SourceTables:
    """The seed as dlt writes it to bronze: load columns added and fte as decimal."""
    return SourceTables(*(_as_bronze(frame) for frame in generate()))


class SilverTables(NamedTuple):
    """The valid silver frames built from the seed."""

    persons: pl.DataFrame
    organisations: pl.DataFrame
    employments: pl.DataFrame


@pytest.fixture
def silver_tables(bronze_tables: SourceTables) -> SilverTables:
    """The valid silver frames of the seed, chained as the silver assets chain them."""
    persons = clean_persons(bronze_tables.employees).valid
    organisations = clean_organisations(bronze_tables.organisation_units, persons).valid
    employments = clean_employments(bronze_tables.contracts, persons, organisations).valid
    return SilverTables(persons=persons, organisations=organisations, employments=employments)


class GoldTables(NamedTuple):
    """The gold frames built from the valid silver frames of the seed."""

    organisations: pl.DataFrame
    contracts: pl.DataFrame
    employees: pl.DataFrame


@pytest.fixture
def gold_tables(silver_tables: SilverTables) -> GoldTables:
    """The gold frames of the seed on the seed reference date."""
    organisations = build_organisations(silver_tables.organisations)
    contracts = build_contracts(silver_tables.employments, silver_tables.persons, silver_tables.organisations)
    employees = build_employees(silver_tables.persons, contracts, organisations, REFERENCE_DATE)
    return GoldTables(organisations=organisations, contracts=contracts, employees=employees)


@pytest.fixture
def source_dsn(postgres):
    """DSN of a fresh source database filled with the generated HR seed."""
    database = f"hr_{uuid.uuid4().hex[:8]}"
    postgres.createdb(database)
    dsn = f"postgresql://postgres:pw@127.0.0.1:{postgres.port}/{database}"
    conn = psycopg2.connect(dsn)
    try:
        source.load(conn, generate())
    finally:
        conn.close()
    return dsn


@pytest.fixture
def ducklake_settings(monkeypatch, postgres, tmp_path):
    """DuckLake settings for an initialised fresh catalog, with local data files."""
    database = f"ducklake_{uuid.uuid4().hex[:8]}"
    postgres.createdb(database)
    monkeypatch.setenv("DUCKLAKE_PG_HOST", "127.0.0.1")
    monkeypatch.setenv("DUCKLAKE_PG_PORT", str(postgres.port))
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_PG_DB", database)
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", str(tmp_path / "lake"))
    ods_database = f"ods_{uuid.uuid4().hex[:8]}"
    postgres.createdb(ods_database)
    monkeypatch.setenv("ODS_PG_HOST", "127.0.0.1")
    monkeypatch.setenv("ODS_PG_PORT", str(postgres.port))
    monkeypatch.setenv("ODS_PG_DB", ods_database)
    monkeypatch.setenv("ODS_PG_USER", "postgres")
    monkeypatch.setenv("ODS_PG_PASSWORD", "pw")
    settings = DuckLakeSettings()
    get_lake_catalog(LakeSettings()).initialize()
    return settings


@pytest.fixture(autouse=True)
def marquez_url(monkeypatch):
    """Point the lineage sensor at an unreachable Marquez, so every load of the code location works."""
    monkeypatch.setenv("MARQUEZ_URL", "http://marquez.invalid:5000")


@pytest.fixture(autouse=True)
def gold_events_env(monkeypatch):
    """Point the gold event sensor at an unreachable broker, so every load of the code location works."""
    monkeypatch.setenv("GOLD_EVENTS_BOOTSTRAP_SERVERS", "127.0.0.1:1")
    monkeypatch.setenv("GOLD_EVENTS_USERNAME", "publisher")
    monkeypatch.setenv("GOLD_EVENTS_PASSWORD", "synthetic")


@pytest.fixture(autouse=True)
def dlt_state_dir(monkeypatch, tmp_path):
    """Keep dlt pipeline state in a per-test directory."""
    monkeypatch.setenv("DLT_DATA_DIR", str(tmp_path / "dlt"))


@pytest.fixture
def chain_defs(source_dsn, ducklake_settings, monkeypatch):
    """The hhs-hr definitions against the seeded source with the three bad contracts."""
    monkeypatch.setenv("HR_SOURCE_DSN", source_dsn)
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.inject_bad(conn)
    return importlib.reload(importlib.import_module("etl.definitions")).defs
