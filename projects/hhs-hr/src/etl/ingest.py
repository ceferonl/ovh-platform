# SPDX-License-Identifier: MPL-2.0
"""Ingestion of the HR source into the DuckLake bronze schema with dlt."""

import dlt
from dlt.common.destination import Destination
from dlt.destinations.impl.ducklake.configuration import DuckLakeCredentials

from srdp.io.ducklake import DuckLakeSettings, S3StorageSettings, catalog_data_path

METADATA_SCHEMA = "public"
DUCKLAKE_NAME = "ducklake"


def ducklake_destination(settings: DuckLakeSettings, s3: S3StorageSettings | None) -> Destination:
    """Build the dlt destination for SRDP's own DuckLake catalog.

    Args:
        settings: DuckLake catalog and storage settings.
        s3: S3 settings and writer key, required when the storage backend is ``s3``.

    Returns:
        A dlt ``ducklake`` destination with the same Postgres catalog and data path.

    Raises:
        ValueError: If the storage backend is ``s3`` and ``s3`` is None.
    """
    catalog = (
        f"postgresql://{settings.pg_user}:{settings.pg_password}@{settings.pg_host}:{settings.pg_port}/{settings.pg_db}"
    )
    if settings.storage_backend == "s3":
        if s3 is None:
            msg = "storage_backend is 's3' but no S3 settings were given"
            raise ValueError(msg)
        scheme = "https" if s3.use_ssl else "http"
        storage = {
            "bucket_url": f"s3://{s3.bucket}/{s3.prefix}".rstrip("/"),
            "credentials": {
                "aws_access_key_id": s3.key_id,
                "aws_secret_access_key": s3.secret.get_secret_value(),
                "endpoint_url": f"{scheme}://{s3.endpoint}",
                "region_name": s3.region,
            },
        }
    else:
        storage = {"bucket_url": catalog_data_path(settings)}
    return dlt.destinations.ducklake(
        credentials=DuckLakeCredentials(
            ducklake_name=DUCKLAKE_NAME,
            catalog=catalog,
            metadata_schema=METADATA_SCHEMA,
            storage=storage,
        ),
    )
