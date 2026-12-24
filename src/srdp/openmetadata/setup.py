# SPDX-License-Identifier: MPL-2.0
"""Fill OpenMetadata with the DuckLake and hr-source tables and the source-to-bronze lineage.

Run with ``python -m etl.openmetadata_setup``. Every write is a PUT, so a second run exits 0.
"""

import logging
import sys
import urllib.parse
from collections.abc import Iterable, Sequence

import psycopg2
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from seed.settings import SourceSettings
from seed.source import TABLES
from srdp.io.lake import LAKE_ALIAS, TECHNICAL_SCHEMA, LakeSettings, get_lake_catalog, lineage_namespace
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
SOURCE_SERVICE = "hr_source"
SOURCE_DATABASE = "hr"
SOURCE_SCHEMA = "public"
# Public default of upstream OpenMetadata.
DEFAULT_ADMIN_PASSWORD = "admin"  # noqa: S105
SERVICE_TYPE = "CustomDatabase"
DLT_TABLE_PREFIX = "_dlt_"
UNKNOWN_TYPE = "UNKNOWN"
UNAUTHORIZED = 401
COLUMNS_QUERY = (
    "SELECT table_schema, table_name, column_name, data_type FROM information_schema.columns"
    " WHERE {where} ORDER BY table_schema, table_name, ordinal_position"
)
DUCKLAKE_WHERE = "table_catalog = ? AND table_schema <> ?"
SOURCE_WHERE = "table_schema = 'public' AND table_name = ANY(%s)"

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


class SourceColumn(BaseModel):
    """One row of ``information_schema.columns``."""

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
        raw: The type from ``information_schema.columns``, such as ``DECIMAL(9,2)``.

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


def source_edges() -> list[tuple[str, str]]:
    """Return the lineage edges from each source table to its bronze table."""
    return [
        (
            f"{SOURCE_SERVICE}.{SOURCE_DATABASE}.{SOURCE_SCHEMA}.{table}",
            f"{DUCKLAKE_SERVICE}.{DUCKLAKE_DATABASE}.bronze.hr_{table}",
        )
        for table in TABLES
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


def _register_services(client: OpenMetadataClient) -> None:
    for service in (DUCKLAKE_SERVICE, SOURCE_SERVICE):
        client.call("PUT", "/api/v1/services/databaseServices", {"name": service, "serviceType": SERVICE_TYPE})


def _register_tables(client: OpenMetadataClient, service: str, database: str, requests: Sequence[TableRequest]) -> None:
    client.call("PUT", "/api/v1/databases", {"name": database, "service": service})
    schemas = dict.fromkeys(request.database_schema for request in requests)
    for schema in schemas:
        name = schema.rsplit(".", 1)[1]
        client.call("PUT", "/api/v1/databaseSchemas", {"name": name, "database": f"{service}.{database}"})
    for request in requests:
        client.call("PUT", "/api/v1/tables", request.model_dump(by_alias=True))


def ducklake_columns() -> list[SourceColumn]:
    """Read the column of every table that exists in DuckLake.

    Returns:
        One entry per column, from ``information_schema.columns`` of the DuckLake catalog.
    """
    with get_lake_catalog(LakeSettings()).connect() as conn:
        rows = conn.execute(COLUMNS_QUERY.format(where=DUCKLAKE_WHERE), [LAKE_ALIAS, TECHNICAL_SCHEMA]).fetchall()
    return [SourceColumn(schema_name=r[0], table_name=r[1], column_name=r[2], data_type=r[3]) for r in rows]


def _source_columns() -> list[SourceColumn]:
    conn = psycopg2.connect(SourceSettings().dsn.get_secret_value())
    try:
        with conn.cursor() as cur:
            cur.execute(COLUMNS_QUERY.format(where=SOURCE_WHERE), (list(TABLES),))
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


def _run(namespace: str) -> list[str]:
    base_url, password = credentials(OpenMetadataSettings())
    client = OpenMetadataClient(base_url, ensure_admin_password(base_url, password))
    _register_services(client)
    client.call("PUT", "/api/v1/system/settings", open_lineage_settings(namespace))
    ducklake = table_requests(DUCKLAKE_SERVICE, DUCKLAKE_DATABASE, ducklake_columns())
    _register_tables(client, DUCKLAKE_SERVICE, DUCKLAKE_DATABASE, ducklake)
    source = table_requests(SOURCE_SERVICE, SOURCE_DATABASE, _source_columns())
    _register_tables(client, SOURCE_SERVICE, SOURCE_DATABASE, source)
    edges = source_edges()
    missing = missing_tables(source, [s for s, _ in edges]) + missing_tables(ducklake, [t for _, t in edges])
    if missing:
        return missing
    _add_lineage(client, edges)
    return []


def main() -> None:
    """Register the tables and lineage, write ``MISSING: table <fqn>`` per absent table and exit 1 on a failure."""
    try:
        missing = _run(lineage_namespace(LakeSettings().format))
    except (OSError, OpenMetadataError) as err:
        logger.exception("OpenMetadata setup failed")
        raise SystemExit(1) from err
    for fqn in missing:
        sys.stdout.write(f"MISSING: table {fqn}\n")
    if missing:
        raise SystemExit(1)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
