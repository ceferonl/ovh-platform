# SPDX-License-Identifier: MPL-2.0
"""Check in the containers of a stack on Iceberg what the login of the apps can change in the lake.

``just check-lake-access refused|allowed`` runs the steps, each one inside a container with its own settings::

    docker exec -i srdp-dagster-code python - prepare < scripts/lake_access_check.py
    docker exec -i srdp-marimo python - attempt refused < scripts/lake_access_check.py

``refused`` is the outcome with authorization on. ``allowed`` is the outcome with authorization off in ``srdp.toml``.
The S3 key of the apps can only read in both cases, so ``INSERT`` never succeeds. The three statements that change
only the catalog show what Lakekeeper itself allows.
"""

import logging
import sys
from collections.abc import Sequence
from typing import Literal, NamedTuple

import duckdb

from srdp.io.lake import LAKE_ALIAS, LakeSettings, get_lake_catalog, table_ref

logger = logging.getLogger(__name__)

Expectation = Literal["refused", "allowed"]

ALLOWED = "allowed"
BY_LAKEKEEPER = "refused by Lakekeeper"
BY_S3_KEY = "refused by the S3 key"

SCHEMA = "access_check"
NEW_SCHEMA = "access_check_new"
TABLE = table_ref([SCHEMA, "orders"])
NEW_TABLE = table_ref([SCHEMA, "by_reader"])
ROWS = [(1,)]


class Action(NamedTuple):
    """A statement that the reader tries, with its outcome per expectation."""

    name: str
    sql: str
    refused: str
    allowed: str


# DROP TABLE goes last, because the other actions use the table.
ACTIONS = (
    Action("SELECT", f"SELECT * FROM {TABLE}", refused=ALLOWED, allowed=ALLOWED),  # noqa: S608  # fixed names
    Action("INSERT", f"INSERT INTO {TABLE} VALUES (2)", refused=BY_S3_KEY, allowed=BY_S3_KEY),  # noqa: S608  # as above
    Action("CREATE TABLE", f"CREATE TABLE {NEW_TABLE} (id INTEGER)", refused=BY_LAKEKEEPER, allowed=ALLOWED),
    Action("CREATE SCHEMA", f"CREATE SCHEMA {LAKE_ALIAS}.{NEW_SCHEMA}", refused=BY_LAKEKEEPER, allowed=ALLOWED),
    Action("DROP TABLE", f"DROP TABLE {TABLE}", refused=BY_LAKEKEEPER, allowed=ALLOWED),
)


def prepare(conn: duckdb.DuckDBPyConnection) -> None:
    """Make the scratch schema with a table of one row, after a cleanup of an earlier run.

    Args:
        conn: A connection of the writer.
    """
    cleanup(conn)
    conn.execute(f"CREATE SCHEMA {LAKE_ALIAS}.{SCHEMA}")
    conn.execute(f"CREATE TABLE {TABLE} AS SELECT 1 AS id")


def attempt(conn: duckdb.DuckDBPyConnection, expected: Expectation) -> bool:
    """Try each action, and log its outcome.

    Args:
        conn: A connection of the reader.
        expected: Whether Lakekeeper must refuse the changes or allow them.

    Returns:
        Whether each action had its expected outcome.
    """
    as_expected = True
    for action in ACTIONS:
        outcome = _outcome(conn, action.sql)
        wanted = action.refused if expected == "refused" else action.allowed
        if outcome == wanted:
            logger.info("%s: %s, as expected", action.name, outcome)
        else:
            logger.error("%s: %s, but expected %s", action.name, outcome, wanted)
            as_expected = False
    return as_expected


def _outcome(conn: duckdb.DuckDBPyConnection, sql: str) -> str:
    """Run a statement, and tell whether it passed or who refused it. Another error gives its first line."""
    try:
        conn.execute(sql).fetchall()
    except duckdb.Error as err:
        text = str(err)
        if "Forbidden_403" in text:
            return BY_LAKEKEEPER
        if "s3://" in text and "HTTP 403" in text:
            return BY_S3_KEY
        return f"failed with {text.partition('\n')[0]}"
    return ALLOWED


def verify(conn: duckdb.DuckDBPyConnection, expected: Expectation) -> bool:
    """Compare what the writer sees after the actions with the expectation, and log it.

    Args:
        conn: A new connection of the writer.
        expected: Whether Lakekeeper must have refused the changes or allowed them.

    Returns:
        Whether the table with its rows, the new table and the new schema are there or gone as expected.
    """
    tables = _tables(conn, SCHEMA)
    rows = conn.execute(f"SELECT * FROM {TABLE}").fetchall() if TABLE in tables else None  # noqa: S608  # fixed names
    found = (rows, NEW_TABLE in tables, _schema_exists(conn, NEW_SCHEMA))
    wanted = (ROWS, False, False) if expected == "refused" else (None, True, True)
    if found == wanted:
        logger.info("The writer sees the expected tables and schemas.")
        return True
    logger.error("The writer sees (rows, new table, new schema) %s, but expected %s", found, wanted)
    return False


def cleanup(conn: duckdb.DuckDBPyConnection) -> None:
    """Drop both scratch schemas with their tables. The few small files of the tables stay in the bucket.

    Args:
        conn: A connection of the writer.
    """
    for schema in (SCHEMA, NEW_SCHEMA):
        for table in _tables(conn, schema):
            conn.execute(f"DROP TABLE {table}")
        if _schema_exists(conn, schema):
            conn.execute(f"DROP SCHEMA {LAKE_ALIAS}.{schema}")


def _tables(conn: duckdb.DuckDBPyConnection, schema: str) -> set[str]:
    """Return the references of the tables in a schema of the lake."""
    query = "SELECT table_name FROM duckdb_tables() WHERE database_name = ? AND schema_name = ?"
    return {table_ref([schema, name]) for (name,) in conn.execute(query, [LAKE_ALIAS, schema]).fetchall()}


def _schema_exists(conn: duckdb.DuckDBPyConnection, schema: str) -> bool:
    """Tell whether the lake has a schema."""
    query = "SELECT count(*) FROM duckdb_schemas() WHERE database_name = ? AND schema_name = ?"
    return conn.execute(query, [LAKE_ALIAS, schema]).fetchall() != [(0,)]


def run_step(step: str, expected: Expectation | None) -> bool:
    """Run one step on the lake that the settings of the container name.

    Args:
        step: The name of the step.
        expected: The expectation, for `attempt` and `verify`.

    Returns:
        Whether the step had its expected outcome.
    """
    with get_lake_catalog(LakeSettings()).connect() as conn:
        if expected is not None:
            return attempt(conn, expected) if step == "attempt" else verify(conn, expected)
        prepare(conn) if step == "prepare" else cleanup(conn)
    return True


def _parse(argv: Sequence[str]) -> tuple[str, Expectation | None] | None:
    """Return the step and the expectation, or None for wrong arguments."""
    match argv:
        case ["prepare" | "cleanup" as step]:
            return step, None
        case ["attempt" | "verify" as step, ("refused" | "allowed") as expected]:
            return step, expected
    return None


def main(argv: Sequence[str]) -> int:
    """Run a step.

    Args:
        argv: The step, and for `attempt` and `verify` the expectation.

    Returns:
        The exit code: 0 for the expected outcome, 1 for another outcome or an error, 2 for wrong arguments.
    """
    arguments = _parse(argv)
    if arguments is None:
        logger.error("Use: prepare | attempt EXPECTED | verify EXPECTED | cleanup, with refused or allowed")
        return 2
    lake_format = LakeSettings().format
    if lake_format != "iceberg":
        logger.error("LAKE_FORMAT is %s, and only iceberg has privileges to check.", lake_format)
        return 1
    try:
        return 0 if run_step(*arguments) else 1
    except duckdb.Error as err:
        # Only the first line, because the rest can repeat the statement.
        logger.error("%s failed: %s", arguments[0], str(err).partition("\n")[0])  # noqa: TRY400
        return 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("srdp").setLevel(logging.WARNING)
    sys.exit(main(sys.argv[1:]))
