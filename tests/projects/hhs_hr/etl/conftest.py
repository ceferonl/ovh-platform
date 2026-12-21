import uuid

import psycopg2
import pytest

from seed import source
from seed.generate import generate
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
