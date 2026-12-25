"""Iceberg catalog settings and the ``IcebergCatalog`` lake variant on Lakekeeper."""

import contextlib
import logging
import re
from collections.abc import Collection, Generator, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from typing import NamedTuple, Self
from urllib.parse import urlsplit

import duckdb
from pyarrow.fs import FileSelector, FileSystem, S3FileSystem
from pydantic import Secret, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.extensions import configure_extension_directory, load_extension
from srdp.io.lake import (
    LAKE_ALIAS,
    TECHNICAL_SCHEMA,
    DltIcebergTarget,
    IcebergLogin,
    IcebergRestCatalog,
    LakeCatalog,
    LakeFormat,
    TableVersion,
    dlt_s3_access,
    no_maintenance_message,
)
from srdp.io.storage import (
    IcebergS3Settings,
    RequiredStr,
    S3StorageBackend,
    require_variables,
    required_fields,
    sql_identifier,
    sql_string,
)

logger = logging.getLogger(__name__)

_CATALOG_SECRET = "lakekeeper"  # noqa: S105  # the name of a DuckDB secret
_ALREADY_EXISTS = "AlreadyExistsException"
_LOGIN_FIELDS = ("client_id", "client_secret", "oauth2_token_url", "oauth2_scope")


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


class IcebergSettings(BaseSettings):
    """Where the Iceberg REST catalog is, and how to log in to it.

    Every field can be set via an environment variable prefixed with ``ICEBERG_`` (e.g. ``ICEBERG_WAREHOUSE``).
    An empty variable counts as unset. ``IcebergS3Settings`` holds the bucket and its key.

    ``authorization`` decides whether a client sends an OAuth2 token. It needs the four login fields.
    ``ca_cert_file`` replaces the public CAs, so it must also hold those when one endpoint has a public certificate.
    """

    model_config = SettingsConfigDict(
        env_prefix="ICEBERG_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
        hide_input_in_errors=True,  # errors end up in logs and must not echo a password or key
    )

    catalog_url: RequiredStr
    warehouse: RequiredStr
    authorization: bool = True
    client_id: RequiredStr | None = None
    client_secret: Secret[RequiredStr] | None = None
    oauth2_token_url: RequiredStr | None = None
    oauth2_scope: RequiredStr | None = None
    ca_cert_file: str | None = None
    extension_directory: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _need_location(cls, data: dict[str, object]) -> dict[str, object]:
        """Name the variables of a missing location, because the default error names only the fields."""
        require_variables("LAKE_FORMAT=iceberg", "ICEBERG_", required_fields(cls), data)
        return data

    @model_validator(mode="after")
    def _need_login(self) -> Self:
        """Refuse ``authorization`` without all login fields."""
        if self.authorization:
            require_variables("ICEBERG_AUTHORIZATION=true", "ICEBERG_", _LOGIN_FIELDS, dict(self))
        return self


# ---------------------------------------------------------------------------
# Attach
# ---------------------------------------------------------------------------


def attach_statements(settings: IcebergSettings, s3_endpoint: str) -> list[Secret[str]]:
    """Build the SQL that attaches the warehouse as ``LAKE_ALIAS``, to run in order with ``httpfs`` and ``iceberg`` loaded.

    The statement that creates the login holds the client secret, so each statement is a ``Secret``.

    Args:
        settings: Location of the catalog and the login.
        s3_endpoint: The bare host[:port] of the bucket, which decides on the HTTP client together with the other hosts.

    Returns:
        The connection settings, the login when ``authorization`` is on, and the ``ATTACH``.
    """
    # The HTTP client httplib checks no certificate without this setting.
    statements = ["SET enable_server_cert_verification = true"]
    if settings.ca_cert_file is not None:
        statements.append(f"SET ca_cert_file = {sql_string(settings.ca_cert_file)}")
    if _has_localhost_name(settings, s3_endpoint):
        # The default HTTP client sends each name on .localhost to loopback, also in a container.
        statements.append("SET httpfs_client_implementation = 'httplib'")
    if settings.authorization:
        statements.append(_login_sql(settings))
    statements.append(_attach_sql(settings))
    return [Secret(statement) for statement in statements]


def _has_localhost_name(settings: IcebergSettings, s3_endpoint: str) -> bool:
    """Tell whether the catalog, the token endpoint or the bucket has a name on ``.localhost``."""
    urls = (settings.catalog_url, settings.oauth2_token_url or "", f"//{s3_endpoint}")
    return any((urlsplit(url).hostname or "").endswith(".localhost") for url in urls)


def _login_sql(settings: IcebergSettings) -> str:
    """Build the statement that creates the temporary OAuth2 secret. DuckDB asks for a token when it runs."""
    client_secret = settings.client_secret.get_secret_value() if settings.client_secret else ""
    return (
        f"CREATE OR REPLACE TEMPORARY SECRET {_CATALOG_SECRET} (TYPE iceberg, "
        f"CLIENT_ID {sql_string(settings.client_id or '')}, "
        f"CLIENT_SECRET {sql_string(client_secret)}, "
        f"OAUTH2_SERVER_URI {sql_string(settings.oauth2_token_url or '')}, "
        f"OAUTH2_SCOPE {sql_string(settings.oauth2_scope or '')})"
    )


def _attach_sql(settings: IcebergSettings) -> str:
    """Build the ``ATTACH`` statement. Without access delegation, DuckDB uses its own S3 key."""
    login = f"SECRET {_CATALOG_SECRET}" if settings.authorization else "AUTHORIZATION_TYPE 'none'"
    return (
        f"ATTACH {sql_string(settings.warehouse)} AS {LAKE_ALIAS} "
        f"(TYPE iceberg, ENDPOINT {sql_string(settings.catalog_url)}, {login}, ACCESS_DELEGATION_MODE 'none')"
    )


# ---------------------------------------------------------------------------
# Schema changes
# ---------------------------------------------------------------------------

# DuckDB stores these types wider in an Iceberg table.
_STORED_TYPES = {
    "TINYINT": "INTEGER",
    "SMALLINT": "INTEGER",
    "UTINYINT": "INTEGER",
    "USMALLINT": "INTEGER",
    "UINTEGER": "BIGINT",
    "HUGEINT": "DECIMAL(38,0)",
}
_STORED_TYPES_PATTERN = re.compile(rf"\b({'|'.join(_STORED_TYPES)})\b")
_WIDER_TYPES = {("INTEGER", "BIGINT"), ("FLOAT", "DOUBLE")}
_DECIMAL_PATTERN = re.compile(r"DECIMAL\((\d+),(\d+)\)")


class Column(NamedTuple):
    """The name and the DuckDB type of a column."""

    name: str
    type: str


def plan_alterations(ref: str, current: Sequence[Column], wanted: Sequence[Column]) -> list[str]:
    """Build the ``ALTER TABLE`` statements that give a table the columns of its new rows.

    A new column goes last in the table. A column whose type cannot become wider is replaced by a new one.
    The statements first add and then drop, because a table cannot lose its last column.

    Args:
        ref: Fully-qualified table reference.
        current: Columns of the table.
        wanted: Columns of the new rows.

    Returns:
        The statements in order, or nothing when the columns match.
    """
    existing = {column.name.lower(): column for column in current}
    added, changed = [], []
    for name, source_type in wanted:
        column = Column(name, _stored_type(source_type))
        old = existing.pop(name.lower(), None)
        if old is None:
            added.append(f"ADD COLUMN {sql_identifier(name)} {column.type}")
        elif old != column:
            changed += _change_column(old, column)
    dropped = [f"DROP COLUMN {sql_identifier(column.name)}" for column in existing.values()]
    return [f"ALTER TABLE {ref} {action}" for action in (*added, *changed, *dropped)]


def _change_column(old: Column, new: Column) -> list[str]:
    """Build the actions that widen a column, or replace it when Iceberg cannot widen it."""
    if old.name == new.name and _is_wider(old.type, new.type):
        return [f"ALTER COLUMN {sql_identifier(old.name)} SET DATA TYPE {new.type}"]
    replaced = sql_identifier(f"_replaced_{old.name}")
    return [
        f"RENAME COLUMN {sql_identifier(old.name)} TO {replaced}",
        f"ADD COLUMN {sql_identifier(new.name)} {new.type}",
        f"DROP COLUMN {replaced}",
    ]


def _stored_type(source_type: str) -> str:
    """Return the type that an Iceberg table gives a column of ``source_type``, also inside a nested type."""
    return _STORED_TYPES_PATTERN.sub(lambda match: _STORED_TYPES[match[0]], source_type)


def _is_wider(old: str, new: str) -> bool:
    """Tell whether Iceberg can widen the type ``old`` to ``new``."""
    old_decimal, new_decimal = _DECIMAL_PATTERN.fullmatch(old), _DECIMAL_PATTERN.fullmatch(new)
    if old_decimal and new_decimal:
        return old_decimal[2] == new_decimal[2] and int(old_decimal[1]) < int(new_decimal[1])
    return (old, new) in _WIDER_TYPES


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

_PLAIN_NAME_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DLT_STATE_DIRECTORIES = ("_dlt_pipeline_state", "_dlt_version")
_DLT_STATE_FILE_PATTERN = re.compile(r"(?P<pipeline>.+)__[^_]+__[^_]+\.jsonl")


def warehouse_filesystem(s3: IcebergS3Settings, ca_cert_file: str | None) -> S3FileSystem:
    """Return the file system of the bucket that holds the warehouse.

    Args:
        s3: Endpoint and key of the bucket.
        ca_cert_file: File with the CAs to trust instead of the public ones, or None.
    """
    return S3FileSystem(
        access_key=s3.key_id,
        secret_key=s3.secret.get_secret_value(),
        endpoint_override=s3.endpoint,
        scheme="https" if s3.use_ssl else "http",
        region=s3.region,
        force_virtual_addressing=s3.url_style == "vhost",
        tls_ca_file_path=ca_cert_file,
    )


def _schema_directory(s3: IcebergS3Settings, schema: str) -> str:
    """Return the bucket and key prefix below which dlt keeps the files of ``schema``.

    Raises:
        ValueError: If ``schema`` is not a plain name, because its files could then lie outside one directory.
    """
    return S3StorageBackend(s3).get_base_path().removeprefix("s3://") + _plain_name("schema", schema)


def _plain_name(kind: str, name: str) -> str:
    """Return ``name`` when it is one plain directory name.

    Raises:
        ValueError: If it is not. The message starts with ``not a <kind> name``.
    """
    if not _PLAIN_NAME_PATTERN.fullmatch(name):
        msg = f"not a {kind} name: {name!r}"
        raise ValueError(msg)
    return name


def _delete_directories(filesystem: FileSystem, directories: Sequence[str]) -> None:
    """Delete each directory with its files. A directory without files is skipped."""
    for directory in directories:
        # PyArrow raises this when no object has the prefix.
        with contextlib.suppress(FileNotFoundError):
            filesystem.delete_dir(directory)


def _delete_dlt_state(filesystem: FileSystem, directory: str, pipeline_name: str) -> None:
    """Delete the state and version files of one dlt pipeline below the directory of a schema.

    dlt names such a file ``<pipeline or dlt schema>__<load id>__<hash>.jsonl``.
    """
    for name in _DLT_STATE_DIRECTORIES:
        for info in filesystem.get_file_info(FileSelector(f"{directory}/{name}", allow_not_found=True)):
            match = _DLT_STATE_FILE_PATTERN.fullmatch(info.base_name)
            if match and match["pipeline"] == pipeline_name:
                filesystem.delete_file(info.path)


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------


class LakeRegisterError(RuntimeError):
    """A table is written, but the register does not hold its new version."""

    def __init__(self, ref: str, snapshot_id: int | None) -> None:
        """Name the table and the snapshot, which is None when it could not be read."""
        super().__init__(
            f"{ref} is written, but its snapshot {snapshot_id or '(unknown)'} is not registered as a version"
        )


class IcebergCatalog(LakeCatalog):
    """The Iceberg table format: a warehouse in Lakekeeper with data files in a bucket.

    Args:
        settings: Location of the catalog and the login.
        s3: Location of the warehouse in the bucket, with the S3 key.
    """

    def __init__(self, settings: IcebergSettings, s3: IcebergS3Settings) -> None:
        """Store the settings of the catalog and the bucket."""
        self._settings = settings
        self._s3 = s3

    @property
    def format(self) -> LakeFormat:
        """The table format: ``iceberg``."""
        return "iceberg"

    @property
    def lineage_namespace(self) -> str:
        """The lineage namespace: ``iceberg``."""
        return "iceberg"

    @property
    def has_maintenance(self) -> bool:
        """The platform has no maintenance of Iceberg tables."""
        return False

    def attach(self, conn: duckdb.DuckDBPyConnection, *, writer: bool) -> None:  # noqa: ARG002  # part of the interface
        """Create the S3 secret, log in and attach the warehouse.

        Args:
            conn: An open DuckDB connection.
            writer: Has no effect, because Iceberg has no writer setup.
                The privileges in Lakekeeper and the S3 key decide what the connection may do.

        Raises:
            duckdb.Error: If the login fails or the warehouse cannot be attached.
        """
        configure_extension_directory(conn, self._settings.extension_directory)
        for name in ("httpfs", "avro", "iceberg"):
            load_extension(conn, name)
        S3StorageBackend(self._s3).configure_duckdb(conn)
        for statement in attach_statements(self._settings, self._s3.endpoint):
            conn.execute(statement.get_secret_value())
        logger.info("Attached Iceberg warehouse %s (%s).", self._settings.warehouse, self._settings.catalog_url)

    def table_versions(
        self, conn: duckdb.DuckDBPyConnection, schema: str, table: str, limit: int
    ) -> list[TableVersion]:
        """Return up to ``limit`` versions from the register of a table, newest first.

        Args:
            conn: A connection with the catalog attached.
            schema: Schema of the table.
            table: Table name.
            limit: Maximum number of versions.

        Returns:
            The versions with the time of their registration, or nothing when the table has no register.

        Raises:
            duckdb.Error: If the catalog or the register cannot be read.
        """
        register = _register_name(schema, table)
        if not _table_exists(conn, TECHNICAL_SCHEMA, register):
            return []
        rows = conn.execute(
            f"SELECT snapshot_id, recorded_at FROM {_register_ref(register)} ORDER BY recorded_at DESC LIMIT ?",  # noqa: S608
            [limit],
        ).fetchall()
        return [
            TableVersion(snapshot_id=snapshot_id, snapshot_time=recorded_at.replace(tzinfo=UTC))
            for snapshot_id, recorded_at in rows
        ]

    def ensure_schema(self, conn: duckdb.DuckDBPyConnection, schema: str) -> None:
        """Create ``schema`` if it does not exist. A step that loses the race to create it goes on.

        Args:
            conn: A connection with the catalog attached.
            schema: Schema name.

        Raises:
            duckdb.Error: The commit failed on another error.
        """
        _create_if_missing(conn, f"CREATE SCHEMA IF NOT EXISTS {LAKE_ALIAS}.{schema}")

    def replace_table(self, conn: duckdb.DuckDBPyConnection, ref: str, source: str) -> None:
        """Replace the rows and the columns of the table ``ref``, and register the result as one version.

        A new table is created, with a new history. An existing table is changed in one transaction,
        so it keeps its history, and an error leaves it as it was.
        No rows over no rows makes no snapshot, and so adds no version.

        Args:
            conn: A connection with the catalog attached.
            ref: Fully-qualified table reference.
            source: Name of a registered view that holds the rows.

        Raises:
            LakeRegisterError: The rows are written, but the version is not registered.
            duckdb.Error: The rows are not written. This includes a column type that Iceberg refuses,
                and a new or changed nested column, which DuckDB cannot add to an existing Iceberg table.
        """
        _, schema, table = ref.split(".")
        if _table_exists(conn, schema, table):
            alterations = plan_alterations(ref, _columns(conn, ref), _columns(conn, source))
            with _transaction(conn):
                for alteration in alterations:
                    conn.execute(alteration)
                conn.execute(f"DELETE FROM {ref}")  # noqa: S608
                conn.execute(f"INSERT INTO {ref} BY NAME SELECT * FROM {source}")  # noqa: S608
        else:
            # The register of a dropped table names snapshots that no longer exist.
            _drop_table(conn, TECHNICAL_SCHEMA, _register_name(schema, table))
            conn.execute(f"CREATE TABLE {ref} AS SELECT * FROM {source}")  # noqa: S608
        self._register_version(conn, ref)

    def _register_version(self, conn: duckdb.DuckDBPyConnection, ref: str) -> None:
        """Add the last snapshot of ``ref`` to its register, unless the register has it already.

        The snapshot is visible only after the commit of the table, so this is a second commit.

        Raises:
            LakeRegisterError: If a statement fails.
        """
        _, schema, table = ref.split(".")
        register = _register_ref(_register_name(schema, table))
        snapshot_id = None
        try:
            snapshot_id = _last_snapshot(conn, ref)
            if snapshot_id is None:
                return
            self.ensure_schema(conn, TECHNICAL_SCHEMA)
            _create_if_missing(
                conn, f"CREATE TABLE IF NOT EXISTS {register} (snapshot_id BIGINT, recorded_at TIMESTAMP)"
            )
            conn.execute(
                f"INSERT INTO {register} (snapshot_id, recorded_at) SELECT $id, $now "  # noqa: S608
                f"WHERE NOT EXISTS (SELECT 1 FROM {register} WHERE snapshot_id = $id)",
                {"id": snapshot_id, "now": datetime.now(UTC).replace(tzinfo=None)},
            )
        except duckdb.Error as err:
            raise LakeRegisterError(ref, snapshot_id) from err

    def drop_schemas(self, conn: duckdb.DuckDBPyConnection, schemas: Sequence[str]) -> None:
        """Drop ``schemas`` with their tables, all version registers, and the files that dlt keeps per schema.

        The registers go first, so an interrupted reset never leaves versions of a dropped table.
        dlt keeps its tables and its state below ``<warehouse>/<schema>/``. Those files go too, because dlt
        registers an old table again when it finds them. The files of tables that DuckDB wrote stay in the bucket.

        Args:
            conn: A connection with the catalog attached.
            schemas: Schema names.

        Raises:
            ValueError: If a name is not a plain schema name. Nothing is dropped then.
            duckdb.Error: If a table or schema cannot be dropped.
            OSError: If the files cannot be deleted.
        """
        directories = [_schema_directory(self._s3, schema) for schema in schemas]
        for schema in (TECHNICAL_SCHEMA, *schemas):
            _drop_schema(conn, schema)
        _delete_directories(warehouse_filesystem(self._s3, self._settings.ca_cert_file), directories)

    def drop_dlt_tables(
        self, conn: duckdb.DuckDBPyConnection, schema: str, tables: Sequence[str], pipeline_name: str
    ) -> None:
        """Drop ``tables`` with their version registers and files, and the state and version files of the pipeline.

        The registers go first, so an interrupted reset never leaves versions of a dropped table.
        dlt keeps a table below ``<warehouse>/<schema>/<table>/`` and registers it again when it finds its files.

        Args:
            conn: A connection with the catalog attached.
            schema: Schema that the pipeline writes to.
            tables: Names of the tables that the pipeline wrote. A table that does not exist is skipped.
            pipeline_name: Name of the pipeline, which is also the name of its dlt schema.

        Raises:
            ValueError: If a schema or table name is not a plain name. Nothing is dropped then.
            duckdb.Error: If a table cannot be dropped.
            OSError: If the files cannot be deleted.
        """
        directory = _schema_directory(self._s3, schema)
        table_directories = [f"{directory}/{_plain_name('table', table)}" for table in tables]
        for table in tables:
            _drop_table(conn, TECHNICAL_SCHEMA, _register_name(schema, table))
        for table in tables:
            _drop_table(conn, schema, table)
        filesystem = warehouse_filesystem(self._s3, self._settings.ca_cert_file)
        _delete_directories(filesystem, table_directories)
        _delete_dlt_state(filesystem, directory, pipeline_name)

    def merge_small_files(self, conn: duckdb.DuckDBPyConnection) -> int:
        """Refuse to merge files.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError(no_maintenance_message(self.format))

    def expire_snapshots(self, conn: duckdb.DuckDBPyConnection, older_than: datetime, keep: Collection[int]) -> int:
        """Refuse to expire snapshots.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError(no_maintenance_message(self.format))

    def file_lock(self, timeout: timedelta) -> AbstractContextManager[None]:
        """Refuse to lock, because nothing here deletes files under a lock.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError(no_maintenance_message(self.format))

    def delete_old_files(self, conn: duckdb.DuckDBPyConnection, older_than: datetime, lock_timeout: timedelta) -> int:
        """Refuse to delete files.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError(no_maintenance_message(self.format))

    def delete_orphaned_files(
        self, conn: duckdb.DuckDBPyConnection, older_than: datetime, lock_timeout: timedelta
    ) -> int:
        """Refuse to delete files.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError(no_maintenance_message(self.format))

    def dlt_credentials(self) -> DltIcebergTarget:
        """Return the REST catalog with its login, and the root of the warehouse with the S3 key."""
        return DltIcebergTarget(
            catalog=_rest_catalog(self._settings),
            bucket_url=S3StorageBackend(self._s3).get_base_path().rstrip("/"),
            s3=dlt_s3_access(self._s3),
        )

    def initialize(self) -> None:
        """Do nothing, because a client has nothing to prepare. The deploy creates the warehouse in Lakekeeper."""


def _rest_catalog(settings: IcebergSettings) -> IcebergRestCatalog:
    """Describe the catalog of ``settings`` for a client other than DuckDB."""
    login = None
    if settings.authorization:
        login = IcebergLogin.model_validate(
            {
                "client_id": settings.client_id,
                "client_secret": settings.client_secret,
                "token_url": settings.oauth2_token_url,
                "scope": settings.oauth2_scope,
            }
        )
    return IcebergRestCatalog(
        url=settings.catalog_url, warehouse=settings.warehouse, login=login, ca_cert_file=settings.ca_cert_file
    )


# ---------------------------------------------------------------------------
# Statements
# ---------------------------------------------------------------------------


def _register_name(schema: str, table: str) -> str:
    """Return the name of the table in ``TECHNICAL_SCHEMA`` that registers the versions of a table."""
    return f"{schema}__{table}"


def _register_ref(register: str) -> str:
    """Return the fully-qualified reference of a register."""
    return f"{LAKE_ALIAS}.{TECHNICAL_SCHEMA}.{sql_identifier(register)}"


def _table_exists(conn: duckdb.DuckDBPyConnection, schema: str, table: str) -> bool:
    """Ask the catalog whether a table exists.

    A query on the table itself is no test, because DuckDB can remember that a schema was missing.
    """
    return table in _table_names(conn, schema)


def _table_names(conn: duckdb.DuckDBPyConnection, schema: str) -> list[str]:
    """List the tables of a schema, which is empty when the schema does not exist."""
    query = "SELECT table_name FROM duckdb_tables() WHERE database_name = ? AND schema_name = ?"
    return [name for (name,) in conn.execute(query, [LAKE_ALIAS, schema]).fetchall()]


def _columns(conn: duckdb.DuckDBPyConnection, relation: str) -> list[Column]:
    """Return the columns of a table or a view."""
    return [Column(name, column_type) for name, column_type, *_ in conn.execute(f"DESCRIBE {relation}").fetchall()]


def _last_snapshot(conn: duckdb.DuckDBPyConnection, ref: str) -> int | None:
    """Return the id of the newest snapshot of a table, or None for a table that never had rows."""
    row = conn.execute(
        f"SELECT snapshot_id FROM iceberg_snapshots({ref}) ORDER BY sequence_number DESC LIMIT 1"  # noqa: S608
    ).fetchone()
    return None if row is None else row[0]


def _create_if_missing(conn: duckdb.DuckDBPyConnection, statement: str) -> None:
    """Run a ``CREATE ... IF NOT EXISTS`` and go on when another step creates the same object at that moment."""
    try:
        conn.execute(statement)
    except duckdb.Error as err:
        if _ALREADY_EXISTS not in str(err):
            raise
        logger.info("Another step was first with: %s", statement)
        # DuckDB can remember that the object was missing, and forgets that when it finds the object here.
        conn.execute(statement)


def _drop_table(conn: duckdb.DuckDBPyConnection, schema: str, table: str) -> None:
    """Drop a table if it exists."""
    conn.execute(f"DROP TABLE IF EXISTS {LAKE_ALIAS}.{schema}.{sql_identifier(table)}")


def _drop_schema(conn: duckdb.DuckDBPyConnection, schema: str) -> None:
    """Drop a schema and its tables one by one, because DuckDB has no ``CASCADE`` for Iceberg."""
    for table in _table_names(conn, schema):
        _drop_table(conn, schema, table)
    conn.execute(f"DROP SCHEMA IF EXISTS {LAKE_ALIAS}.{schema}")


@contextlib.contextmanager
def _transaction(conn: duckdb.DuckDBPyConnection) -> Generator[None]:
    """Commit the statements of the block together, or none of them when one fails or the run is stopped."""
    conn.begin()
    try:
        yield
        conn.commit()
    except BaseException:
        # A failed commit has already ended the transaction.
        with contextlib.suppress(duckdb.TransactionException):
            conn.rollback()
        raise


def iceberg_catalog_from_env() -> IcebergCatalog:
    """Build an ``IcebergCatalog`` from the ``ICEBERG_*`` and ``ICEBERG_S3_*`` environment.

    Raises:
        pydantic.ValidationError: If a setting is missing or invalid.
    """
    return IcebergCatalog(IcebergSettings(), IcebergS3Settings())
