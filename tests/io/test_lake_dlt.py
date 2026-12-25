from unittest.mock import MagicMock

import pytest

from srdp.io.ducklake import DuckLakeCatalog, DuckLakeSettings, catalog_data_path, storage_backend_from_env
from srdp.io.lake import DltLakeStorage, DltLakeTarget, LakeCatalog
from srdp.io.lake_dlt import dlt_destination


def _s3_env(monkeypatch):
    monkeypatch.setenv("DUCKLAKE_STORAGE_BACKEND", "s3")
    monkeypatch.setenv("DUCKLAKE_S3_BUCKET", "lake")
    monkeypatch.setenv("DUCKLAKE_S3_PREFIX", "demo")
    monkeypatch.setenv("DUCKLAKE_S3_ENDPOINT", "garage:3900")
    monkeypatch.setenv("DUCKLAKE_S3_URL_STYLE", "path")
    monkeypatch.setenv("DUCKLAKE_S3_REGION", "garage")
    monkeypatch.setenv("DUCKLAKE_S3_KEY_ID", "key-id")
    monkeypatch.setenv("DUCKLAKE_S3_SECRET", "key-secret")


def _catalog() -> DuckLakeCatalog:
    settings = DuckLakeSettings(_env_file=None)
    return DuckLakeCatalog(settings, storage_backend_from_env(settings))


def _credentials():
    return dlt_destination(_catalog()).destination.config_params["credentials"]


def test_destination_is_ducklake(monkeypatch, tmp_path):
    """The DuckLake catalog gives the dlt destination ducklake without a table format."""
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", str(tmp_path / "lake"))

    target = dlt_destination(_catalog())

    assert target.destination.destination_name == "ducklake"
    assert target.table_format is None


def test_destination_uses_srdp_catalog(monkeypatch, tmp_path):
    """The local backend gives schema public, SRDP's catalog and its data path."""
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_PG_HOST", "db")
    monkeypatch.setenv("DUCKLAKE_PG_DB", "cat")
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", str(tmp_path / "lake"))

    credentials = _credentials()

    assert credentials.metadata_schema == "public"
    assert credentials.catalog.to_native_representation() == "postgresql://postgres@db:5432/cat"
    assert credentials.storage.bucket_url == catalog_data_path(DuckLakeSettings(_env_file=None))
    assert credentials.storage.credentials is None or not credentials.storage.credentials.is_resolved()


def test_destination_s3_uses_bucket_and_key(monkeypatch):
    """The s3 backend points dlt at the bucket prefix with the writer key."""
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    _s3_env(monkeypatch)

    credentials = _credentials()

    assert credentials.metadata_schema == "public"
    assert credentials.storage.bucket_url == "s3://lake/demo"
    assert credentials.storage.credentials.aws_access_key_id == "key-id"
    assert credentials.storage.credentials.aws_secret_access_key == "key-secret"  # noqa: S105
    assert credentials.storage.credentials.endpoint_url == "https://garage:3900"
    assert credentials.storage.credentials.region_name == "garage"


def test_destination_encodes_catalog_user(monkeypatch, tmp_path):
    """A user with @, : and / parses back to the original from the catalog URL."""
    monkeypatch.setenv("DUCKLAKE_PG_USER", "us@er:w/x")
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", str(tmp_path / "lake"))

    credentials = _credentials()

    assert credentials.catalog.username == "us@er:w/x"
    assert credentials.catalog.host == "localhost"


def test_destination_sets_extension_directory(monkeypatch, tmp_path):
    """An extension directory reaches dlt with autoinstall off."""
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", str(tmp_path / "lake"))
    monkeypatch.setenv("DUCKLAKE_EXTENSION_DIRECTORY", "/opt/ext")

    credentials = _credentials()

    assert credentials.global_config == {"extension_directory": "/opt/ext", "autoinstall_known_extensions": False}


def test_credentials_hide_the_catalog_password(monkeypatch, tmp_path):
    """The catalog URL has no password, and the repr of the dlt target does not show it either."""
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw-visible")
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", str(tmp_path / "lake"))

    target = _catalog().dlt_credentials()

    assert "pw-visible" not in target.catalog_url.get_secret_value()
    assert "pw-visible" not in repr(target)
    assert target.kind == "ducklake"


def test_filesystem_target_is_not_built_yet():
    """A catalog with a filesystem target fails with NotImplementedError that names #382."""
    catalog = MagicMock(spec=LakeCatalog)
    catalog.dlt_credentials.return_value = DltLakeTarget(
        kind="filesystem", catalog_url="http://catalog", storage=DltLakeStorage(bucket_url="s3://b")
    )

    with pytest.raises(NotImplementedError, match="#382"):
        dlt_destination(catalog)
