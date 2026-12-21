import psycopg2
import pytest

from etl.ingest import ducklake_destination, ingest, make_pipeline
from srdp.io.ducklake import DuckLakeSettings, S3StorageSettings, catalog_data_path, setup_ducklake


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
    assert credentials.catalog.to_native_representation() == "postgresql://postgres:pw@db:5432/cat"
    assert credentials.storage["bucket_url"] == catalog_data_path(settings)
    assert credentials.storage.get("credentials") is None


def test_destination_s3_uses_bucket_and_key(monkeypatch):
    """The s3 backend points dlt at the bucket prefix with the writer key."""
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    _s3_env(monkeypatch)

    credentials = ducklake_destination(DuckLakeSettings(), S3StorageSettings()).config_params["credentials"]

    assert credentials.metadata_schema == "public"
    assert credentials.storage["bucket_url"] == "s3://lake/demo"
    assert credentials.storage["credentials"]["aws_access_key_id"] == "key-id"
    assert credentials.storage["credentials"]["endpoint_url"] == "https://garage:3900"


def test_destination_s3_without_settings_fails(monkeypatch):
    """The s3 backend without S3 settings raises ValueError."""
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_STORAGE_BACKEND", "s3")

    with pytest.raises(ValueError, match="S3"):
        ducklake_destination(DuckLakeSettings(), None)


def _bronze_count(settings, table):
    with setup_ducklake(settings) as conn:
        return conn.execute(f"SELECT count(*) FROM ducklake.bronze.{table}").fetchone()[0]


def _source_count(dsn, table):
    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM {table}")
        return cur.fetchone()[0]


def test_second_run_appends_nothing(source_dsn, ducklake_settings):
    """Two runs without a source change keep bronze.hr_contract unchanged."""
    pipeline = make_pipeline(ducklake_destination(ducklake_settings, None))

    ingest(pipeline, source_dsn)
    first = _bronze_count(ducklake_settings, "hr_contract")
    ingest(pipeline, source_dsn)

    assert first == _source_count(source_dsn, "contract")
    assert _bronze_count(ducklake_settings, "hr_contract") == first
