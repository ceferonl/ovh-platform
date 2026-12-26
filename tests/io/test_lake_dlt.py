from unittest.mock import MagicMock

import pytest
from dlt.common.configuration.utils import get_resolved_traces
from dlt.common.destination import Destination
from dlt.common.destination.client import JobClientBase
from dlt.common.destination.exceptions import OpenTableCatalogNotSupported
from dlt.common.schema import Schema
from dlt.common.storages.fsspec_filesystem import prepare_fsspec_args
from pyiceberg.catalog import Catalog

from srdp.io.ducklake import DuckLakeCatalog, DuckLakeSettings, catalog_data_path, storage_backend_from_env
from srdp.io.iceberg import IcebergCatalog, IcebergSettings
from srdp.io.lake_dlt import dlt_destination, iceberg_catalog_config
from srdp.io.storage import IcebergS3Settings

ICEBERG = {
    "catalog_url": "http://lakekeeper:8181/catalog",
    "warehouse": "lake",
    "client_id": "writer",
    "client_secret": "client-pw",
    "oauth2_token_url": "https://auth.example.org/oauth/v2/token",
    "oauth2_scope": "openid aud",
}
ICEBERG_S3 = {
    "bucket": "lake",
    "prefix": "/warehouse/",
    "endpoint": "garage:3900",
    "url_style": "path",
    "region": "garage",
    "use_ssl": False,
    "key_id": "GKWRITER",
    "secret": "s3-pw",
}


def _iceberg(s3: dict[str, object] | None = None, **overrides) -> IcebergCatalog:
    return IcebergCatalog(
        IcebergSettings(_env_file=None, **{**ICEBERG, **overrides}),
        IcebergS3Settings(_env_file=None, **{**ICEBERG_S3, **(s3 or {})}),
    )


def _client(destination: Destination) -> JobClientBase:
    """The client that dlt builds for a load into the schema bronze."""
    return destination.client(Schema("hr"), destination.spec()._bind_dataset_name("bronze"))


@pytest.fixture
def opened(monkeypatch) -> list[dict[str, object]]:
    """The properties of each catalog that PyIceberg is asked to open, in order. No catalog is contacted."""
    calls = []

    def load_catalog(name: str, **properties: object) -> MagicMock:
        calls.append(properties)
        return MagicMock(spec=Catalog)

    monkeypatch.setattr("srdp.io.lake_dlt.load_catalog", load_catalog)
    return calls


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


def test_iceberg_destination_uses_rest_catalog(opened):
    """On Iceberg dlt gets the table format and a destination that opens the REST catalog with its login."""
    target = dlt_destination(_iceberg())

    catalog = _client(target.destination).get_open_table_catalog("iceberg")

    assert target.table_format == "iceberg"
    catalog.create_namespace_if_not_exists.assert_called_once_with("bronze")
    assert opened == [
        {
            "type": "rest",
            "uri": "http://lakekeeper:8181/catalog",
            "warehouse": "lake",
            "credential": "writer:client-pw",
            "oauth2-server-uri": "https://auth.example.org/oauth/v2/token",
            "scope": "openid aud",
            "header.X-Iceberg-Access-Delegation": "",
            "s3.endpoint": "http://garage:3900",
            "s3.region": "garage",
            "s3.access-key-id": "GKWRITER",
            "s3.secret-access-key": "s3-pw",
            "s3.force-virtual-addressing": "false",
        }
    ]


def test_iceberg_client_opens_the_catalog_once(opened):
    """The calls of one load share a catalog, because each new one asks for a token."""
    client = _client(dlt_destination(_iceberg()).destination)

    assert client.get_open_table_catalog("iceberg") is client.get_open_table_catalog("iceberg")
    assert len(opened) == 1


def test_iceberg_client_refuses_another_format(opened):
    """A table format without a catalog gives the error of dlt."""
    with pytest.raises(OpenTableCatalogNotSupported):
        _client(dlt_destination(_iceberg()).destination).get_open_table_catalog("delta")

    assert opened == []


def test_iceberg_without_authorization_sends_no_login():
    """With authorization off, the properties of the catalog have no login."""
    properties = iceberg_catalog_config(_iceberg(authorization=False).dlt_credentials())

    assert {"credential", "oauth2-server-uri", "scope"}.isdisjoint(properties)
    assert properties["uri"] == "http://lakekeeper:8181/catalog"


def test_iceberg_trusts_the_ca_file():
    """The CA file reaches PyIceberg as the CA bundle of the catalog and the token endpoint."""
    properties = iceberg_catalog_config(_iceberg(ca_cert_file="/certs/ca.crt").dlt_credentials())

    assert properties["ssl"] == {"cabundle": "/certs/ca.crt"}


@pytest.mark.parametrize(
    ("s3", "endpoint", "virtual", "addressing"),
    [
        ({"url_style": "path", "use_ssl": False}, "http://garage:3900", "false", "path"),
        ({"url_style": "vhost", "use_ssl": True}, "https://garage:3900", "true", "virtual"),
    ],
    ids=["path-http", "vhost-https"],
)
def test_iceberg_s3_clients_use_the_settings(s3, endpoint, virtual, addressing):
    """PyIceberg and s3fs both get the scheme and the URL style of the bucket."""
    catalog = _iceberg(s3)

    properties = iceberg_catalog_config(catalog.dlt_credentials())
    s3fs_args = prepare_fsspec_args(_client(dlt_destination(catalog).destination).config)
    assert (properties["s3.endpoint"], properties["s3.force-virtual-addressing"]) == (endpoint, virtual)
    assert s3fs_args["endpoint_url"] == endpoint
    assert (s3fs_args["key"], s3fs_args["secret"]) == ("GKWRITER", "s3-pw")
    assert s3fs_args["config_kwargs"]["s3"] == {"addressing_style": addressing}


@pytest.mark.parametrize(
    ("prefix", "bucket_url"), [("/warehouse/", "s3://lake/warehouse"), ("", "s3://lake")], ids=["prefix", "root"]
)
def test_iceberg_writes_below_the_warehouse(prefix, bucket_url):
    """The bucket URL is the bucket with the key prefix of the warehouse, without a trailing slash."""
    destination = dlt_destination(_iceberg({"prefix": prefix})).destination

    assert destination.config_params["bucket_url"] == bucket_url


def test_iceberg_hides_its_secrets(opened):
    """No repr shows a secret, and neither does the record that dlt keeps of its configuration."""
    target = _iceberg().dlt_credentials()
    destination = dlt_destination(_iceberg()).destination
    _client(destination).get_open_table_catalog("iceberg")

    text = "".join(map(repr, (target, destination, get_resolved_traces().all_traces)))

    assert "client-pw" not in text
    assert "s3-pw" not in text
