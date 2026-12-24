"""A read connection to the DuckLake catalog of a test."""

import duckdb

from srdp.io.ducklake import DuckLakeCatalog, DuckLakeSettings, storage_backend_from_env


def connect_lake(settings: DuckLakeSettings) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB connection with the catalog of ``settings`` attached, without tuning options."""
    return DuckLakeCatalog(settings, storage_backend_from_env(settings)).connect()
