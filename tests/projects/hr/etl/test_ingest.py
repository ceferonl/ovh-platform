import traceback
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import dagster as dg
import dlt
import psycopg2
import pytest
from dlt.common.schema.typing import TTableSchema
from dlt.pipeline.exceptions import PipelineStepFailed
from tests.lake_connection import connect_lake

from etl.ingest import (
    bronze_column_schema,
    ingest,
    make_hr_assets,
    make_pipeline,
    make_resource,
    select_newer,
)
from seed import source
from seed.generate import MUTATION_CONTRACT_ID
from seed.settings import SourceSettings
from srdp.io.dlt_ducklake import BRONZE_IO_MANAGER_KEY, DltBronzeIOManager
from srdp.io.ducklake import ducklake_catalog_from_env
from srdp.io.lake import LakeCatalog
from srdp.io.lake_dlt import DltWriteTarget, dlt_destination


def _destination():
    """The dlt destination of the catalog that the DUCKLAKE_* environment names."""
    return dlt_destination(ducklake_catalog_from_env()).destination


def test_dlt_uses_the_baked_extensions(ducklake_settings, monkeypatch, tmp_path):
    """With an extension directory set, dlt loads from it and downloads nothing."""
    baked = tmp_path / "extensions"
    baked.symlink_to(Path.home() / ".duckdb" / "extensions")
    monkeypatch.setenv("DUCKLAKE_EXTENSION_DIRECTORY", str(baked))

    with make_pipeline(_destination()).sql_client() as client:
        rows = client.execute_sql(
            "SELECT current_setting('extension_directory'), current_setting('autoinstall_known_extensions')"
        )

    assert rows == [(str(baked), False)]


def _s3_env(monkeypatch):
    monkeypatch.setenv("DUCKLAKE_STORAGE_BACKEND", "s3")
    monkeypatch.setenv("DUCKLAKE_S3_BUCKET", "lake")
    monkeypatch.setenv("DUCKLAKE_S3_PREFIX", "demo")
    monkeypatch.setenv("DUCKLAKE_S3_ENDPOINT", "garage:3900")
    monkeypatch.setenv("DUCKLAKE_S3_URL_STYLE", "path")
    monkeypatch.setenv("DUCKLAKE_S3_REGION", "garage")
    monkeypatch.setenv("DUCKLAKE_S3_KEY_ID", "key-id")
    monkeypatch.setenv("DUCKLAKE_S3_SECRET", "key-secret")


def test_dlt_attaches_an_s3_lake(postgres, ducklake_settings, monkeypatch):
    """On the s3 backend dlt attaches the catalog with the bucket path and creates the S3 secret."""
    _s3_env(monkeypatch)
    postgres.createdb("ducklake_s3")
    monkeypatch.setenv("DUCKLAKE_PG_DB", "ducklake_s3")
    ducklake_catalog_from_env().initialize()

    with make_pipeline(_destination()).sql_client() as client:
        paths = client.execute_sql("SELECT value FROM ducklake.options() WHERE option_name = 'data_path'")
        secrets = client.execute_sql("SELECT type FROM duckdb_secrets() ORDER BY type")

    assert paths == [("s3://lake/demo/",)]
    assert secrets == [("postgres",), ("s3",)]


@pytest.mark.parametrize("change", [{}, {"DUCKLAKE_PG_PORT": "1"}], ids=["refused", "unreachable"])
def test_failed_load_hides_the_password(source_dsn, ducklake_settings, monkeypatch, change):
    """A load that cannot connect to the catalog fails without the password in the whole traceback."""
    for name, value in {"DUCKLAKE_PG_PASSWORD": "Kw4x'\\pw", **change}.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(PipelineStepFailed, match="Unable to connect to Postgres") as raised:
        ingest(make_pipeline(_destination()), source_dsn)

    assert "Kw4x" not in "".join(traceback.format_exception(raised.value))


def _bronze_count(settings, table):
    with connect_lake(settings) as conn:
        return conn.execute(f"SELECT count(*) FROM ducklake.bronze.{table}").fetchone()[0]


def _source_count(dsn, table):
    with closing(psycopg2.connect(dsn)) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {table}")
        return cur.fetchone()[0]


def _bronze_fte(settings):
    with connect_lake(settings) as conn:
        rows = conn.execute(
            "SELECT fte FROM ducklake.bronze.hr_contract WHERE contract_id = ? ORDER BY mutatiedatum",
            [MUTATION_CONTRACT_ID],
        ).fetchall()
    return [float(row[0]) for row in rows]


def _contract_columns(pipeline):
    return {name: col["data_type"] for name, col in pipeline.default_schema.tables["hr_contract"]["columns"].items()}


def test_second_run_appends_nothing(source_dsn, ducklake_settings):
    """Two runs without a source change keep bronze.hr_contract unchanged."""
    pipeline = make_pipeline(_destination())

    ingest(pipeline, source_dsn)
    first = _bronze_count(ducklake_settings, "hr_contract")
    ingest(pipeline, source_dsn)

    assert first == _source_count(source_dsn, "contract")
    assert _bronze_count(ducklake_settings, "hr_contract") == first


def test_mutate_fte_adds_one_row(source_dsn, ducklake_settings):
    """A mutate-fte between two runs adds exactly one row with fte 1.0."""
    pipeline = make_pipeline(_destination())

    ingest(pipeline, source_dsn)
    before = _bronze_count(ducklake_settings, "hr_contract")
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.mutate_fte(conn)
    ingest(pipeline, source_dsn)

    assert _bronze_count(ducklake_settings, "hr_contract") == before + 1
    assert _bronze_fte(ducklake_settings) == [float(source.MUTATION_FTE_BEFORE), float(source.MUTATION_FTE_AFTER)]


def test_rerun_keeps_contract_schema(source_dsn, ducklake_settings):
    """A second run leaves the hr_contract column types unchanged."""
    pipeline = make_pipeline(_destination())

    ingest(pipeline, source_dsn)
    first = _contract_columns(pipeline)
    version = pipeline.default_schema.version
    ingest(pipeline, source_dsn)

    assert first["fte"] == "decimal"
    assert first["mutatiedatum"] == "timestamp"
    assert _contract_columns(pipeline) == first
    assert pipeline.default_schema.version == version


def test_select_newer_without_cursor_has_no_where(source_dsn):
    """Without a last value the query selects the whole table."""
    query, params = select_newer("contract", None)

    with closing(psycopg2.connect(source_dsn)) as conn:
        assert query.as_string(conn) == 'SELECT * FROM "contract"'
    assert params == ()


def test_select_newer_filters_strictly_greater(source_dsn):
    """With a last value the query uses a strict > on mutatiedatum."""
    last = datetime(2026, 1, 1, tzinfo=UTC)

    query, params = select_newer("contract", last)

    with closing(psycopg2.connect(source_dsn)) as conn:
        assert query.as_string(conn) == 'SELECT * FROM "contract" WHERE "mutatiedatum" > %s'
    assert params == (last,)


def test_select_newer_unknown_table_fails():
    """A table outside seed.source.TABLES raises ValueError."""
    with pytest.raises(ValueError, match="unknown source table"):
        select_newer("pg_user", None)


def test_make_resource_unknown_table_fails():
    """make_resource rejects a table outside seed.source.TABLES."""
    with pytest.raises(ValueError, match="unknown source table"):
        make_resource("postgresql://unused", "pg_user")


def test_bronze_schema_lists_loaded_columns(source_dsn, ducklake_settings):
    """The schema metadata of bronze.hr_contract names the columns dlt loaded."""
    pipeline = make_pipeline(_destination())
    ingest(pipeline, source_dsn)

    schema = bronze_column_schema(pipeline, "contract")

    assert {"contract_id", "fte", "mutatiedatum", "_dlt_load_id"} <= {col.name for col in schema.columns}


def test_bronze_uses_the_table_format(source_dsn, monkeypatch):
    """The bronze asset passes the table format of the destination to dlt, for each table."""
    formats = {}

    @dlt.destination
    def sink(_items: str, table: TTableSchema) -> None:
        formats[table["name"]] = table.get("table_format")

    target = DltWriteTarget(destination=sink(), table_format="iceberg")
    monkeypatch.setattr("etl.ingest.dlt_destination", lambda _catalog: target)
    asset = make_hr_assets(SourceSettings(dsn=source_dsn), MagicMock(spec=LakeCatalog))

    dg.materialize([asset], resources={BRONZE_IO_MANAGER_KEY: DltBronzeIOManager()})

    assert formats == {f"hr_{table}": "iceberg" for table in source.TABLES}
