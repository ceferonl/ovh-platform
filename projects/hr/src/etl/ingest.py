# SPDX-License-Identifier: MPL-2.0
"""Ingestion of the HR source into the DuckLake bronze schema with dlt."""

from collections.abc import Iterator
from contextlib import closing
from datetime import datetime
from urllib.parse import quote

import dagster as dg
import dlt
import psycopg2
from dlt.common.configuration.specs import AwsCredentials
from dlt.common.destination import Destination
from dlt.common.pipeline import LoadInfo
from dlt.common.storages.configuration import FilesystemConfiguration
from dlt.destinations.impl.ducklake.configuration import DuckLakeCredentials
from psycopg2 import sql
from psycopg2.extras import RealDictCursor

from seed.lakehouse import HR_PIPELINE_NAME
from seed.settings import SourceSettings
from seed.source import TABLES
from srdp.io.ducklake import DuckLakeSettings, S3StorageSettings, catalog_attach_statements, catalog_data_path

METADATA_SCHEMA = "public"
DUCKLAKE_NAME = "ducklake"
BRONZE_DATASET = "bronze"
CURSOR_COLUMN = "mutatiedatum"
BRONZE_IO_MANAGER_KEY = "dlt_bronze"


def ducklake_destination(settings: DuckLakeSettings, s3: S3StorageSettings | None) -> Destination:
    """Build the dlt destination for SRDP's own DuckLake catalog.

    Each connection attaches the catalog with ``catalog_attach_statements`` before dlt runs its own
    ``ATTACH IF NOT EXISTS``, so the catalog URL that dlt puts in that statement has no password.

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
    catalog = f"postgresql://{user}@{settings.pg_host}:{settings.pg_port}/{settings.pg_db}"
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
    credentials.statements = catalog_attach_statements(settings)
    if settings.extension_directory is not None:
        credentials.global_config = {
            "extension_directory": settings.extension_directory,
            "autoinstall_known_extensions": False,
        }
    return dlt.destinations.ducklake(credentials=credentials)


def _require_table(table: str) -> None:
    """Check that a table is one of ``seed.source.TABLES``.

    Raises:
        ValueError: If ``table`` is not one of ``seed.source.TABLES``.
    """
    if table not in TABLES:
        msg = f"unknown source table {table!r}, expected one of {TABLES}"
        raise ValueError(msg)


def select_newer(table: str, last_value: datetime | None) -> tuple[sql.Composed, tuple[datetime, ...]]:
    """Build the query for the rows of a source table newer than the cursor.

    Args:
        table: Source table, one of ``seed.source.TABLES``.
        last_value: Highest ``mutatiedatum`` loaded so far, or None for a first load.

    Returns:
        The query and its parameters. The query only has a ``WHERE`` when ``last_value`` is set.

    Raises:
        ValueError: If ``table`` is not one of ``seed.source.TABLES``.
    """
    _require_table(table)
    query = sql.SQL("SELECT * FROM {}").format(sql.Identifier(table))
    if last_value is None:
        return query, ()
    return query + sql.SQL(" WHERE {} > %s").format(sql.Identifier(CURSOR_COLUMN)), (last_value,)


def make_resource(source_dsn: str, table: str):  # noqa: ANN201 - dlt resources have no public type
    """Build an append resource that reads the rows of one source table newer than the cursor.

    Args:
        source_dsn: Connection string of the source Postgres.
        table: Source table, one of ``seed.source.TABLES``.

    Returns:
        A dlt resource named ``hr_<table>`` with an incremental cursor on ``mutatiedatum``.

    Raises:
        ValueError: If ``table`` is not one of ``seed.source.TABLES``.
    """
    _require_table(table)

    @dlt.resource(name=f"hr_{table}", table_name=f"hr_{table}", write_disposition="append")
    def rows(
        cursor: dlt.sources.incremental[datetime] = dlt.sources.incremental(CURSOR_COLUMN),  # noqa: B008
    ) -> Iterator[dict[str, object]]:
        """Yield the source rows with a ``mutatiedatum`` after the last loaded one."""
        query, params = select_newer(table, cursor.last_value)
        with closing(psycopg2.connect(source_dsn)) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, params)
            yield from cur

    return rows


def make_pipeline(destination: Destination) -> dlt.Pipeline:
    """Create the HR pipeline that loads into the ``bronze`` dataset.

    Args:
        destination: dlt destination to load into.

    Returns:
        The dlt pipeline named ``HR_PIPELINE_NAME``.
    """
    return dlt.pipeline(pipeline_name=HR_PIPELINE_NAME, destination=destination, dataset_name=BRONZE_DATASET)


def ingest(pipeline: dlt.Pipeline, source_dsn: str) -> LoadInfo:
    """Run one load over the resources of all source tables.

    Args:
        pipeline: Pipeline from ``make_pipeline``.
        source_dsn: Connection string of the source Postgres.

    Returns:
        The dlt load info of the run.
    """
    return pipeline.run([make_resource(source_dsn, table) for table in TABLES])


def bronze_column_schema(pipeline: dlt.Pipeline, table: str) -> dg.TableSchema:
    """Describe the columns that dlt loaded for one source table.

    Args:
        pipeline: Pipeline that has run, so that its schema lists the table.
        table: Source table name, without the ``hr_`` prefix.

    Returns:
        The columns of ``bronze.hr_<table>`` with their dlt data types.
    """
    columns = pipeline.default_schema.tables[f"hr_{table}"]["columns"]
    return dg.TableSchema(
        columns=[dg.TableColumn(name=name, type=str(col.get("data_type"))) for name, col in columns.items()]
    )


def make_hr_assets(
    source: SourceSettings, ducklake: DuckLakeSettings, s3: S3StorageSettings | None
) -> dg.AssetsDefinition:
    """Build the multi-asset that loads all HR source tables into bronze in one dlt run.

    Args:
        source: Settings of the HR source Postgres.
        ducklake: DuckLake catalog and storage settings.
        s3: S3 settings and writer key, required when the storage backend is ``s3``.

    Returns:
        A multi-asset with one asset ``["bronze", "hr_<table>"]`` for each source table.
    """
    specs = [dg.AssetSpec(key=["bronze", f"hr_{table}"]).with_io_manager_key(BRONZE_IO_MANAGER_KEY) for table in TABLES]

    @dg.multi_asset(name="hr_bronze", specs=specs)
    def hr_bronze() -> Iterator[dg.MaterializeResult]:
        """Run one dlt load of all source tables and report each asset as materialized."""
        pipeline = make_pipeline(ducklake_destination(ducklake, s3))
        load_info = ingest(pipeline, source.dsn.get_secret_value())
        load_info.raise_on_failed_jobs()
        for table, spec in zip(TABLES, specs, strict=True):
            yield dg.MaterializeResult(
                asset_key=spec.key,
                metadata={
                    "dlt_load_ids": ", ".join(load_info.loads_ids),
                    "dagster/column_schema": bronze_column_schema(pipeline, table),
                },
            )

    return hr_bronze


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
