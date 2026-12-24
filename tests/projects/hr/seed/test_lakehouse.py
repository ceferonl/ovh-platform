import uuid

import dlt
import pytest

from seed import lakehouse
from srdp.io.lake import LakeSettings, get_lake_catalog


@pytest.fixture
def catalog(monkeypatch, postgres, tmp_path):
    """A lake catalog for a fresh DuckLake catalog on the throwaway Postgres, with local data files."""
    database = f"ducklake_{uuid.uuid4().hex[:8]}"
    postgres.createdb(database)
    monkeypatch.setenv("DUCKLAKE_PG_HOST", "127.0.0.1")
    monkeypatch.setenv("DUCKLAKE_PG_PORT", str(postgres.port))
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_PG_DB", database)
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", str(tmp_path / "lake"))
    return get_lake_catalog(LakeSettings())


def _schemas(catalog):
    with catalog.connect() as conn:
        rows = conn.execute("SELECT schema_name FROM duckdb_schemas() WHERE database_name = 'ducklake'").fetchall()
    return {row[0] for row in rows}


def test_drop_schemas_removes_the_five(catalog):
    """Dropping removes the five lakehouse schemas with their tables and keeps main."""
    with catalog.connect(writer=True) as conn:
        for schema in lakehouse.LAKEHOUSE_SCHEMAS:
            conn.execute(f"CREATE SCHEMA ducklake.{schema}")
            conn.execute(f"CREATE TABLE ducklake.{schema}.t AS SELECT 1 AS a")

    lakehouse.drop_schemas(catalog)

    assert _schemas(catalog) == {"main"}


def test_drop_schemas_twice_succeeds(catalog):
    """A second drop finds no schemas and still succeeds."""
    lakehouse.drop_schemas(catalog)
    lakehouse.drop_schemas(catalog)
    assert _schemas(catalog) == {"main"}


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
