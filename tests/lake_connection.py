"""Connection to the DuckLake catalog of a test, and the files of its lake."""

from datetime import timedelta
from pathlib import Path
from uuid import UUID

import duckdb

from srdp.io.ducklake import DuckLakeCatalog, DuckLakeSettings, storage_backend_from_env

METADATA = "__ducklake_metadata_ducklake"
UUID7_TIME_SHIFT = 80  # the first 48 of the 128 bits hold milliseconds


def connect_lake(settings: DuckLakeSettings) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB connection with the catalog of ``settings`` attached, without tuning options."""
    return DuckLakeCatalog(settings, storage_backend_from_env(settings)).connect()


def _files(tmp_path: Path) -> set[str]:
    """Names of the Parquet files of the lake under ``tmp_path``."""
    return {path.name for path in (tmp_path / "lake").rglob("*.parquet")}


def _catalog_files(conn: duckdb.DuckDBPyConnection) -> set[str]:
    """Names of the data and delete files that the catalog refers to."""
    rows = conn.execute(
        f"SELECT path FROM {METADATA}.ducklake_data_file UNION ALL SELECT path FROM {METADATA}.ducklake_delete_file"
    ).fetchall()
    return {Path(row[0]).name for row in rows}


def _age_catalog(conn: duckdb.DuckDBPyConnection, age: timedelta) -> None:
    """Move the creation time in the UUIDv7 of the schema ``main`` back by ``age``."""
    where = "WHERE schema_name = 'main'"
    row = conn.execute(f"SELECT schema_uuid FROM {METADATA}.ducklake_schema {where}").fetchone()
    assert row
    older = UUID(int=row[0].int - (age // timedelta(milliseconds=1) << UUID7_TIME_SHIFT))
    conn.execute(f"UPDATE {METADATA}.ducklake_schema SET schema_uuid = ?::UUID {where}", [str(older)])
