# SPDX-License-Identifier: MPL-2.0
"""dlt destination for SRDP's DuckLake catalog and the IO manager of the assets that dlt writes."""

from urllib.parse import quote

import dagster as dg
import dlt
from dlt.common.configuration.specs import AwsCredentials
from dlt.common.destination import Destination
from dlt.common.storages.configuration import FilesystemConfiguration
from dlt.destinations.impl.ducklake.configuration import DuckLakeCredentials

from srdp.io.ducklake import DuckLakeSettings, S3StorageSettings, catalog_data_path

METADATA_SCHEMA = "public"
DUCKLAKE_NAME = "ducklake"
BRONZE_DATASET = "bronze"
BRONZE_IO_MANAGER_KEY = "dlt_bronze"


def ducklake_destination(settings: DuckLakeSettings, s3: S3StorageSettings | None) -> Destination:
    """Build the dlt destination for SRDP's own DuckLake catalog.

    Args:
        settings: DuckLake catalog and storage settings.
        s3: S3 settings and writer key, required when the storage backend is ``s3``.

    Returns:
        A dlt ``ducklake`` destination with the same Postgres catalog and data path. With
        ``extension_directory`` set, its connections load DuckDB extensions from there and download none.

    Raises:
        ValueError: If the storage backend is ``s3`` and ``s3`` is None.
    """
    user = quote(settings.pg_user, safe="")
    password = quote(settings.pg_password, safe="")
    catalog = f"postgresql://{user}:{password}@{settings.pg_host}:{settings.pg_port}/{settings.pg_db}"
    if settings.storage_backend == "s3":
        if s3 is None:
            msg = "storage_backend is 's3' but no S3 settings were given"
            raise ValueError(msg)
        scheme = "https" if s3.use_ssl else "http"
        storage: str | FilesystemConfiguration = FilesystemConfiguration(
            bucket_url=f"s3://{s3.bucket}/{s3.prefix}".rstrip("/"),
            credentials=AwsCredentials(
                aws_access_key_id=s3.key_id,
                aws_secret_access_key=s3.secret.get_secret_value(),
                endpoint_url=f"{scheme}://{s3.endpoint}",
                region_name=s3.region,
            ),
        )
    else:
        storage = catalog_data_path(settings)
    credentials = DuckLakeCredentials(
        ducklake_name=DUCKLAKE_NAME,
        catalog=catalog,
        metadata_schema=METADATA_SCHEMA,
        storage=storage,
    )
    if settings.extension_directory is not None:
        credentials.global_config = {
            "extension_directory": settings.extension_directory,
            "autoinstall_known_extensions": False,
        }
    return dlt.destinations.ducklake(credentials=credentials)


class DltBronzeIOManager(dg.IOManager):
    """IO manager for assets that dlt writes itself: stores nothing and cannot load."""

    def handle_output(self, context: dg.OutputContext, obj: None) -> None:
        """Store nothing."""

    def load_input(self, context: dg.InputContext) -> None:
        """Raise for every input.

        Raises:
            NotImplementedError: Always.
        """
        msg = f"asset {context.asset_key} is written by dlt and has no Dagster loader"
        raise NotImplementedError(msg)
