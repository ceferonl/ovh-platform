import traceback
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import psycopg2
import pytest
from dlt.pipeline.exceptions import PipelineStepFailed

from etl.ingest import bronze_column_schema, ducklake_destination, ingest, make_pipeline, make_resource, select_newer
from seed import source
from seed.generate import MUTATION_CONTRACT_ID
from srdp.io.ducklake import (
    DuckLakeSettings,
    S3StorageSettings,
    catalog_data_path,
    initialize_catalog,
    setup_ducklake,
)


def _s3_env(monkeypatch):
    monkeypatch.setenv("DUCKLAKE_STORAGE_BACKEND", "s3")
    monkeypatch.setenv("DUCKLAKE_S3_BUCKET", "lake")
    monkeypatch.setenv("DUCKLAKE_S3_PREFIX", "demo")
    monkeypatch.setenv("DUCKLAKE_S3_ENDPOINT", "garage:3900")
    monkeypatch.setenv("DUCKLAKE_S3_URL_STYLE", "path")
    monkeypatch.setenv("DUCKLAKE_S3_REGION", "garage")
    monkeypatch.setenv("DUCKLAKE_S3_KEY_ID", "key-id")
    monkeypatch.setenv("DUCKLAKE_S3_SECRET", "key-secret")


def test_destination_uses_srdp_catalog(monkeypatch, tmp_path):
    """The local backend gives schema public, SRDP's catalog and its data path."""
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_PG_HOST", "db")
    monkeypatch.setenv("DUCKLAKE_PG_DB", "cat")
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", str(tmp_path / "lake"))
    settings = DuckLakeSettings()

    credentials = ducklake_destination(settings, None).config_params["credentials"]

    assert credentials.metadata_schema == "public"
    assert credentials.catalog.to_native_representation() == "postgresql://postgres@db:5432/cat"
    assert credentials.storage.bucket_url == catalog_data_path(settings)
    assert credentials.storage.credentials is None or not credentials.storage.credentials.is_resolved()


def test_destination_s3_uses_bucket_and_key(monkeypatch):
    """The s3 backend points dlt at the bucket prefix with the writer key."""
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    _s3_env(monkeypatch)

    credentials = ducklake_destination(DuckLakeSettings(), S3StorageSettings()).config_params["credentials"]

    assert credentials.metadata_schema == "public"
    assert credentials.storage.bucket_url == "s3://lake/demo"
    assert credentials.storage.credentials.aws_access_key_id == "key-id"
    assert credentials.storage.credentials.endpoint_url == "https://garage:3900"


def test_destination_encodes_catalog_user(monkeypatch):
    """A user with @, : and / parses back to the original from the catalog URL."""
    tricky = "us@er:w/x"
    monkeypatch.setenv("DUCKLAKE_PG_USER", tricky)
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")

    credentials = ducklake_destination(DuckLakeSettings(), None).config_params["credentials"]

    assert credentials.catalog.username == tricky
    assert credentials.catalog.host == "localhost"


def test_destination_s3_without_settings_fails(monkeypatch):
    """The s3 backend without S3 settings raises ValueError."""
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_STORAGE_BACKEND", "s3")

    with pytest.raises(ValueError, match="S3"):
        ducklake_destination(DuckLakeSettings(), None)


def test_dlt_uses_the_baked_extensions(ducklake_settings, tmp_path):
    """With an extension directory set, dlt loads from it and downloads nothing."""
    baked = tmp_path / "extensions"
    baked.symlink_to(Path.home() / ".duckdb" / "extensions")
    settings = ducklake_settings.model_copy(update={"extension_directory": str(baked)})

    with make_pipeline(ducklake_destination(settings, None)).sql_client() as client:
        rows = client.execute_sql(
            "SELECT current_setting('extension_directory'), current_setting('autoinstall_known_extensions')"
        )

    assert rows == [(str(baked), False)]


def test_dlt_attaches_an_s3_lake(postgres, ducklake_settings, monkeypatch):
    """On the s3 backend dlt attaches the catalog with the bucket path and creates the S3 secret."""
    _s3_env(monkeypatch)
    postgres.createdb("ducklake_s3")
    settings = ducklake_settings.model_copy(update={"storage_backend": "s3", "pg_db": "ducklake_s3"})
    initialize_catalog(settings)

    with make_pipeline(ducklake_destination(settings, S3StorageSettings())).sql_client() as client:
        paths = client.execute_sql("SELECT value FROM ducklake.options() WHERE option_name = 'data_path'")
        secrets = client.execute_sql("SELECT type FROM duckdb_secrets() ORDER BY type")

    assert paths == [("s3://lake/demo/",)]
    assert secrets == [("postgres",), ("s3",)]


@pytest.mark.parametrize("change", [{}, {"pg_port": 1}], ids=["refused", "unreachable"])
def test_failed_load_hides_the_password(source_dsn, ducklake_settings, change):
    """A load that cannot connect to the catalog fails without the password in the whole traceback."""
    settings = ducklake_settings.model_copy(update={"pg_password": "Kw4x'\\pw", **change})

    with pytest.raises(PipelineStepFailed, match="Unable to connect to Postgres") as raised:
        ingest(make_pipeline(ducklake_destination(settings, None)), source_dsn)

    assert "Kw4x" not in "".join(traceback.format_exception(raised.value))


def _bronze_count(settings, table):
    with setup_ducklake(settings) as conn:
        return conn.execute(f"SELECT count(*) FROM ducklake.bronze.{table}").fetchone()[0]


def _source_count(dsn, table):
    with closing(psycopg2.connect(dsn)) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {table}")
        return cur.fetchone()[0]


def _bronze_fte(settings):
    with setup_ducklake(settings) as conn:
        rows = conn.execute(
            "SELECT fte FROM ducklake.bronze.hr_contract WHERE contract_id = ? ORDER BY mutatiedatum",
            [MUTATION_CONTRACT_ID],
        ).fetchall()
    return [float(row[0]) for row in rows]


def _contract_columns(pipeline):
    return {name: col["data_type"] for name, col in pipeline.default_schema.tables["hr_contract"]["columns"].items()}


def test_second_run_appends_nothing(source_dsn, ducklake_settings):
    """Two runs without a source change keep bronze.hr_contract unchanged."""
    pipeline = make_pipeline(ducklake_destination(ducklake_settings, None))

    ingest(pipeline, source_dsn)
    first = _bronze_count(ducklake_settings, "hr_contract")
    ingest(pipeline, source_dsn)

    assert first == _source_count(source_dsn, "contract")
    assert _bronze_count(ducklake_settings, "hr_contract") == first


def test_mutate_fte_adds_one_row(source_dsn, ducklake_settings):
    """A mutate-fte between two runs adds exactly one row with fte 1.0."""
    pipeline = make_pipeline(ducklake_destination(ducklake_settings, None))

    ingest(pipeline, source_dsn)
    before = _bronze_count(ducklake_settings, "hr_contract")
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.mutate_fte(conn)
    ingest(pipeline, source_dsn)

    assert _bronze_count(ducklake_settings, "hr_contract") == before + 1
    assert _bronze_fte(ducklake_settings) == [float(source.MUTATION_FTE_BEFORE), float(source.MUTATION_FTE_AFTER)]


def test_rerun_keeps_contract_schema(source_dsn, ducklake_settings):
    """A second run leaves the hr_contract column types unchanged."""
    pipeline = make_pipeline(ducklake_destination(ducklake_settings, None))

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
    pipeline = make_pipeline(ducklake_destination(ducklake_settings, None))
    ingest(pipeline, source_dsn)

    schema = bronze_column_schema(pipeline, "contract")

    assert {"contract_id", "fte", "mutatiedatum", "_dlt_load_id"} <= {col.name for col in schema.columns}
