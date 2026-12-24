from typing import NamedTuple
from unittest.mock import MagicMock

import duckdb
import polars as pl
import pytest
from dagster import build_init_resource_context, build_input_context, build_output_context

from srdp.io.ducklake import DuckLakeCatalog, ducklake_catalog_from_env
from srdp.io.io_manager import LakeIOManager, lake_io_manager
from srdp.io.lake import LakeCatalog, LakeSettings, get_lake_catalog


class Lake(NamedTuple):
    """A catalog with its writer connection and IO manager."""

    catalog: LakeCatalog
    conn: duckdb.DuckDBPyConnection
    manager: LakeIOManager


@pytest.fixture
def lake(ducklake_env):
    """A writer connection on a fresh DuckLake catalog, with its IO manager."""
    catalog = ducklake_catalog_from_env()
    conn = catalog.connect(writer=True)
    yield Lake(catalog, conn, LakeIOManager(catalog, conn))
    conn.close()


def write(lake: Lake, schema: str, table: str, rows: int) -> None:
    """Write a frame of ``rows`` rows through the IO manager."""
    context = build_output_context(asset_key=[schema, table])
    lake.manager.handle_output(context, pl.DataFrame({"id": list(range(rows))}))


def test_factory_returns_ducklake_catalog(ducklake_env):
    """The factory picks DuckLakeCatalog for ducklake."""
    assert isinstance(get_lake_catalog(LakeSettings(_env_file=None)), DuckLakeCatalog)


def tuned_compression(conn: duckdb.DuckDBPyConnection) -> list[tuple[str]]:
    """Read the ``parquet_compression`` option that the catalog holds."""
    return conn.execute("SELECT value FROM ducklake.options() WHERE option_name = 'parquet_compression'").fetchall()


def test_only_writer_applies_tuning(monkeypatch, ducklake_env):
    """connect() leaves the tuning options alone, connect(writer=True) writes them to the lake."""
    monkeypatch.setenv("DUCKLAKE_PARQUET_COMPRESSION", "zstd")
    catalog = ducklake_catalog_from_env()

    with catalog.connect() as conn:
        assert tuned_compression(conn) == []
    with catalog.connect(writer=True) as conn:
        assert tuned_compression(conn) == [("zstd",)]


def test_io_manager_connects_as_writer(monkeypatch, ducklake_env):
    """lake_io_manager writes the tuning options to the lake."""
    monkeypatch.setenv("DUCKLAKE_PARQUET_COMPRESSION", "zstd")

    lake_io_manager(build_init_resource_context())

    with ducklake_catalog_from_env().connect() as conn:
        assert tuned_compression(conn) == [("zstd",)]


def test_output_metadata_has_rows_and_nulls(lake):
    """handle_output reports the row count and the null counts."""
    context = build_output_context(asset_key=["silver", "t"])
    lake.manager.handle_output(context, pl.DataFrame({"id": [1, None, 3]}))

    metadata = context.get_logged_metadata()
    assert metadata["dagster/row_count"].value == 3
    assert metadata["null_counts"].value == {"id": 1}


def test_load_input_returns_lazy_frame(lake):
    """load_input reads the written table as a LazyFrame."""
    write(lake, "silver", "t", rows=2)

    frame = lake.manager.load_input(build_input_context(upstream_output=None, asset_key=["silver", "t"]))

    assert isinstance(frame, pl.LazyFrame)
    assert frame.collect().height == 2


def test_versions_since_schema_creation(lake):
    """table_versions skips versions from before the last CREATE SCHEMA."""
    write(lake, "platinum", "t", rows=1)
    write(lake, "platinum", "t", rows=2)
    lake.catalog.drop_schemas(lake.conn, ["platinum"])
    write(lake, "platinum", "t", rows=3)

    assert len(lake.catalog.table_versions(lake.conn, "platinum", "t", 10)) == 1


def test_versions_newest_first_and_limited(lake):
    """table_versions returns the newest version first and honours the limit."""
    write(lake, "platinum", "t", rows=1)
    write(lake, "platinum", "t", rows=2)

    versions = lake.catalog.table_versions(lake.conn, "platinum", "t", 1)

    assert len(versions) == 1
    assert versions[0].snapshot_id == max(
        v.snapshot_id for v in lake.catalog.table_versions(lake.conn, "platinum", "t", 10)
    )


def test_manager_asks_the_catalog_to_write():
    """handle_output ensures the schema and replaces the table through the catalog."""
    catalog = MagicMock(spec=LakeCatalog)
    conn = MagicMock()
    conn.sql.return_value.fetchall.side_effect = [[("id", "BIGINT")], [(1,)], [(0,)]]

    LakeIOManager(catalog, conn).handle_output(build_output_context(asset_key=["raw", "t"]), pl.DataFrame({"id": [1]}))

    catalog.ensure_schema.assert_called_once_with(conn, "raw")
    catalog.replace_table.assert_called_once_with(conn, "ducklake.raw.t", "_data")
