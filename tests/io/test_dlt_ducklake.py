# SPDX-License-Identifier: MPL-2.0
from pathlib import Path

import dlt
import pytest

from srdp.io.dlt_ducklake import BRONZE_DATASET, ducklake_destination
from srdp.io.ducklake import DuckLakeSettings, S3StorageSettings, catalog_data_path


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


def test_destination_encodes_catalog_password(monkeypatch):
    """A password with @, : and / parses back to the original from the catalog URL."""
    tricky = "p@ss:w/rd"
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", tricky)

    credentials = ducklake_destination(DuckLakeSettings(), None).config_params["credentials"]

    assert credentials.catalog.password == tricky
    assert credentials.catalog.host == "localhost"


def test_destination_s3_without_settings_fails(monkeypatch):
    """The s3 backend without S3 settings raises ValueError."""
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_STORAGE_BACKEND", "s3")

    with pytest.raises(ValueError, match="S3"):
        ducklake_destination(DuckLakeSettings(), None)


def test_dlt_uses_the_baked_extensions(ducklake_settings, tmp_path, monkeypatch):
    """With an extension directory set, dlt loads from it and downloads nothing."""
    monkeypatch.setenv("DLT_DATA_DIR", str(tmp_path / "dlt"))
    baked = tmp_path / "extensions"
    baked.symlink_to(Path.home() / ".duckdb" / "extensions")
    settings = ducklake_settings.model_copy(update={"extension_directory": str(baked)})

    pipeline = dlt.pipeline(
        pipeline_name="probe", destination=ducklake_destination(settings, None), dataset_name=BRONZE_DATASET
    )

    with pipeline.sql_client() as client:
        rows = client.execute_sql(
            "SELECT current_setting('extension_directory'), current_setting('autoinstall_known_extensions')"
        )

    assert rows == [(str(baked), False)]
