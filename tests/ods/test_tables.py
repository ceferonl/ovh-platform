"""The ODS projection: type mapping, checksum and the write to a real Postgres."""

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

import polars as pl
import psycopg2
import pytest

from srdp.ods.tables import OdsTable, checksum, pg_type, project, read_table

if TYPE_CHECKING:
    from tests.conftest import Postgres

COLUMNS = ("id", "name", "fte", "start", "changed")
TABLE = OdsTable(name="person", key="id", columns=COLUMNS)
SCHEMA = pl.Schema(
    {
        "id": pl.String,
        "name": pl.String,
        "fte": pl.Decimal(5, 4),
        "start": pl.Date,
        "changed": pl.Datetime("us", "UTC"),
    }
)


def _rows(*items: tuple[str, str | None]) -> pl.DataFrame:
    return pl.DataFrame(
        [
            (i, name, Decimal("0.8000"), date(2024, 1, 2), datetime(2024, 3, 4, 5, 6, 7, tzinfo=UTC))
            for i, name in items
        ],
        schema=SCHEMA,
        orient="row",
    )


@pytest.fixture
def ods_cursor(postgres: "Postgres") -> Iterator[tuple[psycopg2.extensions.connection, psycopg2.extensions.cursor]]:
    """A cursor on a new empty database, without autocommit."""
    database = f"ods_{uuid.uuid4().hex[:8]}"
    postgres.createdb(database)
    conn = psycopg2.connect(host="127.0.0.1", port=postgres.port, dbname=database, user="postgres", password="pw")  # noqa: S106
    try:
        with conn.cursor() as cur:
            yield conn, cur
    finally:
        conn.close()


def test_pg_type_maps_known_dtypes() -> None:
    """Every supported dtype maps to its Postgres type."""
    assert pg_type(pl.String()) == "TEXT"
    assert pg_type(pl.Int64()) == "BIGINT"
    assert pg_type(pl.Int32()) == "INTEGER"
    assert pg_type(pl.Float64()) == "DOUBLE PRECISION"
    assert pg_type(pl.Boolean()) == "BOOLEAN"
    assert pg_type(pl.Date()) == "DATE"
    assert pg_type(pl.Datetime("us", "UTC")) == "TIMESTAMPTZ"
    assert pg_type(pl.Datetime("us")) == "TIMESTAMP"
    assert pg_type(pl.Decimal(5, 4)) == "NUMERIC(5, 4)"


def test_pg_type_rejects_unknown() -> None:
    """A list dtype raises a TypeError that names the dtype."""
    with pytest.raises(TypeError, match="List"):
        pg_type(pl.List(pl.String()))


def test_table_rejects_key_outside_columns() -> None:
    """A key that is not a column fails at the boundary."""
    with pytest.raises(ValueError, match="key"):
        OdsTable(name="person", key="missing", columns=COLUMNS)


def test_checksum_ignores_row_order() -> None:
    """The same rows in another order give the same checksum."""
    rows = _rows(("a", "x"), ("b", "y"), ("c", None))
    assert checksum(rows, "id") == checksum(rows.reverse(), "id")


def test_checksum_sees_a_changed_value() -> None:
    """One different value gives another checksum."""
    assert checksum(_rows(("a", "x")), "id") != checksum(_rows(("a", "y")), "id")


def test_checksum_tells_null_from_empty() -> None:
    """A null and an empty string give different checksums."""
    assert checksum(_rows(("a", None)), "id") != checksum(_rows(("a", "")), "id")


def test_project_writes_current_rows(ods_cursor) -> None:
    """The rows come back from the ODS as they went in."""
    conn, cur = ods_cursor
    rows = _rows(("a", "x"), ("b", "y"))
    project(cur, TABLE, rows)
    conn.commit()
    assert read_table(cur, TABLE, rows.schema).sort("id").equals(rows.sort("id"))


def test_project_keeps_null_and_empty(ods_cursor) -> None:
    """A null stays null and an empty string stays empty."""
    conn, cur = ods_cursor
    rows = _rows(("a", None), ("b", ""), ("c", "\\N"))
    project(cur, TABLE, rows)
    conn.commit()
    cur.execute("SELECT id, name FROM person ORDER BY id")
    assert cur.fetchall() == [("a", None), ("b", ""), ("c", "\\N")]


def test_project_deletes_stale_rows(ods_cursor) -> None:
    """A row that is not in the second run is gone from the ODS."""
    conn, cur = ods_cursor
    project(cur, TABLE, _rows(("a", "x"), ("b", "y")))
    conn.commit()
    project(cur, TABLE, _rows(("a", "x")))
    conn.commit()
    cur.execute("SELECT id FROM person")
    assert cur.fetchall() == [("a",)]


def test_project_updates_changed_rows(ods_cursor) -> None:
    """A changed value replaces the old one."""
    conn, cur = ods_cursor
    project(cur, TABLE, _rows(("a", "x")))
    conn.commit()
    project(cur, TABLE, _rows(("a", "z")))
    conn.commit()
    cur.execute("SELECT name FROM person")
    assert cur.fetchall() == [("z",)]


def test_project_twice_is_stable(ods_cursor) -> None:
    """The same input twice gives the same table and checksum."""
    conn, cur = ods_cursor
    rows = _rows(("a", "x"), ("b", None), ("c", ""))
    project(cur, TABLE, rows)
    conn.commit()
    first = checksum(read_table(cur, TABLE, rows.schema), "id")
    project(cur, TABLE, rows)
    conn.commit()
    assert checksum(read_table(cur, TABLE, rows.schema), "id") == first == checksum(rows, "id")
