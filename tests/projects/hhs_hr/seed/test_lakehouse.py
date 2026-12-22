import uuid

import dlt
import duckdb
import pytest

from seed import lakehouse
from srdp.io.ducklake import DuckLakeSettings, attach_catalog


@pytest.fixture
def ducklake_settings(monkeypatch, postgres, tmp_path):
    """DuckLake settings for a fresh catalog on the throwaway Postgres, with local data files."""
    database = f"ducklake_{uuid.uuid4().hex[:8]}"
    postgres.createdb(database)
    monkeypatch.setenv("DUCKLAKE_PG_HOST", "127.0.0.1")
    monkeypatch.setenv("DUCKLAKE_PG_PORT", str(postgres.port))
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_PG_DB", database)
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", str(tmp_path / "lake"))
    return DuckLakeSettings()


def _schemas(settings):
    with duckdb.connect() as conn:
        attach_catalog(conn, settings)
        rows = conn.execute("SELECT schema_name FROM duckdb_schemas() WHERE database_name = 'ducklake'").fetchall()
    return {row[0] for row in rows}


def test_drop_schemas_removes_the_five(ducklake_settings):
    """Dropping removes the five lakehouse schemas with their tables and keeps main."""
    with duckdb.connect() as conn:
        attach_catalog(conn, ducklake_settings)
        for schema in lakehouse.LAKEHOUSE_SCHEMAS:
            conn.execute(f"CREATE SCHEMA ducklake.{schema}")
            conn.execute(f"CREATE TABLE ducklake.{schema}.t AS SELECT 1 AS a")

    lakehouse.drop_schemas(ducklake_settings)

    assert _schemas(ducklake_settings) == {"main"}


def test_drop_schemas_twice_succeeds(ducklake_settings):
    """A second drop finds no schemas and still succeeds."""
    lakehouse.drop_schemas(ducklake_settings)
    lakehouse.drop_schemas(ducklake_settings)
    assert _schemas(ducklake_settings) == {"main"}


def test_drop_pipeline_state_clears_local_state(monkeypatch, tmp_path):
    """Dropping the state makes the next HR pipeline run a first run."""
    monkeypatch.setenv("DLT_DATA_DIR", str(tmp_path / "dlt"))
    pipeline = dlt.pipeline(pipeline_name=lakehouse.HR_PIPELINE_NAME, destination="duckdb", dataset_name="bronze")
    pipeline.run([{"a": 1}], table_name="t")
    assert not dlt.pipeline(pipeline_name=lakehouse.HR_PIPELINE_NAME).first_run

    lakehouse.drop_pipeline_state()

    assert dlt.pipeline(pipeline_name=lakehouse.HR_PIPELINE_NAME).first_run


def test_drop_pipeline_state_clears_cdc_state(monkeypatch, tmp_path):
    """Dropping the state also makes the next CDC pipeline run a first run."""
    monkeypatch.setenv("DLT_DATA_DIR", str(tmp_path / "dlt"))
    pipeline = dlt.pipeline(pipeline_name=lakehouse.CDC_PIPELINE_NAME, destination="duckdb", dataset_name="bronze")
    pipeline.run([{"a": 1}], table_name="t")

    lakehouse.drop_pipeline_state()

    assert dlt.pipeline(pipeline_name=lakehouse.CDC_PIPELINE_NAME).first_run
