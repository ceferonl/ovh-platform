# SPDX-License-Identifier: MPL-2.0
"""Write the row count and checksum of every table in the lake, the ODS and the HR source as one line of JSON.

Runs in the hr image as ``python - < probe_stand.py``. The checksum reads every column of every data file.
"""

import json
import logging
import sys
from contextlib import closing
from typing import TypedDict

import duckdb
import psycopg2
import psycopg2.extensions
from psycopg2 import sql

# ty does not search projects/, where this package lives.
from seed.settings import SourceSettings  # ty: ignore[import-not-found]
from srdp.io.lake import LakeSettings, get_lake_catalog
from srdp.ods.tables import OdsSettings, connect

logger = logging.getLogger("probe_stand")

EMPTY_CHECKSUM = "0"
# Names the whole row in the checksum. A column with this name would take its place.
ROW_ALIAS = "_probe_row"
LAKE_TABLES = """
SELECT schema_name, table_name FROM duckdb_tables() WHERE database_name = 'ducklake' ORDER BY ALL
"""
LAKE_ALIAS_COLUMNS = """
SELECT schema_name, table_name FROM duckdb_columns()
WHERE database_name = 'ducklake' AND lower(column_name) = ? ORDER BY ALL
"""
POSTGRES_TABLES = """
SELECT schemaname, tablename FROM pg_tables
WHERE schemaname <> 'information_schema' AND NOT starts_with(schemaname, 'pg_') ORDER BY 1, 2
"""
POSTGRES_ALIAS_COLUMNS = """
SELECT table_schema, table_name FROM information_schema.columns WHERE column_name = %s ORDER BY 1, 2
"""


class ProbeError(RuntimeError):
    """A table cannot be read in full."""


class TableRead(TypedDict):
    """Row count and checksum of one table, in the form of ``rt_stand.TableStand``."""

    rows: int
    checksum: str


def duckdb_identifier(name: str) -> str:
    """Quote a name as a DuckDB identifier."""
    escaped = name.replace('"', '""')
    return f'"{escaped}"'


def refuse_alias_columns(tables: list[tuple[str, str]], prefix: str) -> None:
    """Check that no table has a column with the name of the row alias.

    Args:
        tables: Schema and name of each table that has such a column.
        prefix: First part of the keys.

    Raises:
        ProbeError: There is such a table.
    """
    if tables:
        names = ", ".join(f"{prefix}.{schema}.{table}" for schema, table in tables)
        msg = f"column {ROW_ALIAS!r} hides the other columns from the checksum in: {names}"
        raise ProbeError(msg)


def read_lake(conn: duckdb.DuckDBPyConnection) -> dict[str, TableRead]:
    """Read every table of the attached DuckLake catalog.

    Args:
        conn: A connection with the catalog attached as ``ducklake``.

    Returns:
        The stand per table, with keys ``lake.<schema>.<table>``.

    Raises:
        ProbeError: A table has a column with the name of the row alias.
        duckdb.Error: A table does not read, for example because a data file is missing.
    """
    refuse_alias_columns(conn.execute(LAKE_ALIAS_COLUMNS, [ROW_ALIAS]).fetchall(), "lake")
    stands: dict[str, TableRead] = {}
    for schema, table in conn.execute(LAKE_TABLES).fetchall():
        reference = f"ducklake.{duckdb_identifier(schema)}.{duckdb_identifier(table)}"
        # The names come from the catalog and are quoted as identifiers. The alias is a constant.
        query = f"SELECT count(*), sum(hash({ROW_ALIAS})::HUGEINT)::VARCHAR FROM {reference} {ROW_ALIAS}"  # noqa: S608
        ((rows, checksum),) = conn.execute(query).fetchall()
        stands[f"lake.{schema}.{table}"] = TableRead(rows=rows, checksum=checksum or EMPTY_CHECKSUM)
    return stands


def read_postgres(conn: psycopg2.extensions.connection, prefix: str) -> dict[str, TableRead]:
    """Read every table outside the system schemas of a PostgreSQL database.

    Args:
        conn: A connection to the database.
        prefix: First part of the keys.

    Returns:
        The stand per table, with keys ``<prefix>.<schema>.<table>``.

    Raises:
        ProbeError: A table has a column with the name of the row alias.
        psycopg2.Error: A table does not read.
    """
    stands: dict[str, TableRead] = {}
    with conn.cursor() as cur:
        cur.execute(POSTGRES_ALIAS_COLUMNS, (ROW_ALIAS,))
        refuse_alias_columns(cur.fetchall(), prefix)
        cur.execute(POSTGRES_TABLES)
        for schema, table in cur.fetchall():
            query = sql.SQL("SELECT count(*), sum(hashtextextended({row}::text, 0)::numeric)::text FROM {table} {row}")
            cur.execute(query.format(row=sql.Identifier(ROW_ALIAS), table=sql.Identifier(schema, table)))
            ((rows, checksum),) = cur.fetchall()
            stands[f"{prefix}.{schema}.{table}"] = TableRead(rows=rows, checksum=checksum or EMPTY_CHECKSUM)
    return stands


def main() -> None:
    """Read all tables and write them to stdout. An unreadable table ends the script before it writes."""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    with closing(get_lake_catalog(LakeSettings()).connect()) as lake:
        tables = read_lake(lake)
    with closing(connect(OdsSettings())) as ods:
        tables |= read_postgres(ods, "ods")
    with closing(psycopg2.connect(SourceSettings().dsn.get_secret_value())) as source:
        tables |= read_postgres(source, "hr")
    logger.info("Read %d tables.", len(tables))
    sys.stdout.write(json.dumps({"tables": tables}) + "\n")


if __name__ == "__main__":
    main()
