"""Check and change the data path that the DuckLake catalog of dev stores.

Run through stdin in the pod ``hr``: ``python - check`` or ``python - set <old> <new>``.
The catalog and its login come from the ``DUCKLAKE_*`` environment variables of the pod.
"""

import logging
import sys
from collections.abc import Sequence
from typing import NamedTuple, Protocol

import psycopg2

from srdp.io.ducklake import DuckLakeSettings

logger = logging.getLogger("padc_catalog_path")

PATH_TABLES = (
    "ducklake_schema",
    "ducklake_table",
    "ducklake_data_file",
    "ducklake_delete_file",
    "ducklake_files_scheduled_for_deletion",
)


class PathRow(NamedTuple):
    """One stored path of a catalog table."""

    table: str
    path: str
    relative: bool


class Cursor(Protocol):
    """The part of a psycopg2 cursor that this module uses."""

    @property
    def rowcount(self) -> int:
        """The number of rows of the last statement."""
        ...

    def execute(self, query: str, params: Sequence[str] = ()) -> None:
        """Run one statement."""
        ...

    def fetchall(self) -> list[tuple[str, ...]]:
        """Return the rows of the last statement."""
        ...


def find_absolute(rows: Sequence[PathRow]) -> list[str]:
    """Return ``<table>: <path>`` for every row whose path is not relative."""
    return [f"{row.table}: {row.path}" for row in rows if not row.relative]


def next_data_path(stored: str, old: str, new: str) -> str | None:
    """Return the data path to write.

    Args:
        stored: The data path in the catalog.
        old: The data path that the catalog must have now.
        new: The data path that the catalog must get. It ends in ``/``.

    Returns:
        ``new``, or None when the catalog has it already.

    Raises:
        ValueError: ``new`` does not end in ``/``, or ``stored`` is neither ``old`` nor ``new``.
    """
    if not new.endswith("/"):
        msg = f"the new data path {new!r} must end in /"
        raise ValueError(msg)
    if stored == new:
        return None
    if stored != old:
        msg = f"the catalog stores data_path {stored!r}, expected {old!r} or {new!r}"
        raise ValueError(msg)
    return new


def check(cursor: Cursor) -> str:
    """Log the stored data path and check that no stored path is absolute.

    Args:
        cursor: A cursor on the catalog database.

    Returns:
        The stored data path.

    Raises:
        RuntimeError: The catalog does not have one ``data_path`` row.
        ValueError: A stored path is absolute.
    """
    cursor.execute("SELECT value FROM ducklake_metadata WHERE key = %s", ["data_path"])
    values = cursor.fetchall()
    if len(values) != 1:
        msg = f"expected one data_path row, found {len(values)}"
        raise RuntimeError(msg)
    stored = str(values[0][0])
    logger.info("data_path: %s", stored)
    rows: list[PathRow] = []
    for table in PATH_TABLES:
        cursor.execute(f"SELECT path, path_is_relative FROM {table}")  # noqa: S608  # the names are constants
        rows += [PathRow(table, str(path), bool(relative)) for path, relative in cursor.fetchall()]
    absolute = find_absolute(rows)
    if absolute:
        msg = f"{len(absolute)} absolute paths: {absolute}"
        raise ValueError(msg)
    logger.info("%s stored paths, all relative", len(rows))
    return stored


def set_data_path(cursor: Cursor, old: str, new: str) -> None:
    """Check the catalog and change its data path from ``old`` to ``new``.

    Args:
        cursor: A cursor on the catalog database, in one transaction.
        old: The data path that the catalog must have now.
        new: The data path that the catalog must get.

    Raises:
        RuntimeError: The catalog does not have one ``data_path`` row, or the update changes another number.
        ValueError: A stored path is absolute, or the stored data path is unknown.
    """
    value = next_data_path(check(cursor), old, new)
    if value is None:
        logger.info("data_path is already %s, nothing changed", new)
        return
    cursor.execute("UPDATE ducklake_metadata SET value = %s WHERE key = %s", [value, "data_path"])
    if cursor.rowcount != 1:
        msg = f"the update of data_path changed {cursor.rowcount} rows, expected 1"
        raise RuntimeError(msg)
    logger.info("data_path set to %s", value)


def main(argv: list[str]) -> None:
    """Run ``check`` or ``set <old> <new>`` on the catalog of the ``DUCKLAKE_*`` environment."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    match argv:
        case ["check"] | ["set", _, _]:
            command = argv[0]
        case _:
            msg = "usage: padc_catalog_path check | set <old> <new>"
            raise SystemExit(msg)
    try:
        settings = DuckLakeSettings()
        connection = psycopg2.connect(
            host=settings.pg_host,
            port=settings.pg_port,
            user=settings.pg_user,
            password=settings.pg_password,
            dbname=settings.pg_db,
        )
        try:
            # The connection block is one transaction: an error rolls the update back.
            with connection, connection.cursor() as cursor:
                if command == "check":
                    check(cursor)
                else:
                    set_data_path(cursor, argv[1], argv[2])
        finally:
            connection.close()
    except Exception as err:  # noqa: BLE001
        # Edge of the CLI: any failure must end as one message and exit code 1.
        msg = f"padc_catalog_path {command} failed: {type(err).__name__}: {err}"
        raise SystemExit(msg) from None


if __name__ == "__main__":
    main(sys.argv[1:])
