import importlib
import uuid
from contextlib import closing

import polars as pl
import psycopg2
import pytest

from seed import source
from seed.generate import SourceTables, generate
from srdp.io.ducklake import DuckLakeSettings, initialize_catalog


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
    settings = DuckLakeSettings()
    initialize_catalog(settings)
    return settings


@pytest.fixture(autouse=True)
def dlt_state_dir(monkeypatch, tmp_path):
    """Keep dlt pipeline state in a per-test directory."""
    monkeypatch.setenv("DLT_DATA_DIR", str(tmp_path / "dlt"))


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


@pytest.fixture
def chain_defs(source_dsn, ducklake_settings, monkeypatch):
    """The hhs-hr definitions against the seeded source with the three bad contracts."""
    monkeypatch.setenv("HR_SOURCE_DSN", source_dsn)
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.inject_bad(conn)
    return importlib.reload(importlib.import_module("etl.definitions")).defs
