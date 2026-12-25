# SPDX-License-Identifier: MPL-2.0
"""Fill OpenMetadata with the DuckLake and source tables and the source-to-bronze lineage.

Every write is a PUT, so a second run succeeds.
"""

import logging
import sys
import urllib.parse
from collections.abc import Iterable, Sequence

import duckdb
import psycopg2
from pydantic import BaseModel, ConfigDict, Field, JsonValue, Secret

from srdp.io.lake import LAKE_ALIAS, TECHNICAL_SCHEMA, LakeCatalog
from srdp.io.storage import sql_identifier
from srdp.openmetadata.client import (
    ADMIN_EMAIL,
    OpenMetadataClient,
    OpenMetadataError,
    OpenMetadataSettings,
    change_password,
    credentials,
    login,
)

logger = logging.getLogger(__name__)

DUCKLAKE_SERVICE = "srdp_ducklake"
DUCKLAKE_DATABASE = LAKE_ALIAS
# Public default of upstream OpenMetadata.
DEFAULT_ADMIN_PASSWORD = "admin"  # noqa: S105
SERVICE_TYPE = "CustomDatabase"
DLT_TABLE_PREFIX = "_dlt_"
UNKNOWN_TYPE = "UNKNOWN"
UNAUTHORIZED = 401
LAKE_TABLES_QUERY = (
    "SELECT table_schema, table_name, table_type FROM information_schema.tables"
    " WHERE table_catalog = ? AND table_schema <> ? ORDER BY table_schema, table_name"
)
SOURCE_COLUMNS_QUERY = (
    "SELECT table_schema, table_name, column_name, data_type FROM information_schema.columns"
    " WHERE table_schema = %s AND table_name = ANY(%s) ORDER BY table_schema, table_name, ordinal_position"
)
VIEW = "VIEW"

COLUMN_TYPES = {
    "VARCHAR": "STRING",
    "CHARACTER VARYING": "STRING",
    "INTEGER": "INT",
    "DOUBLE PRECISION": "DOUBLE",
    "REAL": "FLOAT",
    "TIMESTAMP WITH TIME ZONE": "TIMESTAMPZ",
    **{
        name: name
        for name in (
            "TEXT",
            "BIGINT",
            "SMALLINT",
            "TINYINT",
            "DOUBLE",
            "FLOAT",
            "DECIMAL",
            "NUMERIC",
            "BOOLEAN",
            "DATE",
            "TIME",
            "TIMESTAMP",
            "UUID",
            "JSON",
        )
    },
}


class SourceCatalog(BaseModel):
    """The source database in OpenMetadata, and the bronze table of each of its tables."""

    model_config = ConfigDict(frozen=True)

    service: str
    database: str
    schema_name: str
    bronze_tables: dict[str, str]


class SourceColumn(BaseModel):
    """A column of a table, with its type as DuckDB or Postgres names it."""

    schema_name: str
    table_name: str
    column_name: str
    data_type: str


class ColumnRequest(BaseModel):
    """A column of ``createTable.json``."""

    model_config = ConfigDict(populate_by_name=True)

    name: str
    data_type: str = Field(alias="dataType")
    data_type_display: str = Field(alias="dataTypeDisplay")


class TableRequest(BaseModel):
    """The body of ``PUT /api/v1/tables`` (``createTable.json``)."""

    model_config = ConfigDict(populate_by_name=True)

    name: str
    database_schema: str = Field(alias="databaseSchema")
    columns: list[ColumnRequest]

    @property
    def fqn(self) -> str:
        """The fully qualified name of the table in OpenMetadata."""
        return f"{self.database_schema}.{self.name}"


def column_type(raw: str) -> str:
    """Map a DuckDB or Postgres column type to an OpenMetadata ``dataType``.

    Args:
        raw: The type as DuckDB or Postgres names it, such as ``DECIMAL(9,2)``.

    Returns:
        The OpenMetadata type, or ``UNKNOWN`` for a type without a mapping.
    """
    base = raw.upper().split("(", 1)[0].strip()
    return COLUMN_TYPES.get(base, UNKNOWN_TYPE)


def table_requests(service: str, database: str, columns: Iterable[SourceColumn]) -> list[TableRequest]:
    """Group columns into one table request per table, in the order of the columns.

    Args:
        service: The OpenMetadata database service.
        database: The OpenMetadata database.
        columns: The columns, ordered by schema, table and position.

    Returns:
        One request per table. Tables whose name starts with ``_dlt_`` are skipped.
    """
    tables: dict[tuple[str, str], TableRequest] = {}
    for column in columns:
        if column.table_name.startswith(DLT_TABLE_PREFIX):
            continue
        key = (column.schema_name, column.table_name)
        if key not in tables:
            tables[key] = TableRequest(
                name=column.table_name, databaseSchema=f"{service}.{database}.{column.schema_name}", columns=[]
            )
        tables[key].columns.append(
            ColumnRequest(
                name=column.column_name, dataType=column_type(column.data_type), dataTypeDisplay=column.data_type
            )
        )
    return list(tables.values())


def missing_tables(requests: Sequence[TableRequest], wanted: Iterable[str]) -> list[str]:
    """Name the wanted tables that have no request.

    Args:
        requests: The table requests.
        wanted: The fully qualified names that must exist.

    Returns:
        The wanted names without a request, in the order of ``wanted``.
    """
    present = {request.fqn for request in requests}
    return [fqn for fqn in wanted if fqn not in present]


def source_edges(source: SourceCatalog) -> list[tuple[str, str]]:
    """Return the lineage edges from each source table to its bronze table.

    Args:
        source: The source database.
    """
    return [
        (
            f"{source.service}.{source.database}.{source.schema_name}.{table}",
            f"{DUCKLAKE_SERVICE}.{DUCKLAKE_DATABASE}.bronze.{bronze_table}",
        )
        for table, bronze_table in source.bronze_tables.items()
    ]


def open_lineage_settings(namespace: str) -> JsonValue:
    """Build the OpenLineage setting of OpenMetadata.

    Args:
        namespace: The lineage namespace of the lake tables.

    Returns:
        The setting that maps `namespace` to the lake database service.
    """
    return {
        "config_type": "openLineageSettings",
        "config_value": {
            "enabled": True,
            "autoCreateEntities": True,
            "namespaceToServiceMapping": {namespace: DUCKLAKE_SERVICE},
            "defaultPipelineService": "openlineage",
        },
    }


def ensure_admin_password(base_url: str, password: str) -> str:
    """Log in as admin and replace the default password when ``password`` is not set yet.

    Args:
        base_url: The OpenMetadata URL.
        password: The wanted admin password.

    Returns:
        An access token for ``password``.

    Raises:
        OpenMetadataError: If a login or the change fails. At most one login with the default password is tried.
    """
    try:
        return login(base_url, ADMIN_EMAIL, password)
    except OpenMetadataError as err:
        if err.status != UNAUTHORIZED:
            raise
    logger.info("Admin password not set yet, replacing the default")
    token = login(base_url, ADMIN_EMAIL, DEFAULT_ADMIN_PASSWORD)
    change_password(base_url, token, DEFAULT_ADMIN_PASSWORD, password)
    return login(base_url, ADMIN_EMAIL, password)


def _register_services(client: OpenMetadataClient, source_service: str) -> None:
    for service in (DUCKLAKE_SERVICE, source_service):
        client.call("PUT", "/api/v1/services/databaseServices", {"name": service, "serviceType": SERVICE_TYPE})


def _register_tables(client: OpenMetadataClient, service: str, database: str, requests: Sequence[TableRequest]) -> None:
    client.call("PUT", "/api/v1/databases", {"name": database, "service": service})
    schemas = dict.fromkeys(request.database_schema for request in requests)
    for schema in schemas:
        name = schema.rsplit(".", 1)[1]
        client.call("PUT", "/api/v1/databaseSchemas", {"name": name, "database": f"{service}.{database}"})
    for request in requests:
        client.call("PUT", "/api/v1/tables", request.model_dump(by_alias=True))


def lake_columns(catalog: LakeCatalog) -> list[SourceColumn]:
    """Read the columns of every table and view in the lake.

    Args:
        catalog: The lake catalog.

    Returns:
        One entry per column, ordered by schema, table and position. A view that no longer works has none.

    Raises:
        duckdb.Error: If the catalog or a table cannot be read.
    """
    columns = []
    with catalog.connect() as conn:
        # On Iceberg, information_schema.columns has no real columns until a statement reads the table.
        for schema, table, table_type in conn.execute(LAKE_TABLES_QUERY, [LAKE_ALIAS, TECHNICAL_SCHEMA]).fetchall():
            try:
                rows = conn.execute(
                    f"DESCRIBE {LAKE_ALIAS}.{sql_identifier(schema)}.{sql_identifier(table)}"
                ).fetchall()
            except (duckdb.CatalogException, duckdb.BinderException):
                if table_type != VIEW:
                    raise
                logger.warning(
                    "View %s.%s reads a table or column that does not exist, so it is skipped", schema, table
                )
                continue
            columns += [
                SourceColumn(schema_name=schema, table_name=table, column_name=name, data_type=data_type)
                for name, data_type, *_ in rows
            ]
    return columns


def _source_columns(source: SourceCatalog, dsn: Secret[str]) -> list[SourceColumn]:
    conn = psycopg2.connect(dsn.get_secret_value())
    try:
        with conn.cursor() as cur:
            cur.execute(SOURCE_COLUMNS_QUERY, (source.schema_name, list(source.bronze_tables)))
            rows = cur.fetchall()
    finally:
        conn.close()
    return [SourceColumn(schema_name=r[0], table_name=r[1], column_name=r[2], data_type=r[3]) for r in rows]


def _table_id(client: OpenMetadataClient, fqn: str) -> str:
    table = client.call("GET", f"/api/v1/tables/name/{urllib.parse.quote(fqn, safe='')}")
    table_id = table.get("id") if isinstance(table, dict) else None
    if not isinstance(table_id, str):
        message = f"Table {fqn} has no id in the response"
        raise OpenMetadataError(message)
    return table_id


def _add_lineage(client: OpenMetadataClient, edges: Iterable[tuple[str, str]]) -> None:
    for source, target in edges:
        body: JsonValue = {
            "edge": {
                "fromEntity": {"id": _table_id(client, source), "type": "table"},
                "toEntity": {"id": _table_id(client, target), "type": "table"},
            }
        }
        client.call("PUT", "/api/v1/lineage", body)


def _run(settings: OpenMetadataSettings, catalog: LakeCatalog, source: SourceCatalog, dsn: Secret[str]) -> list[str]:
    base_url, password = credentials(settings)
    client = OpenMetadataClient(base_url, ensure_admin_password(base_url, password))
    _register_services(client, source.service)
    client.call("PUT", "/api/v1/system/settings", open_lineage_settings(catalog.lineage_namespace))
    ducklake = table_requests(DUCKLAKE_SERVICE, DUCKLAKE_DATABASE, lake_columns(catalog))
    _register_tables(client, DUCKLAKE_SERVICE, DUCKLAKE_DATABASE, ducklake)
    source_requests = table_requests(source.service, source.database, _source_columns(source, dsn))
    _register_tables(client, source.service, source.database, source_requests)
    edges = source_edges(source)
    missing = missing_tables(source_requests, [s for s, _ in edges]) + missing_tables(ducklake, [t for _, t in edges])
    if missing:
        return missing
    _add_lineage(client, edges)
    return []


def setup_openmetadata(
    settings: OpenMetadataSettings, catalog: LakeCatalog, source: SourceCatalog, dsn: Secret[str]
) -> None:
    """Register the tables and lineage in OpenMetadata, and write ``MISSING: table <fqn>`` per absent table.

    Args:
        settings: The OpenMetadata settings.
        catalog: The lake catalog.
        source: The source database.
        dsn: The connection string of the source database.

    Raises:
        SystemExit: Code 1 when a call fails or a lineage table is absent.
    """
    try:
        missing = _run(settings, catalog, source, dsn)
    except (OSError, OpenMetadataError) as err:
        logger.exception("OpenMetadata setup failed")
        raise SystemExit(1) from err
    for fqn in missing:
        sys.stdout.write(f"MISSING: table {fqn}\n")
    if missing:
        raise SystemExit(1)
