"""Iceberg catalog settings and the ``IcebergCatalog`` lake variant on Lakekeeper."""

import logging
from collections.abc import Sequence
from typing import Self
from urllib.parse import urlsplit

import duckdb
from pydantic import Secret, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.extensions import configure_extension_directory, load_extension
from srdp.io.lake import LAKE_ALIAS, DltLakeTarget, LakeCatalog, LakeFormat, TableVersion
from srdp.io.storage import IcebergS3Settings, RequiredStr, S3StorageBackend, sql_string

logger = logging.getLogger(__name__)

_CATALOG_SECRET = "lakekeeper"  # noqa: S105  # the name of a DuckDB secret
_ALREADY_EXISTS = "AlreadyExistsException"
_LOCATION_FIELDS = ("catalog_url", "warehouse")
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
        missing = [field for field in _LOCATION_FIELDS if data.get(field) is None]
        if missing:
            msg = f"LAKE_FORMAT=iceberg needs {_variables(missing)}"
            raise ValueError(msg)
        return data

    @model_validator(mode="after")
    def _need_login(self) -> Self:
        """Refuse ``authorization`` without all login fields."""
        missing = [field for field in _LOGIN_FIELDS if getattr(self, field) is None]
        if self.authorization and missing:
            msg = f"ICEBERG_AUTHORIZATION=true needs {_variables(missing)}"
            raise ValueError(msg)
        return self


def _variables(fields: list[str]) -> str:
    """Return the names of the environment variables that set ``fields``."""
    return ", ".join(f"ICEBERG_{field.upper()}" for field in fields)


# ---------------------------------------------------------------------------
# Attach
# ---------------------------------------------------------------------------


def attach_statements(settings: IcebergSettings) -> list[Secret[str]]:
    """Build the SQL that attaches the warehouse as ``LAKE_ALIAS``, to run in order with ``httpfs`` and ``iceberg`` loaded.

    The statement that creates the login holds the client secret, so each statement is a ``Secret``.

    Args:
        settings: Location of the catalog and the login.

    Returns:
        The connection settings, the login when ``authorization`` is on, and the ``ATTACH``.
    """
    # The HTTP client httplib checks no certificate without this setting.
    statements = ["SET enable_server_cert_verification = true"]
    if settings.ca_cert_file is not None:
        statements.append(f"SET ca_cert_file = {sql_string(settings.ca_cert_file)}")
    if _has_localhost_name(settings):
        # The default HTTP client sends each name on .localhost to loopback, also in a container.
        statements.append("SET httpfs_client_implementation = 'httplib'")
    if settings.authorization:
        statements.append(_login_sql(settings))
    statements.append(_attach_sql(settings))
    return [Secret(statement) for statement in statements]


def _has_localhost_name(settings: IcebergSettings) -> bool:
    """Tell whether the catalog or the token endpoint has a name on ``.localhost``."""
    urls = (settings.catalog_url, settings.oauth2_token_url or "")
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
# Catalog
# ---------------------------------------------------------------------------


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
        for statement in attach_statements(self._settings):
            conn.execute(statement.get_secret_value())
        logger.info("Attached Iceberg warehouse %s (%s).", self._settings.warehouse, self._settings.catalog_url)

    def table_versions(
        self, conn: duckdb.DuckDBPyConnection, schema: str, table: str, limit: int
    ) -> list[TableVersion]:
        """Not built yet.

        Raises:
            NotImplementedError: Always.
        """
        msg = "IcebergCatalog.table_versions is not built yet, see #382"
        raise NotImplementedError(msg)

    def ensure_schema(self, conn: duckdb.DuckDBPyConnection, schema: str) -> None:
        """Create ``schema`` if it does not exist. A step that loses the race to create it goes on.

        Args:
            conn: A connection with the catalog attached.
            schema: Schema name.

        Raises:
            duckdb.TransactionException: The commit failed on another error.
        """
        try:
            conn.execute(f"CREATE SCHEMA IF NOT EXISTS {LAKE_ALIAS}.{schema}")
        except duckdb.TransactionException as err:
            if _ALREADY_EXISTS not in str(err):
                raise
            logger.info("Another step created schema %s first.", schema)

    def replace_table(self, conn: duckdb.DuckDBPyConnection, ref: str, source: str) -> None:
        """Not built yet.

        Raises:
            NotImplementedError: Always.
        """
        msg = "IcebergCatalog.replace_table is not built yet, see #382"
        raise NotImplementedError(msg)

    def drop_schemas(self, conn: duckdb.DuckDBPyConnection, schemas: Sequence[str]) -> None:
        """Not built yet.

        Raises:
            NotImplementedError: Always.
        """
        msg = "IcebergCatalog.drop_schemas is not built yet, see #382"
        raise NotImplementedError(msg)

    def dlt_credentials(self) -> DltLakeTarget:
        """Not built yet.

        Raises:
            NotImplementedError: Always.
        """
        msg = "IcebergCatalog.dlt_credentials is not built yet, see #382"
        raise NotImplementedError(msg)

    def initialize(self) -> None:
        """Do nothing, because a client has nothing to prepare. The deploy creates the warehouse in Lakekeeper."""


def iceberg_catalog_from_env() -> IcebergCatalog:
    """Build an ``IcebergCatalog`` from the ``ICEBERG_*`` and ``ICEBERG_S3_*`` environment.

    Raises:
        pydantic.ValidationError: If a setting is missing or invalid.
    """
    return IcebergCatalog(IcebergSettings(), IcebergS3Settings())
