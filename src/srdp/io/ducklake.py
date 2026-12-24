"""DuckLake catalog settings, connection management, and Dagster IO manager."""

import logging
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import duckdb
from dagster import InitResourceContext, io_manager
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.extensions import load_extension
from srdp.io.io_manager import LakeIOManager
from srdp.io.lake import (
    LAKE_ALIAS,
    DltLakeStorage,
    DltLakeTarget,
    DltS3Access,
    LakeCatalog,
    LakeFormat,
    TableVersion,
)
from srdp.io.storage import (
    S3StorageBackend,
    S3StorageSettings,
    StorageBackend,
    get_storage_backend,
    sql_string,
)

logger = logging.getLogger("srdp.io.ducklake")

_SCHEMA_RACE_ERROR = "another transaction has created a schema with this name already"
PG_POOL_MAX_CONNECTIONS = 64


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

    target_file_size: int | None = None
    parquet_compression: str | None = None
    per_thread_output: bool | None = None

    @property
    def pg_connection_string(self) -> str:
        """Build the libpq connection string for DuckLake metadata.

        Returns:
            A space-separated libpq keyword/value connection string, each value quoted.
        """
        fields = {
            "host": self.pg_host,
            "port": str(self.pg_port),
            "dbname": self.pg_db,
            "user": self.pg_user,
            "password": self.pg_password,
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
    tuning: list[tuple[str, int | str | bool]] = []
    if settings.target_file_size is not None:
        tuning.append(("target_file_size", settings.target_file_size))
    if settings.parquet_compression is not None:
        tuning.append(("parquet_compression", settings.parquet_compression))
    if settings.per_thread_output is not None:
        tuning.append(("per_thread_output", settings.per_thread_output))

    for option, value in tuning:
        if isinstance(value, str):
            sql_value = f"'{value}'"
        elif isinstance(value, bool):
            sql_value = str(value).lower()
        else:
            sql_value = str(value)
        conn.execute(f"CALL ducklake_set_option('ducklake', '{option}', {sql_value})")
        logger.info("DuckLake option %s = %s", option, value)


class _CatalogPath(StorageBackend):
    """The data path of a catalog, without opening the storage. It serves ``initialize_catalog`` only."""

    def __init__(self, base_path: str) -> None:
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
    _attach_with_retry(conn, _attach_sql(settings, backend), secret=settings.pg_password)
    logger.info("Attached DuckLake catalog (db=%s, data_path=%s).", settings.pg_db, backend.get_base_path())


def _prepare_connection(
    conn: duckdb.DuckDBPyConnection, settings: DuckLakeSettings, backend: StorageBackend
) -> duckdb.DuckDBPyConnection:
    """Load the DuckLake extension and let ``backend`` configure its storage access."""
    _configure_extension_directory(conn, settings)
    load_extension(conn, "ducklake")
    conn.execute(f"SET pg_pool_max_connections = {PG_POOL_MAX_CONNECTIONS}")
    backend.configure_duckdb(conn)
    return conn


def _configure_extension_directory(conn: duckdb.DuckDBPyConnection, settings: DuckLakeSettings) -> None:
    """Point ``conn`` at the extensions baked into the image and stop it from downloading others."""
    if settings.extension_directory is None:
        return
    conn.execute(f"SET extension_directory = {sql_string(settings.extension_directory)}")
    conn.execute("SET autoinstall_known_extensions = false")


def _attach_with_retry(conn: duckdb.DuckDBPyConnection, attach_query: str, secret: str | None = None) -> None:
    """Run ``attach_query`` on ``conn``, retrying when another process is initializing the same catalog.

    The first ``ATTACH`` of a new catalog creates its metadata tables, so two
    processes doing that at once make one of them fail with "already exists".
    The catalog is usable by then, so the loser retries on the same connection.

    DuckDB repeats the connection string in its error, so ``secret`` is masked there.

    Raises:
        duckdb.Error: If the attach fails for another reason, or still races on the last attempt.
    """
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        try:
            conn.execute(attach_query)
        except duckdb.Error as exc:
            if "already exists" not in str(exc) or attempt == max_attempts:
                if not secret:
                    raise
                message = str(exc).replace(_libpq_value(secret), "'***'").replace(secret, "***")
                raise type(exc)(message) from None
            logger.warning("DuckLake catalog init race (attempt %d), retrying...", attempt)
            time.sleep(1)
        else:
            return


def _attach_sql(settings: DuckLakeSettings, backend: StorageBackend) -> str:
    """Build the ``ATTACH`` statement for the DuckLake catalog on ``backend``."""
    catalog = sql_string(f"ducklake:postgres:{settings.pg_connection_string}")
    data_path = sql_string(backend.get_base_path())
    read_only = ", READ_ONLY" if settings.read_only else ""
    return f"ATTACH {catalog} AS {LAKE_ALIAS} (DATA_PATH {data_path}, OVERRIDE_DATA_PATH TRUE{read_only})"


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------

_VERSIONS_SQL = """
SELECT snapshot_id, snapshot_time FROM ducklake_snapshots('ducklake')
WHERE list_contains(changes['tables_created'], ?)
  AND snapshot_id >= (
    SELECT coalesce(max(snapshot_id), 0) FROM ducklake_snapshots('ducklake')
    WHERE list_contains(changes['schemas_created'], ?)
  )
ORDER BY snapshot_id DESC LIMIT ?
"""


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

    def attach(self, conn: duckdb.DuckDBPyConnection, *, writer: bool = True) -> None:
        """Configure storage and attach the catalog. A writer also applies the tuning options.

        Args:
            conn: An open DuckDB connection.
            writer: Whether to apply the tuning options, which only the writer role may write.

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

    def dlt_credentials(self) -> DltLakeTarget:
        """Return the Postgres catalog URL, the data location and the extension directory for dlt.

        The catalog URL carries the percent-encoded user and password.
        """
        settings = self._settings
        user = quote(settings.pg_user, safe="")
        password = quote(settings.pg_password, safe="")
        catalog_url = f"postgresql://{user}:{password}@{settings.pg_host}:{settings.pg_port}/{settings.pg_db}"
        return DltLakeTarget(
            kind="ducklake",
            catalog_url=catalog_url,
            storage=_dlt_storage(self._storage),
            extension_directory=settings.extension_directory,
        )

    def initialize(self) -> None:
        """Create the catalog's metadata tables in PostgreSQL, if they do not exist yet.

        A read-only role cannot create these tables, so setup runs this once as the writer role.
        The catalog keeps the data path it is created with, so the settings must name the writer's storage.

        Raises:
            duckdb.Error: If the attach fails, for example when the role cannot create tables.
        """
        settings = self._settings
        conn = duckdb.connect()
        try:
            _configure_extension_directory(conn, settings)
            load_extension(conn, "ducklake")
            backend = _CatalogPath(catalog_data_path(settings))
            backend.configure_duckdb(conn)
            _attach_with_retry(conn, _attach_sql(settings, backend), secret=settings.pg_password)
        finally:
            conn.close()
        logger.info("DuckLake catalog '%s' is initialized.", settings.pg_db)


def _dlt_storage(storage: StorageBackend) -> DltLakeStorage:
    """Describe ``storage`` for dlt: the bucket URL and key for S3, the path otherwise."""
    if not isinstance(storage, S3StorageBackend):
        return DltLakeStorage(bucket_url=storage.get_base_path())
    s3 = storage.settings
    scheme = "https" if s3.use_ssl else "http"
    return DltLakeStorage(
        bucket_url=f"s3://{s3.bucket}/{s3.prefix}".rstrip("/"),
        s3=DltS3Access(
            key_id=s3.key_id,
            secret=s3.secret,
            endpoint_url=f"{scheme}://{s3.endpoint}",
            region=s3.region,
        ),
    )


def ducklake_catalog_from_env() -> DuckLakeCatalog:
    """Build a ``DuckLakeCatalog`` from the ``DUCKLAKE_*`` environment.

    Raises:
        pydantic.ValidationError: If a setting is missing, or S3 is selected and its settings are incomplete.
    """
    settings = DuckLakeSettings()
    return DuckLakeCatalog(settings, storage_backend_from_env(settings))


# ---------------------------------------------------------------------------
# Wrappers for callers that have not moved to the interface yet
# ---------------------------------------------------------------------------


def create_connection(
    settings: DuckLakeSettings,
    backend: StorageBackend | None = None,
) -> duckdb.DuckDBPyConnection:
    """Create a DuckDB connection with the DuckLake catalog attached, without tuning options.

    Args:
        settings: DuckLake settings with PostgreSQL connection details.
        backend: Storage backend to use. Resolved from ``settings`` if not provided.

    Returns:
        A ready-to-use DuckDB connection with the ``ducklake`` catalog attached.

    Raises:
        duckdb.Error: If the catalog cannot be attached after all retries.
    """
    if backend is None:
        backend = storage_backend_from_env(settings)
    return DuckLakeCatalog(settings, backend).connect(writer=False)


def setup_ducklake(settings: DuckLakeSettings | None = None) -> duckdb.DuckDBPyConnection:
    """Open a read-capable DuckDB connection with the DuckLake catalog attached.

    Args:
        settings: Loaded from environment variables if not provided.

    Returns:
        A ready-to-use DuckDB connection with the ``ducklake`` catalog attached.
    """
    if settings is None:
        settings = DuckLakeSettings()
    return create_connection(settings, storage_backend_from_env(settings))


def attach_catalog(conn: duckdb.DuckDBPyConnection, settings: DuckLakeSettings) -> None:
    """Attach the DuckLake catalog to ``conn`` and apply the tuning options, for a writer.

    Args:
        conn: An open DuckDB connection.
        settings: DuckLake settings with the catalog and storage details.

    Raises:
        duckdb.Error: If the catalog cannot be attached after all retries.
    """
    DuckLakeCatalog(settings, storage_backend_from_env(settings)).attach(conn, writer=True)


def initialize_catalog(settings: DuckLakeSettings) -> None:
    """Create the catalog's metadata tables in PostgreSQL, if they do not exist yet.

    Args:
        settings: DuckLake settings whose ``pg_*`` fields name the writer role.

    Raises:
        duckdb.Error: If the attach fails, for example when the role cannot create tables.
    """
    DuckLakeCatalog(settings, _CatalogPath(catalog_data_path(settings))).initialize()


class DuckLakeIOManager(LakeIOManager):
    """``LakeIOManager`` on a DuckLake catalog that is read from the environment."""

    def __init__(self, conn: duckdb.DuckDBPyConnection) -> None:
        """Wrap an already-connected DuckDB connection with the ``ducklake`` catalog attached."""
        super().__init__(ducklake_catalog_from_env(), conn)


@io_manager
def ducklake_io_manager(_init_context: InitResourceContext) -> LakeIOManager:
    """Dagster IO manager factory for DuckLake, configured from ``DUCKLAKE_*`` environment variables."""
    catalog = ducklake_catalog_from_env()
    return LakeIOManager(catalog, catalog.connect(writer=True))
