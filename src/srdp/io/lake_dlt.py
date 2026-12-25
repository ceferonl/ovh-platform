"""The dlt destination for a lake catalog."""

from dataclasses import field
from functools import cached_property
from typing import Literal

from dlt.common.configuration import configspec
from dlt.common.configuration.specs import AwsCredentials, CredentialsConfiguration
from dlt.common.destination import Destination, DestinationCapabilitiesContext
from dlt.common.schema import Schema
from dlt.common.schema.typing import TTableFormat
from dlt.common.storages.configuration import FilesystemConfiguration
from dlt.destinations import ducklake, filesystem
from dlt.destinations.impl.ducklake.configuration import DuckLakeCredentials
from dlt.destinations.impl.filesystem.configuration import FilesystemDestinationClientConfiguration
from dlt.destinations.impl.filesystem.filesystem import FilesystemClient
from pydantic import BaseModel, ConfigDict
from pyiceberg.catalog import Catalog, load_catalog

from srdp.io.lake import DltDuckLakeTarget, DltIcebergTarget, DltLakeStorage, DltS3Access, LakeCatalog

DUCKLAKE_NAME = "ducklake"
METADATA_SCHEMA = "public"
ICEBERG_CATALOG_NAME = "lakekeeper"
ADDRESSING_STYLES = {"path": "path", "vhost": "virtual"}

CatalogProperties = dict[str, str | dict[str, str]]


class DltWriteTarget(BaseModel):
    """A dlt destination and the table format to pass to ``pipeline.run``."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    destination: Destination
    table_format: Literal["iceberg"] | None = None


def dlt_destination(catalog: LakeCatalog) -> DltWriteTarget:
    """Build the dlt destination that writes into ``catalog``.

    Args:
        catalog: The lake catalog to write into.

    Returns:
        The destination and the table format. DuckLake needs no table format.
    """
    target = catalog.dlt_credentials()
    if isinstance(target, DltIcebergTarget):
        return DltWriteTarget(destination=_iceberg_destination(target), table_format="iceberg")
    return DltWriteTarget(destination=_ducklake_destination(target))


# ---------------------------------------------------------------------------
# Iceberg
# ---------------------------------------------------------------------------


@configspec
class RestCatalogCredentials(CredentialsConfiguration):
    """The PyIceberg properties of a REST catalog. As credentials, dlt keeps them out of its trace and its repr."""

    properties: CatalogProperties = field(default_factory=dict)


@configspec
class IcebergRestConfiguration(FilesystemDestinationClientConfiguration):
    """The dlt configuration of a bucket with Iceberg tables, plus their REST catalog."""

    rest_catalog: RestCatalogCredentials = field(default_factory=RestCatalogCredentials)


class IcebergRestClient(FilesystemClient):
    """A dlt client that opens the Iceberg catalog of its own configuration."""

    def __init__(
        self, schema: Schema, config: IcebergRestConfiguration, capabilities: DestinationCapabilitiesContext
    ) -> None:
        """Store the properties of the catalog next to what dlt stores."""
        super().__init__(schema, config, capabilities)
        self._catalog_properties = config.rest_catalog.properties

    def get_open_table_catalog(self, table_format: TTableFormat, catalog_name: str | None = None) -> Catalog:
        """Return the REST catalog, with a namespace for the dataset of this client."""
        if table_format != "iceberg":
            return super().get_open_table_catalog(table_format, catalog_name)
        # The lookup of dlt itself would write the secrets of the catalog to the trace file of the pipeline.
        self._rest_catalog.create_namespace_if_not_exists(self.dataset_name)
        return self._rest_catalog

    @cached_property
    def _rest_catalog(self) -> Catalog:
        """The connection to the catalog. PyIceberg asks for a token when it opens."""
        # PyIceberg annotates each property as a string, but takes the property ssl as a dict.
        return load_catalog(ICEBERG_CATALOG_NAME, **self._catalog_properties)  # ty: ignore[invalid-argument-type]


class IcebergRestDestination(filesystem):
    """The dlt ``filesystem`` destination, with Iceberg tables in the REST catalog that it is built with."""

    @property
    def spec(self) -> type[IcebergRestConfiguration]:
        """The configuration of this destination."""
        return IcebergRestConfiguration

    @property
    def client_class(self) -> type[IcebergRestClient]:
        """The client that writes the tables."""
        return IcebergRestClient


def iceberg_catalog_config(target: DltIcebergTarget) -> CatalogProperties:
    """Build the PyIceberg properties of the REST catalog of ``target``. They hold the secrets in plain text."""
    catalog, s3 = target.catalog, target.s3
    config: CatalogProperties = {
        "type": "rest",
        "uri": catalog.url,
        "warehouse": catalog.warehouse,
        # PyIceberg asks for temporary S3 keys by default. An empty value makes it use the key below.
        "header.X-Iceberg-Access-Delegation": "",
        "s3.endpoint": s3.endpoint_url,
        "s3.region": s3.region,
        "s3.access-key-id": s3.key_id,
        "s3.secret-access-key": s3.secret.get_secret_value(),
        "s3.force-virtual-addressing": str(s3.url_style == "vhost").lower(),
    }
    if catalog.login is not None:
        config["credential"] = f"{catalog.login.client_id}:{catalog.login.client_secret.get_secret_value()}"
        config["oauth2-server-uri"] = catalog.login.token_url
        config["scope"] = catalog.login.scope
    if catalog.ca_cert_file is not None:
        config["ssl"] = {"cabundle": catalog.ca_cert_file}
    return config


def _iceberg_destination(target: DltIcebergTarget) -> Destination:
    """Build the dlt destination that writes Iceberg tables below the root of the warehouse."""
    return IcebergRestDestination(
        bucket_url=target.bucket_url,
        credentials=_aws_credentials(target.s3),
        destination_name="iceberg",
        # dlt 1.33 has an own argument config_kwargs, but does not pass it on to s3fs.
        kwargs={"config_kwargs": {"s3": {"addressing_style": ADDRESSING_STYLES[target.s3.url_style]}}},
        rest_catalog=RestCatalogCredentials(properties=iceberg_catalog_config(target)),
    )


# ---------------------------------------------------------------------------
# DuckLake
# ---------------------------------------------------------------------------


def _ducklake_destination(target: DltDuckLakeTarget) -> Destination:
    """Build the dlt ``ducklake`` destination for ``target``.

    Each connection runs the attach statements before dlt runs its own ``ATTACH IF NOT EXISTS``.
    """
    credentials = DuckLakeCredentials(
        ducklake_name=DUCKLAKE_NAME,
        catalog=target.catalog_url.get_secret_value(),
        metadata_schema=METADATA_SCHEMA,
        storage=_storage_configuration(target.storage),
    )
    credentials.statements = [statement.get_secret_value() for statement in target.attach_statements]
    if target.extension_directory is not None:
        credentials.global_config = {
            "extension_directory": target.extension_directory,
            "autoinstall_known_extensions": False,
        }
    return ducklake(credentials=credentials)


def _storage_configuration(storage: DltLakeStorage) -> str | FilesystemConfiguration:
    """Return the dlt storage setting: a path, or a bucket with its key."""
    if storage.s3 is None:
        return storage.bucket_url
    return FilesystemConfiguration(bucket_url=storage.bucket_url, credentials=_aws_credentials(storage.s3))


def _aws_credentials(s3: DltS3Access) -> AwsCredentials:
    """Return the S3 key and endpoint in the form that dlt takes."""
    return AwsCredentials(
        aws_access_key_id=s3.key_id,
        aws_secret_access_key=s3.secret.get_secret_value(),
        endpoint_url=s3.endpoint_url,
        region_name=s3.region,
    )
