"""Table format settings and the ``LakeCatalog`` interface that the lake variants implement."""

from abc import ABC, abstractmethod
from collections.abc import Collection, Sequence
from contextlib import AbstractContextManager
from datetime import datetime, timedelta
from typing import Literal

import duckdb
from pydantic import BaseModel, Secret
from pydantic_settings import BaseSettings, SettingsConfigDict

LakeFormat = Literal["ducklake", "iceberg"]

LAKE_ALIAS = "ducklake"
TECHNICAL_SCHEMA = "_lake"
DEFAULT_SCHEMA = "main"


class LakeSettings(BaseSettings):
    """Table format of the lake, set with ``LAKE_FORMAT``. An unknown value fails when the settings are read."""

    model_config = SettingsConfigDict(
        env_prefix="LAKE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
    )

    format: LakeFormat = "ducklake"


class TableVersion(BaseModel):
    """One committed version of a table."""

    snapshot_id: int
    snapshot_time: datetime


class DltS3Access(BaseModel):
    """S3 access that dlt uses to write data files."""

    key_id: str
    secret: Secret[str]
    endpoint_url: str
    region: str


class DltLakeStorage(BaseModel):
    """Where dlt writes data files: a path or bucket URL, with S3 access for a bucket."""

    bucket_url: str
    s3: DltS3Access | None = None


class DltLakeTarget(BaseModel):
    """What a dlt destination needs to write into the lake.

    ``kind`` names the dlt destination: ``ducklake`` or ``filesystem``.
    ``attach_statements`` is the SQL that attaches the catalog on each connection that dlt opens.
    """

    kind: Literal["ducklake", "filesystem"]
    catalog_url: Secret[str]
    attach_statements: list[Secret[str]] = []
    storage: DltLakeStorage
    extension_directory: str | None = None


def table_ref(asset_key_path: list[str]) -> str:
    """Derive a fully-qualified table reference from an asset key path.

    The single naming convention every lake consumer (the IO manager, the
    OpenLineage bridge) must share:

    - ``["orders"]``              -> ``ducklake.main.orders``
    - ``["raw", "orders"]``       -> ``ducklake.raw.orders``
    - ``["raw", "eu", "orders"]`` -> ``ducklake.raw.eu_orders``

    Args:
        asset_key_path: Asset key path segments, e.g. ``["raw", "orders"]``.

    Returns:
        Fully-qualified reference like ``ducklake.raw.orders``.
    """
    if len(asset_key_path) == 1:
        schema, table = DEFAULT_SCHEMA, asset_key_path[0]
    else:
        schema = asset_key_path[0]
        table = "_".join(asset_key_path[1:])
    return f"{LAKE_ALIAS}.{schema}.{table}"


def lineage_namespace(fmt: LakeFormat) -> str:
    """Return the lineage namespace of ``fmt``: ``ducklake`` or ``iceberg``."""
    return fmt


class LakeLockedError(RuntimeError):
    """The file lock of the catalog is held by another session."""


class KnownFileError(RuntimeError):
    """A file that would be deleted as an orphan has a name that the catalog knows."""


class ForeignFileError(RuntimeError):
    """A file that would be deleted as an orphan can belong to another catalog."""


class LakeCatalog(ABC):
    """Base class for lake table formats.

    A variant knows how to attach its catalog to a DuckDB connection and how to
    create, replace and version tables in it.
    """

    @property
    @abstractmethod
    def format(self) -> LakeFormat:
        """The table format this catalog implements."""

    @property
    @abstractmethod
    def lineage_namespace(self) -> str:
        """The lineage namespace of this format."""

    @abstractmethod
    def attach(self, conn: duckdb.DuckDBPyConnection, *, writer: bool) -> None:
        """Attach the catalog to ``conn`` under ``LAKE_ALIAS``.

        Args:
            conn: An open DuckDB connection.
            writer: Whether to also run the writer setup of the format, such as applying its tuning options.
                It does not restrict access. The credentials decide what the connection may do.
        """

    @abstractmethod
    def table_versions(
        self, conn: duckdb.DuckDBPyConnection, schema: str, table: str, limit: int
    ) -> list[TableVersion]:
        """Return up to ``limit`` versions of a table, newest first, since the last creation of ``schema``.

        Args:
            conn: A connection with the catalog attached.
            schema: Schema of the table.
            table: Table name.
            limit: Maximum number of versions.
        """

    @abstractmethod
    def ensure_schema(self, conn: duckdb.DuckDBPyConnection, schema: str) -> None:
        """Create ``schema`` if it is missing. A step that loses the race to create it goes on.

        Args:
            conn: A connection with the catalog attached.
            schema: Schema name.
        """

    @abstractmethod
    def replace_table(self, conn: duckdb.DuckDBPyConnection, ref: str, source: str) -> None:
        """Create or replace the table ``ref`` with the rows of ``source``.

        Args:
            conn: A connection with the catalog attached.
            ref: Fully-qualified table reference from ``table_ref``.
            source: Name of a registered view that holds the rows.
        """

    @abstractmethod
    def drop_schemas(self, conn: duckdb.DuckDBPyConnection, schemas: Sequence[str]) -> None:
        """Drop ``schemas`` with everything in them.

        Args:
            conn: A connection with the catalog attached.
            schemas: Schema names.
        """

    @abstractmethod
    def merge_small_files(self, conn: duckdb.DuckDBPyConnection) -> int:
        """Merge small data files of each table into larger ones.

        Args:
            conn: A writer connection with the catalog attached.

        Returns:
            The number of files that were merged.
        """

    @abstractmethod
    def expire_snapshots(self, conn: duckdb.DuckDBPyConnection, older_than: datetime, keep: Collection[int]) -> int:
        """Expire the snapshots from before ``older_than``. The newest snapshot and ``keep`` stay.

        Args:
            conn: A writer connection with the catalog attached.
            older_than: Time zone aware limit.
            keep: Snapshot ids that stay.

        Returns:
            The number of expired snapshots.
        """

    @abstractmethod
    def file_lock(self, timeout: timedelta) -> AbstractContextManager[None]:
        """Hold the file lock of the catalog, which file deletions and backups share.

        Args:
            timeout: How long to wait for the lock.

        Raises:
            LakeLockedError: If the lock is still held after ``timeout``.
            psycopg2.OperationalError: If the catalog database cannot be reached,
                or the session of the lock is lost when the block ends without error.
        """

    @abstractmethod
    def delete_old_files(self, conn: duckdb.DuckDBPyConnection, older_than: datetime, lock_timeout: timedelta) -> int:
        """Delete the files that the catalog scheduled for deletion before ``older_than``, under ``file_lock``.

        Args:
            conn: A writer connection with the catalog attached.
            older_than: Time zone aware limit.
            lock_timeout: How long to wait for the file lock.

        Returns:
            The number of deleted files.

        Raises:
            LakeLockedError: If the lock is still held after ``lock_timeout``.
        """

    @abstractmethod
    def delete_orphaned_files(
        self, conn: duckdb.DuckDBPyConnection, older_than: datetime, lock_timeout: timedelta
    ) -> int:
        """Delete the files unknown to the catalog that changed before ``older_than``, under ``file_lock``.

        Args:
            conn: A writer connection with the catalog attached.
            older_than: Time zone aware limit.
            lock_timeout: How long to wait for the file lock.

        Returns:
            The number of deleted files.

        Raises:
            LakeLockedError: If the lock is still held after ``lock_timeout``.
            KnownFileError: If a candidate has the name of a file in the catalog. No file is deleted.
            ForeignFileError: If a candidate is older than the catalog, or the catalog has no creation time.
                No file is deleted.
        """

    @abstractmethod
    def dlt_credentials(self) -> DltLakeTarget:
        """Return what a dlt destination needs to write into this lake."""

    @abstractmethod
    def initialize(self) -> None:
        """Run the setup step that prepares the catalog."""

    def connect(self, *, writer: bool = False) -> duckdb.DuckDBPyConnection:
        """Open a DuckDB connection with the catalog attached.

        Args:
            writer: Whether to also run the writer setup of the format, such as applying its tuning options.
                It does not restrict access. The credentials decide what the connection may do.

        Returns:
            A connection with the catalog attached.
        """
        conn = duckdb.connect()
        self.attach(conn, writer=writer)
        return conn


def get_lake_catalog(settings: LakeSettings) -> LakeCatalog:
    """Build the catalog that ``settings.format`` selects.

    Args:
        settings: Lake settings with the table format.

    Raises:
        NotImplementedError: Until the catalog of the selected format exists.
    """
    if settings.format == "iceberg":
        msg = "LAKE_FORMAT=iceberg needs IcebergCatalog, see #382"
        raise NotImplementedError(msg)
    # A local import, because srdp.io.ducklake imports this module.
    from srdp.io.ducklake import ducklake_catalog_from_env  # noqa: PLC0415

    return ducklake_catalog_from_env()
