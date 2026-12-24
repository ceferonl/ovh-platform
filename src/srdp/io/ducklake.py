"""DuckLake catalog settings, connection management, and Dagster IO manager."""

import logging
import time
from pathlib import Path
from typing import Literal

import duckdb
import polars as pl
from dagster import (
    InitResourceContext,
    InputContext,
    IOManager,
    MetadataValue,
    OutputContext,
    TableColumn,
    TableSchema,
    io_manager,
)
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.extensions import load_extension
from srdp.io.lake import LAKE_ALIAS, table_ref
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


def _storage_backend(settings: DuckLakeSettings) -> StorageBackend:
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


def create_connection(
    settings: DuckLakeSettings,
    backend: StorageBackend | None = None,
) -> duckdb.DuckDBPyConnection:
    """Create a DuckDB connection with the DuckLake catalog attached.

    Installs and loads the DuckLake extension, applies storage-specific DuckDB
    configuration, and attaches the catalog with retry logic to handle
    concurrent init races.

    Args:
        settings: DuckLake settings with PostgreSQL connection details.
        backend: Storage backend to use. Resolved from ``settings`` if not provided.

    Returns:
        A ready-to-use DuckDB connection with the ``ducklake`` catalog attached.

    Raises:
        duckdb.Error: If the catalog cannot be attached after all retries.
    """
    if backend is None:
        backend = _storage_backend(settings)

    conn = duckdb.connect()
    _attach(conn, settings, backend)
    return conn


def setup_ducklake(
    settings: DuckLakeSettings | None = None,
) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB connection with the DuckLake catalog attached.

    The connection writes nothing to the catalog, so the read-only role can use it.
    ``srdp-setup`` creates the database and the catalog tables beforehand.

    Args:
        settings: Loaded from environment variables if not provided.

    Returns:
        A ready-to-use DuckDB connection with the ``ducklake`` catalog attached.
    """
    if settings is None:
        settings = DuckLakeSettings()
    return create_connection(settings, _storage_backend(settings))


def attach_catalog(
    conn: duckdb.DuckDBPyConnection,
    settings: DuckLakeSettings,
) -> None:
    """Configure storage, attach the DuckLake catalog and apply the tuning options, for a writer.

    For callers that own the connection, such as the dbt-duckdb plugin in
    ``srdp.io.dbt_plugin``. Code that can open its own connection uses
    ``setup_ducklake`` instead.

    Args:
        conn: An open DuckDB connection.
        settings: DuckLake settings with the catalog and storage details.

    Raises:
        duckdb.Error: If the catalog cannot be attached after all retries.
    """
    _attach(conn, settings, _storage_backend(settings))
    _apply_tuning_options(conn, settings)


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


def initialize_catalog(settings: DuckLakeSettings) -> None:
    """Create the catalog's metadata tables in PostgreSQL, if they do not exist yet.

    A read-only role cannot create these tables, so setup runs this once as the writer role.
    The catalog keeps the data path it is created with, so ``settings`` must name the writer's storage.

    Args:
        settings: DuckLake settings whose ``pg_*`` fields name the writer role.

    Raises:
        duckdb.Error: If the attach fails, for example when the role cannot create tables.
    """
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
# Dagster IO manager
# ---------------------------------------------------------------------------


class DuckLakeIOManager(IOManager):
    """Dagster IO manager that persists asset outputs as DuckLake tables.

    Asset key path segments are resolved to a fully-qualified table reference:

    - ``["orders"]``              → ``ducklake.main.orders``
    - ``["raw", "orders"]``       → ``ducklake.raw.orders``
    - ``["raw", "eu", "orders"]`` → ``ducklake.raw.eu_orders``

    Outputs are written as ``CREATE OR REPLACE TABLE``.
    Inputs are returned as ``pl.LazyFrame`` — operations are pushed down
    to DuckDB at ``.collect()`` time, enabling DuckLake file pruning.
    """

    def __init__(self, conn: duckdb.DuckDBPyConnection) -> None:
        """Wrap an already-connected DuckDB connection with the `ducklake` catalog attached."""
        self._conn = conn

    def _table_ref(self, asset_key_path: list[str]) -> str:
        return table_ref(asset_key_path)

    def _ensure_schema(self, schema: str) -> None:
        """Create the DuckLake schema if it does not already exist.

        A step that loses the race to create the schema goes on, because the schema exists then.

        Args:
            schema: Schema name to create inside the ``ducklake`` catalog.

        Raises:
            duckdb.TransactionException: The commit failed on another conflict.
        """
        try:
            self._conn.execute(f"CREATE SCHEMA IF NOT EXISTS {LAKE_ALIAS}.{schema}")
        except duckdb.TransactionException as err:
            if _SCHEMA_RACE_ERROR not in str(err):
                raise
            logger.info("Another step created schema %s first.", schema)

    def handle_output(self, context: OutputContext, obj: pl.DataFrame | pl.LazyFrame) -> None:
        """Write a Polars DataFrame or LazyFrame to a DuckLake table.

        Accepts both eager and lazy frames. When a ``pl.LazyFrame`` is provided,
        DuckDB evaluates the query plan internally, so data never fully
        materialises in Python memory.

        Attaches schema and row-count metadata to the output automatically, for
        every asset that goes through this IO manager, regardless of what the
        asset function itself returns — this is the "automatic" half of the
        platform's lineage/observability story; column lineage is the opt-in half
        (see ``srdp.lineage``), since it needs the producing expressions, which
        this method never sees, only the resulting frame.

        Args:
            context: Dagster output context containing the asset key.
            obj: The Polars DataFrame or LazyFrame to persist.
        """
        path = list(context.asset_key.path)
        ref = self._table_ref(path)
        schema = ref.split(".")[1]
        self._ensure_schema(schema)
        self._conn.register("_data", obj)
        self._conn.execute(f"CREATE OR REPLACE TABLE {ref} AS SELECT * FROM _data")  # noqa: S608
        self._conn.unregister("_data")

        described = self._conn.sql(f"DESCRIBE {ref}").fetchall()
        row_count = self._conn.sql(f"SELECT COUNT(*) FROM {ref}").fetchall()[0][0]  # noqa: S608

        column_names = [col_name for col_name, *_ in described]
        quoted = [name.replace('"', '""') for name in column_names]
        null_count_exprs = ", ".join(f'COUNT(*) FILTER (WHERE "{q}" IS NULL)' for q in quoted)
        null_counts_row = self._conn.sql(f"SELECT {null_count_exprs} FROM {ref}").fetchall()[0]  # noqa: S608
        null_counts = dict(zip(column_names, null_counts_row, strict=True))

        context.add_output_metadata(
            {
                "dagster/row_count": row_count,
                "dagster/column_schema": TableSchema(
                    columns=[TableColumn(name=col_name, type=col_type) for col_name, col_type, *_ in described],
                ),
                "null_counts": MetadataValue.json(null_counts),
            },
        )
        logger.info("Wrote %d rows to %s.", row_count, ref)

    def load_input(self, context: InputContext) -> pl.LazyFrame:
        """Load a DuckLake table as a Polars LazyFrame.

        Uses DuckDB's ``pl(lazy=True)`` to return a lazy frame with projection
        and filter pushdown support. Operations chained on the result are pushed
        down to DuckDB at ``.collect()`` time, enabling DuckLake file pruning.

        Args:
            context: Dagster input context containing the upstream asset key.

        Returns:
            A lazy view of the table. Call ``.collect()`` to materialise.
        """
        ref = self._table_ref(list(context.asset_key.path))
        result = self._conn.sql(f"SELECT * FROM {ref}").pl(lazy=True)  # noqa: S608
        logger.info("Loaded lazy frame from %s.", ref)
        return result


@io_manager
def ducklake_io_manager(_init_context: InitResourceContext) -> DuckLakeIOManager:
    """Dagster IO manager factory — sets up DuckLake and returns the IO manager.

    Reads configuration from ``DUCKLAKE_*`` environment variables.

    Register under the ``"io_manager"`` key, not a custom one, so it's every
    asset's default rather than an opt-in.
    """
    settings = DuckLakeSettings()
    conn = setup_ducklake(settings)
    _apply_tuning_options(conn, settings)
    return DuckLakeIOManager(conn)
