"""DuckLake catalog settings, connection management and the ``DuckLakeCatalog`` lake variant."""

import logging
import time
from collections.abc import Collection, Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import quote

import duckdb
import psycopg2
from psycopg2 import errors
from pydantic import Field, ValidationError, ValidatorFunctionWrapHandler, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.extensions import configure_extension_directory, load_extension
from srdp.io.lake import (
    DEFAULT_SCHEMA,
    LAKE_ALIAS,
    DltDuckLakeTarget,
    DltLakeStorage,
    ForeignFileError,
    KnownFileError,
    LakeCatalog,
    LakeFormat,
    LakeLockedError,
    TableVersion,
    dlt_s3_access,
)
from srdp.io.storage import (
    S3StorageBackend,
    S3StorageSettings,
    StorageBackend,
    get_storage_backend,
    sql_identifier,
    sql_string,
)

logger = logging.getLogger("srdp.io.ducklake")

_CATALOG_SECRET = "ducklake_catalog"  # noqa: S105  # the name of a DuckDB secret
_SCHEMA_RACE_ERROR = "another transaction has created a schema with this name already"
PG_POOL_MAX_CONNECTIONS = 64
_DLT_STATE_COLUMNS = {"_dlt_pipeline_state": "pipeline_name", "_dlt_version": "schema_name"}
MAX_TARGET_FILE_SIZE = 2**53  # DuckDB rounds a larger number of bytes
FILE_LOCK_KEY = 450_422  # the Postgres advisory lock that file deletions and backups share


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


class DuckLakeSettings(BaseSettings):
    """DuckLake catalog settings and the choice of storage backend.

    All fields can be overridden via environment variables prefixed
    with ``DUCKLAKE_`` (e.g. ``DUCKLAKE_PG_HOST``). The ``pg_*`` fields
    locate the Postgres catalog. ``storage_backend`` picks where the data
    files live: ``data_path`` for ``local``, ``S3StorageSettings`` for ``s3``.
    An empty variable counts as unset, so it falls back to the default.

    A catalog keeps the data path it was created with, and its tables point
    at files under it. Switching an existing catalog between ``local`` and
    ``s3`` leaves those tables pointing at the old location, so give the new
    backend a new catalog database (``pg_db``) instead.
    """

    model_config = SettingsConfigDict(
        env_prefix="DUCKLAKE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
        hide_input_in_errors=True,  # errors end up in logs and must not echo a password or key
    )

    pg_host: str = Field(default="localhost")
    pg_port: int = Field(default=5432)
    pg_user: str = Field(default="postgres")
    pg_password: str
    pg_db: str = Field(default="ducklake")
    read_only: bool = False

    storage_backend: Literal["local", "s3"] = "local"
    data_path: str = Field(default=".data/ducklake")

    extension_directory: str | None = None

    target_file_size: int | None = Field(default=None, ge=1, le=MAX_TARGET_FILE_SIZE, description="Size in bytes.")
    parquet_compression: str | None = None
    per_thread_output: bool | None = None

    @field_validator("target_file_size", mode="wrap")
    @classmethod
    def _name_invalid_size(cls, value: object, handler: ValidatorFunctionWrapHandler) -> int | None:
        """Repeat an invalid size in the error, because ``hide_input_in_errors`` leaves it out."""
        try:
            return handler(value)
        except ValidationError as err:
            msg = f"takes a whole number of bytes from 1 to {MAX_TARGET_FILE_SIZE}, got {value!r}"
            raise ValueError(msg) from err

    @property
    def pg_connection_string(self) -> str:
        """Build the libpq connection string for DuckLake metadata, without the password.

        DuckDB repeats this string in its errors. ``_create_catalog_secret`` supplies the password.

        Returns:
            A space-separated libpq keyword/value connection string, each value quoted.
        """
        fields = {
            "host": self.pg_host,
            "port": str(self.pg_port),
            "dbname": self.pg_db,
            "user": self.pg_user,
        }
        return " ".join(f"{key}={_libpq_value(value)}" for key, value in fields.items())


def storage_backend_from_env(settings: DuckLakeSettings) -> StorageBackend:
    """Build the storage backend that ``settings.storage_backend`` selects.

    For ``s3`` this reads ``S3StorageSettings`` from the ``DUCKLAKE_S3_*``
    environment, so a missing or empty S3 setting fails here, at startup.

    Raises:
        pydantic.ValidationError: If ``s3`` is selected and its settings are incomplete.
    """
    s3 = S3StorageSettings() if settings.storage_backend == "s3" else None
    return get_storage_backend(settings.storage_backend, settings.data_path, s3)


def _libpq_value(value: str) -> str:
    """Quote ``value`` for a libpq keyword/value string, escaping backslashes and quotes."""
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------


def _apply_tuning_options(conn: duckdb.DuckDBPyConnection, settings: DuckLakeSettings) -> None:
    """Write the ``DUCKLAKE_*`` tuning options into the catalog. Only the writer role may do this."""
    tuning: list[tuple[str, str | bool]] = []
    if settings.target_file_size is not None:
        tuning.append(("target_file_size", f"{settings.target_file_size}B"))  # DuckDB refuses a size without a unit
    if settings.parquet_compression is not None:
        tuning.append(("parquet_compression", settings.parquet_compression))
    if settings.per_thread_output is not None:
        tuning.append(("per_thread_output", settings.per_thread_output))

    for option, value in tuning:
        sql_value = f"'{value}'" if isinstance(value, str) else str(value).lower()
        conn.execute(f"CALL ducklake_set_option('{LAKE_ALIAS}', '{option}', {sql_value})")
        logger.info("DuckLake option %s = %s", option, value)


class CatalogPath(StorageBackend):
    """The data path of a catalog as a storage backend that needs no storage key."""

    def __init__(self, base_path: str) -> None:
        """Store the data path."""
        self._base_path = base_path

    def get_base_path(self) -> str:
        """Return the data path of the catalog."""
        return self._base_path

    def configure_duckdb(self, conn: duckdb.DuckDBPyConnection) -> None:
        """Load ``httpfs`` for an S3 path, because DuckLake checks the path scheme at ``ATTACH``.

        ``ATTACH`` reads no data files, so no S3 key is needed.
        """
        if self._base_path.startswith("s3://"):
            load_extension(conn, "httpfs")


def catalog_data_path(settings: DuckLakeSettings) -> str:
    """Return the data path that ``settings`` select, without creating a directory or needing an S3 key."""
    if settings.storage_backend == "s3":
        # Only the bucket and prefix make the path, so the key is a placeholder.
        unused = "unused"
        return S3StorageBackend(S3StorageSettings(key_id=unused, secret=unused)).get_base_path()
    return str(Path(settings.data_path).resolve())


def _attach(conn: duckdb.DuckDBPyConnection, settings: DuckLakeSettings, backend: StorageBackend) -> None:
    """Configure ``backend`` on ``conn`` and attach the catalog with the init-race retry."""
    _prepare_connection(conn, settings, backend)
    _create_catalog_secret(conn, settings)
    _attach_with_retry(conn, _attach_sql(settings, backend))
    logger.info("Attached DuckLake catalog (db=%s, data_path=%s).", settings.pg_db, backend.get_base_path())


def _prepare_connection(
    conn: duckdb.DuckDBPyConnection, settings: DuckLakeSettings, backend: StorageBackend
) -> duckdb.DuckDBPyConnection:
    """Load the DuckLake extension and let ``backend`` configure its storage access."""
    configure_extension_directory(conn, settings.extension_directory)
    load_extension(conn, "ducklake")
    conn.execute(f"SET pg_pool_max_connections = {PG_POOL_MAX_CONNECTIONS}")
    backend.configure_duckdb(conn)
    return conn


def _create_catalog_secret(conn: duckdb.DuckDBPyConnection, settings: DuckLakeSettings) -> None:
    """Hold the Postgres password in a temporary DuckDB secret, which DuckDB redacts and never writes to disk."""
    load_extension(conn, "postgres")
    conn.execute(_catalog_secret_sql(settings))


def _catalog_secret_sql(settings: DuckLakeSettings) -> str:
    """Build the statement that creates the temporary secret with the Postgres password."""
    return (
        f"CREATE OR REPLACE TEMPORARY SECRET {_CATALOG_SECRET} "
        f"(TYPE postgres, PASSWORD {sql_string(settings.pg_password)})"
    )


def _attach_with_retry(conn: duckdb.DuckDBPyConnection, attach_query: str) -> None:
    """Run ``attach_query`` on ``conn``, retrying when another process is initializing the same catalog.

    The first ``ATTACH`` of a new catalog creates its metadata tables, so two
    processes doing that at once make one of them fail with "already exists".
    The catalog is usable by then, so the loser retries on the same connection.

    Raises:
        duckdb.Error: If the attach fails for another reason, or still races on the last attempt.
    """
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        try:
            conn.execute(attach_query)
        except duckdb.Error as exc:
            if "already exists" not in str(exc) or attempt == max_attempts:
                raise
            logger.warning("DuckLake catalog init race (attempt %d), retrying...", attempt)
            time.sleep(1)
        else:
            return


def _attach_sql(settings: DuckLakeSettings, backend: StorageBackend) -> str:
    """Build the ``ATTACH`` statement for the DuckLake catalog on ``backend``."""
    catalog = sql_string(f"ducklake:postgres:{settings.pg_connection_string}")
    data_path = sql_string(backend.get_base_path())
    read_only = ", READ_ONLY" if settings.read_only else ""
    return (
        f"ATTACH {catalog} AS {LAKE_ALIAS} "
        f"(DATA_PATH {data_path}, OVERRIDE_DATA_PATH TRUE, META_SECRET '{_CATALOG_SECRET}'{read_only})"
    )


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------

_VERSIONS_SQL = f"""
SELECT snapshot_id, snapshot_time FROM ducklake_snapshots('{LAKE_ALIAS}')
WHERE list_contains(changes['tables_created'], ?)
  AND snapshot_id >= (
    SELECT coalesce(max(snapshot_id), 0) FROM ducklake_snapshots('{LAKE_ALIAS}')
    WHERE list_contains(changes['schemas_created'], ?)
  )
ORDER BY snapshot_id DESC LIMIT ?
"""  # noqa: S608

_EXPIRABLE_SQL = f"""
SELECT snapshot_id FROM ducklake_snapshots('{LAKE_ALIAS}')
WHERE snapshot_time < ?
  AND snapshot_id < (SELECT max(snapshot_id) FROM ducklake_snapshots('{LAKE_ALIAS}'))
  AND NOT list_contains(?::BIGINT[], snapshot_id)
"""  # noqa: S608


_CATALOG_FILES_SQL = f"""
SELECT path FROM __ducklake_metadata_{LAKE_ALIAS}.ducklake_data_file
UNION ALL
SELECT path FROM __ducklake_metadata_{LAKE_ALIAS}.ducklake_delete_file
"""  # noqa: S608

# The creation time of a catalog is in the uuid of its first schema `main`, when that is a UUIDv7.
_CATALOG_CREATED_SQL = f"""
SELECT schema_uuid, CASE WHEN uuid_extract_version(schema_uuid) = 7 THEN uuid_extract_timestamp(schema_uuid) END
FROM __ducklake_metadata_{LAKE_ALIAS}.ducklake_schema
WHERE schema_name = '{DEFAULT_SCHEMA}'
ORDER BY begin_snapshot LIMIT 1
"""  # noqa: S608

_ORPHANS_SQL = f"CALL ducklake_delete_orphaned_files('{LAKE_ALIAS}', older_than => ?, dry_run => true)"


def _delete_old_files(conn: duckdb.DuckDBPyConnection, older_than: datetime) -> int:
    """Delete the files scheduled for deletion before ``older_than`` and return their number."""
    sql = f"CALL ducklake_cleanup_old_files('{LAKE_ALIAS}', older_than => ?)"
    return len(conn.execute(sql, [older_than]).fetchall())


def _delete_orphaned_files(conn: duckdb.DuckDBPyConnection, older_than: datetime) -> int:
    """Delete the orphaned files from before ``older_than``, after a check of their names and their age.

    Raises:
        KnownFileError: If a candidate has the name of a file in the catalog.
        ForeignFileError: If a candidate is older than the catalog, or the catalog has no creation time.
    """
    known = _orphans(conn, older_than) & _file_names(conn.execute(_CATALOG_FILES_SQL))
    if known:
        msg = f"{len(known)} orphan candidates have a name that the catalog knows, such as {min(known)}"
        raise KnownFileError(msg)
    created = _catalog_created(conn)
    foreign = _orphans(conn, min(older_than, created))
    if foreign:
        msg = (
            f"{len(foreign)} orphan candidates, such as {min(foreign)}, "
            f"are older than the catalog, created at {created.astimezone(UTC).isoformat()}"
        )
        raise ForeignFileError(msg)
    sql = f"CALL ducklake_delete_orphaned_files('{LAKE_ALIAS}', older_than => ?)"
    return len(conn.execute(sql, [older_than]).fetchall())


def _orphans(conn: duckdb.DuckDBPyConnection, older_than: datetime) -> set[str]:
    """Return the names of the files from before ``older_than`` that the catalog does not know."""
    return _file_names(conn.execute(_ORPHANS_SQL, [older_than]))


def _file_names(result: duckdb.DuckDBPyConnection) -> set[str]:
    """Return the file names of the paths in the first column of ``result``."""
    return {PurePosixPath(row[0]).name for row in result.fetchall()}


def _catalog_created(conn: duckdb.DuckDBPyConnection) -> datetime:
    """Return the creation time of the catalog.

    Raises:
        ForeignFileError: If the uuid of the schema ``main`` is missing or not version 7.
    """
    schema_uuid, created = conn.execute(_CATALOG_CREATED_SQL).fetchone() or (None, None)
    if created is None:
        msg = f"the catalog has no creation time: the uuid of schema {DEFAULT_SCHEMA} is {schema_uuid}, not version 7"
        raise ForeignFileError(msg)
    return created


class DuckLakeCatalog(LakeCatalog):
    """The DuckLake table format: a Postgres catalog with data files on ``storage``.

    Args:
        settings: DuckLake settings with the Postgres connection details.
        storage: Storage backend that holds the data files.
    """

    def __init__(self, settings: DuckLakeSettings, storage: StorageBackend) -> None:
        """Store the settings and the storage backend."""
        self._settings = settings
        self._storage = storage

    @property
    def format(self) -> LakeFormat:
        """The table format: ``ducklake``."""
        return "ducklake"

    @property
    def lineage_namespace(self) -> str:
        """The lineage namespace: ``ducklake``."""
        return "ducklake"

    @property
    def has_maintenance(self) -> bool:
        """The maintenance methods work on DuckLake."""
        return True

    def attach(self, conn: duckdb.DuckDBPyConnection, *, writer: bool) -> None:
        """Configure storage and attach the catalog. A writer also applies the tuning options.

        Args:
            conn: An open DuckDB connection.
            writer: Whether to apply the tuning options, which only the writer role may write.
                It does not restrict access. The Postgres role, the S3 key and ``DUCKLAKE_READ_ONLY`` decide that.

        Raises:
            duckdb.Error: If the catalog cannot be attached after all retries.
        """
        _attach(conn, self._settings, self._storage)
        if writer:
            _apply_tuning_options(conn, self._settings)

    def table_versions(
        self, conn: duckdb.DuckDBPyConnection, schema: str, table: str, limit: int
    ) -> list[TableVersion]:
        """Return up to ``limit`` snapshots that created ``table``, newest first, since the last creation of ``schema``.

        Args:
            conn: A connection with the catalog attached.
            schema: Schema of the table.
            table: Table name.
            limit: Maximum number of versions.

        Returns:
            The versions, newest first.
        """
        frame = conn.sql(_VERSIONS_SQL, params=[f"{schema}.{table}", schema, limit]).pl()
        return [TableVersion(**row) for row in frame.iter_rows(named=True)]

    def ensure_schema(self, conn: duckdb.DuckDBPyConnection, schema: str) -> None:
        """Create ``schema`` if it does not exist. A step that loses the race to create it goes on.

        Args:
            conn: A connection with the catalog attached.
            schema: Schema name.

        Raises:
            duckdb.TransactionException: The commit failed on another conflict.
        """
        try:
            conn.execute(f"CREATE SCHEMA IF NOT EXISTS {LAKE_ALIAS}.{schema}")
        except duckdb.TransactionException as err:
            if _SCHEMA_RACE_ERROR not in str(err):
                raise
            logger.info("Another step created schema %s first.", schema)

    def replace_table(self, conn: duckdb.DuckDBPyConnection, ref: str, source: str) -> None:
        """Create or replace the table ``ref`` with the rows of ``source``.

        Args:
            conn: A connection with the catalog attached.
            ref: Fully-qualified table reference.
            source: Name of a registered view that holds the rows.
        """
        conn.execute(f"CREATE OR REPLACE TABLE {ref} AS SELECT * FROM {source}")  # noqa: S608

    def drop_schemas(self, conn: duckdb.DuckDBPyConnection, schemas: Sequence[str]) -> None:
        """Drop ``schemas`` with their tables, if they exist.

        Args:
            conn: A connection with the catalog attached.
            schemas: Schema names. They come from code, never from input.
        """
        for schema in schemas:
            conn.execute(f"DROP SCHEMA IF EXISTS {LAKE_ALIAS}.{schema} CASCADE")

    def drop_dlt_tables(
        self, conn: duckdb.DuckDBPyConnection, schema: str, tables: Sequence[str], pipeline_name: str
    ) -> None:
        """Drop ``tables``, and delete the rows of the pipeline from the state and version tables of dlt.

        Args:
            conn: A connection with the catalog attached.
            schema: Schema that the pipeline writes to.
            tables: Names of the tables that the pipeline wrote. A table that does not exist is skipped.
            pipeline_name: Name of the pipeline, which is also the name of its dlt schema.

        Raises:
            duckdb.Error: If a table cannot be dropped or cleared.
        """
        schema_ref = f"{LAKE_ALIAS}.{sql_identifier(schema)}"
        for table in tables:
            conn.execute(f"DROP TABLE IF EXISTS {schema_ref}.{sql_identifier(table)}")
        query = "SELECT table_name FROM duckdb_tables() WHERE database_name = ? AND schema_name = ?"
        existing = {name for (name,) in conn.execute(query, [LAKE_ALIAS, schema]).fetchall()}
        for table, column in _DLT_STATE_COLUMNS.items():
            if table in existing:
                conn.execute(f"DELETE FROM {schema_ref}.{table} WHERE {column} = ?", [pipeline_name])  # noqa: S608

    def merge_small_files(self, conn: duckdb.DuckDBPyConnection) -> int:
        """Merge adjacent data files of each table into larger ones.

        Args:
            conn: A writer connection with the catalog attached.

        Returns:
            The number of files that were merged.
        """
        rows = conn.execute(f"CALL ducklake_merge_adjacent_files('{LAKE_ALIAS}')").fetchall()
        return sum(files_processed for _schema, _table, files_processed, _files_created in rows)

    def expire_snapshots(self, conn: duckdb.DuckDBPyConnection, older_than: datetime, keep: Collection[int]) -> int:
        """Expire the snapshots from before ``older_than``. The newest snapshot and ``keep`` stay.

        Args:
            conn: A writer connection with the catalog attached.
            older_than: Time zone aware limit.
            keep: Snapshot ids that stay.

        Returns:
            The number of expired snapshots.
        """
        versions = [row[0] for row in conn.execute(_EXPIRABLE_SQL, [older_than, list(keep)]).fetchall()]
        if not versions:
            return 0
        sql = f"CALL ducklake_expire_snapshots('{LAKE_ALIAS}', versions => ?)"
        return len(conn.execute(sql, [versions]).fetchall())

    @contextmanager
    def file_lock(self, timeout: timedelta) -> Generator[None]:
        """Hold a Postgres advisory lock in the catalog database, on a session of its own.

        Args:
            timeout: How long to wait for the lock, at least one millisecond.

        Raises:
            LakeLockedError: If the lock is still held after ``timeout``.
            psycopg2.OperationalError: If the catalog database cannot be reached,
                or the session of the lock is lost when the block ends without error.
        """
        settings = self._settings
        connection = psycopg2.connect(
            host=settings.pg_host,
            port=settings.pg_port,
            user=settings.pg_user,
            password=settings.pg_password,
            dbname=settings.pg_db,
            keepalives=1,
            keepalives_idle=30,
        )
        try:
            connection.autocommit = True
            with connection.cursor() as cursor:
                # Postgres reads a lock_timeout of 0 as no limit.
                cursor.execute("SET lock_timeout = %s", [max(1, timeout // timedelta(milliseconds=1))])
                try:
                    cursor.execute("SELECT pg_advisory_lock(%s)", [FILE_LOCK_KEY])
                # psycopg2.errors creates its classes at runtime.
                except errors.LockNotAvailable as err:  # ty: ignore[missing-attribute]
                    msg = f"the file lock of catalog {settings.pg_db} is still held after {timeout}"
                    raise LakeLockedError(msg) from err
            yield
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        finally:
            connection.close()

    def delete_old_files(self, conn: duckdb.DuckDBPyConnection, older_than: datetime, lock_timeout: timedelta) -> int:
        """Delete the files that expiry or a merge scheduled for deletion before ``older_than``.

        Args:
            conn: A writer connection with the catalog attached.
            older_than: Time zone aware limit.
            lock_timeout: How long to wait for the file lock.

        Returns:
            The number of deleted files.

        Raises:
            LakeLockedError: If the lock is still held after ``lock_timeout``.
        """
        with self.file_lock(lock_timeout):
            return _delete_old_files(conn, older_than)

    def delete_orphaned_files(
        self, conn: duckdb.DuckDBPyConnection, older_than: datetime, lock_timeout: timedelta
    ) -> int:
        """Delete the Parquet files under the data path that the catalog does not know.

        Args:
            conn: A writer connection with the catalog attached.
            older_than: Time zone aware limit for the modification time of a file.
            lock_timeout: How long to wait for the file lock.

        Returns:
            The number of deleted files.

        Raises:
            LakeLockedError: If the lock is still held after ``lock_timeout``.
            KnownFileError: If a candidate has the name of a file in the catalog. No file is deleted.
            ForeignFileError: If a candidate is older than the catalog, or the catalog has no creation time.
                No file is deleted.
        """
        with self.file_lock(lock_timeout):
            return _delete_orphaned_files(conn, older_than)

    def dlt_credentials(self) -> DltDuckLakeTarget:
        """Return the Postgres catalog URL, the attach statements, the data location and the extension directory.

        The catalog URL carries the percent-encoded user and no password, because DuckDB repeats it in its errors.
        The first attach statement holds the password. DuckDB repeats only the second one.
        """
        settings = self._settings
        user = quote(settings.pg_user, safe="")
        catalog_url = f"postgresql://{user}@{settings.pg_host}:{settings.pg_port}/{settings.pg_db}"
        return DltDuckLakeTarget(
            catalog_url=catalog_url,
            attach_statements=[_catalog_secret_sql(settings), _attach_sql(settings, self._storage)],
            storage=_dlt_storage(self._storage),
            extension_directory=settings.extension_directory,
        )

    def initialize(self) -> None:
        """Create the catalog's metadata tables in PostgreSQL, if they do not exist yet.

        A read-only role cannot create these tables, so setup runs this once as the writer role.
        The catalog keeps the data path it is created with, so the settings must name the writer's storage.
        The data path comes from the settings. The storage backend of this object is not used.

        Raises:
            duckdb.Error: If the attach fails, for example when the role cannot create tables.
        """
        settings = self._settings
        conn = duckdb.connect()
        try:
            configure_extension_directory(conn, settings.extension_directory)
            load_extension(conn, "ducklake")
            backend = CatalogPath(catalog_data_path(settings))
            backend.configure_duckdb(conn)
            _create_catalog_secret(conn, settings)
            _attach_with_retry(conn, _attach_sql(settings, backend))
        finally:
            conn.close()
        logger.info("DuckLake catalog '%s' is initialized.", settings.pg_db)


def _dlt_storage(storage: StorageBackend) -> DltLakeStorage:
    """Describe ``storage`` for dlt: the bucket URL and key for S3, the path otherwise."""
    if not isinstance(storage, S3StorageBackend):
        return DltLakeStorage(bucket_url=storage.get_base_path())
    return DltLakeStorage(bucket_url=storage.get_base_path().rstrip("/"), s3=dlt_s3_access(storage.settings))


def ducklake_catalog_from_env() -> DuckLakeCatalog:
    """Build a ``DuckLakeCatalog`` from the ``DUCKLAKE_*`` environment.

    Raises:
        pydantic.ValidationError: If a setting is missing, or S3 is selected and its settings are incomplete.
    """
    settings = DuckLakeSettings()
    return DuckLakeCatalog(settings, storage_backend_from_env(settings))
