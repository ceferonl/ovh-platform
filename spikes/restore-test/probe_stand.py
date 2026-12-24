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

# ty does not search projects/, where these two packages live.
from etl.ods import OdsSettings, connect  # ty: ignore[import-not-found]
from seed.settings import SourceSettings  # ty: ignore[import-not-found]
from srdp.io.ducklake import setup_ducklake

logger = logging.getLogger("probe_stand")

EMPTY_CHECKSUM = "0"
LAKE_TABLES = """
SELECT schema_name, table_name FROM duckdb_tables() WHERE database_name = 'ducklake' ORDER BY ALL
"""
POSTGRES_TABLES = """
SELECT schemaname, tablename FROM pg_tables
WHERE schemaname <> 'information_schema' AND NOT starts_with(schemaname, 'pg_') ORDER BY 1, 2
"""


class TableRead(TypedDict):
    """Row count and checksum of one table, in the form of ``rt_stand.TableStand``."""

    rows: int
    checksum: str


def duckdb_identifier(name: str) -> str:
    """Quote a name as a DuckDB identifier."""
    escaped = name.replace('"', '""')
    return f'"{escaped}"'


def read_lake(conn: duckdb.DuckDBPyConnection) -> dict[str, TableRead]:
    """Read every table of the attached DuckLake catalog.

    Args:
        conn: A connection with the catalog attached as ``ducklake``.

    Returns:
        The stand per table, with keys ``lake.<schema>.<table>``.

    Raises:
        duckdb.Error: A table does not read, for example because a data file is missing.
    """
    stands: dict[str, TableRead] = {}
    for schema, table in conn.execute(LAKE_TABLES).fetchall():
        reference = f"ducklake.{duckdb_identifier(schema)}.{duckdb_identifier(table)}"
        # The names come from the catalog and are quoted as identifiers.
        query = f"SELECT count(*), sum(hash(t)::HUGEINT)::VARCHAR FROM {reference} t"  # noqa: S608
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
        psycopg2.Error: A table does not read.
    """
    stands: dict[str, TableRead] = {}
    with conn.cursor() as cur:
        cur.execute(POSTGRES_TABLES)
        for schema, table in cur.fetchall():
            query = sql.SQL("SELECT count(*), sum(hashtextextended(t::text, 0)::numeric)::text FROM {} t")
            cur.execute(query.format(sql.Identifier(schema, table)))
            ((rows, checksum),) = cur.fetchall()
            stands[f"{prefix}.{schema}.{table}"] = TableRead(rows=rows, checksum=checksum or EMPTY_CHECKSUM)
    return stands


def main() -> None:
    """Read all tables and write them to stdout. An unreadable table ends the script before it writes."""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    with closing(setup_ducklake()) as lake:
        tables = read_lake(lake)
    with closing(connect(OdsSettings())) as ods:
        tables |= read_postgres(ods, "ods")
    with closing(psycopg2.connect(SourceSettings().dsn.get_secret_value())) as source:
        tables |= read_postgres(source, "hr")
    logger.info("Read %d tables.", len(tables))
    sys.stdout.write(json.dumps({"tables": tables}) + "\n")


if __name__ == "__main__":
    main()
