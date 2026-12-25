"""The dlt destination for a lake catalog."""

from typing import Literal

from dlt.common.configuration.specs import AwsCredentials
from dlt.common.destination import Destination
from dlt.common.storages.configuration import FilesystemConfiguration
from dlt.destinations import ducklake
from dlt.destinations.impl.ducklake.configuration import DuckLakeCredentials
from pydantic import BaseModel, ConfigDict

from srdp.io.lake import DltLakeStorage, DltLakeTarget, LakeCatalog

DUCKLAKE_NAME = "ducklake"
METADATA_SCHEMA = "public"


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

    Raises:
        NotImplementedError: If the catalog asks for a ``filesystem`` destination, which #382 adds.
    """
    target = catalog.dlt_credentials()
    if target.kind == "filesystem":
        msg = "a filesystem dlt destination is not built yet, see #382"
        raise NotImplementedError(msg)
    return DltWriteTarget(destination=_ducklake_destination(target))


def _ducklake_destination(target: DltLakeTarget) -> Destination:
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
    return FilesystemConfiguration(
        bucket_url=storage.bucket_url,
        credentials=AwsCredentials(
            aws_access_key_id=storage.s3.key_id,
            aws_secret_access_key=storage.s3.secret.get_secret_value(),
            endpoint_url=storage.s3.endpoint_url,
            region_name=storage.s3.region,
        ),
    )
