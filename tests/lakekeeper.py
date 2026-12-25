"""A temporary Iceberg warehouse on the probe stack, for the tests with the marker ``lakekeeper``.

``just iceberg-probe-up`` starts the stack. ``LAKEKEEPER_TEST_URL`` gives the address of Lakekeeper, and
``LAKEKEEPER_ALLOWALL_TEST_URL`` that of the server that checks no privileges.
All other settings come from the secret file of the probe, ``SECRET_FILE``.
"""

import uuid
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass

import duckdb
from iceberg_probe_client import (
    BUCKET,
    GRANTS,
    S3_REGION,
    TOKEN_URL,
    Account,
    ProbeSettings,
    create_warehouse,
    lakekeeper_api,
    set_warehouse_grants,
    warehouse_id,
)
from pyarrow.fs import FileSelector, FileType, S3FileSystem

from srdp.io.iceberg import IcebergCatalog, IcebergSettings
from srdp.io.lake import LAKE_ALIAS
from srdp.io.storage import IcebergS3Settings

ACCOUNTS: tuple[Account, ...] = ("admin", "writer", "reader")


def missing_settings(settings: ProbeSettings) -> list[str]:
    """Return the names in the secret file that the tests need and that have no value."""
    missing = [f"ICEBERG_PROBE_CLIENTS__{name.upper()}__*" for name in ACCOUNTS if name not in settings.clients]
    return missing if settings.zitadel_project_id else ["ICEBERG_PROBE_ZITADEL_PROJECT_ID", *missing]


@dataclass(frozen=True)
class IcebergLake:
    """An empty warehouse with a catalog for the writer and one for the reader.

    Attributes:
        writer: The catalog with the login and the S3 key of the writer.
        reader: The catalog with the login and the S3 key of the reader.
        root: The bucket and key prefix of the warehouse, without a scheme.
        bucket: The bucket with the key of the writer, built apart from the code under test.
    """

    writer: IcebergCatalog
    reader: IcebergCatalog
    root: str
    bucket: S3FileSystem

    def put(self, *keys: str) -> None:
        """Write a small object to each key below the root of the warehouse."""
        for key in keys:
            with self.bucket.open_output_stream(f"{self.root}/{key}") as stream:
                stream.write(b"synthetic")

    def read(self, key: str) -> bytes:
        """Return the content of the object at a key below the root of the warehouse."""
        with self.bucket.open_input_stream(f"{self.root}/{key}") as stream:
            return stream.read()

    def keys(self, directory: str) -> list[str]:
        """Return the sorted keys of the objects below a directory of the warehouse."""
        selector = FileSelector(f"{self.root}/{directory}", recursive=True, allow_not_found=True)
        files = [info.path for info in self.bucket.get_file_info(selector) if info.type is FileType.File]
        return sorted(path.removeprefix(f"{self.root}/") for path in files)


def iceberg_settings(settings: ProbeSettings, account: Account, warehouse: str) -> IcebergSettings:
    """Return the settings that log an account in to a warehouse."""
    client = settings.clients[account]
    return IcebergSettings(
        _env_file=None,
        catalog_url=settings.catalog_url,
        warehouse=warehouse,
        client_id=client.client_id,
        client_secret=client.client_secret.get_secret_value(),
        oauth2_token_url=TOKEN_URL,
        oauth2_scope=settings.scope,
        ca_cert_file=str(settings.ca_file),
    )


def s3_settings(settings: ProbeSettings, account: Account, prefix: str) -> IcebergS3Settings:
    """Return the location of a warehouse, with the S3 key of the writer or the reader."""
    key_id, secret = (
        (settings.s3_writer_key_id, settings.s3_writer_secret)
        if account == "writer"
        else (settings.s3_reader_key_id, settings.s3_reader_secret)
    )
    return IcebergS3Settings(
        _env_file=None,
        bucket=BUCKET,
        prefix=prefix,
        endpoint=settings.s3_endpoint,
        url_style="path",
        region=S3_REGION,
        use_ssl=False,
        key_id=key_id,
        secret=secret.get_secret_value(),
    )


@contextmanager
def temporary_warehouse(settings: ProbeSettings, *, with_grants: bool = True) -> Generator[IcebergLake]:
    """Create a warehouse with its own name and key prefix, and remove it with its files afterwards.

    A server on ``allowall`` has no privileges to give, so it needs ``with_grants=False``.
    """
    name = f"test-{uuid.uuid4().hex[:12]}"
    admin = lakekeeper_api(settings, "admin")
    create_warehouse(admin, settings, name, prefix=name)
    try:
        for account, relations in GRANTS.items() if with_grants else ():
            set_warehouse_grants(admin, settings.clients[account].lakekeeper_id, relations, name)
        writer, reader = (
            IcebergCatalog(iceberg_settings(settings, account, name), s3_settings(settings, account, name))
            for account in ("writer", "reader")
        )
        bucket = probe_bucket(settings)
        yield IcebergLake(writer=writer, reader=reader, root=f"{BUCKET}/{name}", bucket=bucket)
        with writer.connect() as conn:
            drop_everything(conn)
        delete_files(bucket, name)
    finally:
        admin.call("DELETE", f"/management/v1/warehouse/{warehouse_id(admin, name)}")


def probe_bucket(settings: ProbeSettings) -> S3FileSystem:
    """Return the Garage of the probe with the key of the writer."""
    return S3FileSystem(
        access_key=settings.s3_writer_key_id,
        secret_key=settings.s3_writer_secret.get_secret_value(),
        endpoint_override=settings.s3_endpoint,
        scheme="http",
        region=S3_REGION,
    )


def delete_files(bucket: S3FileSystem, prefix: str) -> None:
    """Delete each file below a key prefix of the bucket."""
    bucket.create_dir(f"{BUCKET}/{prefix}")
    bucket.delete_dir(f"{BUCKET}/{prefix}")


def drop_everything(conn: duckdb.DuckDBPyConnection) -> None:
    """Drop each table and each schema of the attached warehouse."""
    tables = conn.execute("SELECT schema_name, table_name FROM duckdb_tables() WHERE database_name = ?", [LAKE_ALIAS])
    for schema, table in tables.fetchall():
        conn.execute(f'DROP TABLE {LAKE_ALIAS}."{schema}"."{table}"')
    schemas = conn.execute("SELECT schema_name FROM duckdb_schemas() WHERE database_name = ?", [LAKE_ALIAS])
    for (schema,) in schemas.fetchall():
        conn.execute(f'DROP SCHEMA {LAKE_ALIAS}."{schema}"')
