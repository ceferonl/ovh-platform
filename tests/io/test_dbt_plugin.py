import re
import threading
from concurrent.futures import ThreadPoolExecutor

import duckdb
import pytest
from dbt.adapters.duckdb.plugins import BasePlugin


def test_dbt_connection_gets_the_s3_secret_and_the_attached_lake(monkeypatch, ducklake_env):
    for key, value in {
        "STORAGE_BACKEND": "s3",
        "S3_BUCKET": "lake",
        "S3_PREFIX": "dev",
        "S3_ENDPOINT": "garage:3900",
        "S3_URL_STYLE": "path",
        "S3_REGION": "garage",
        "S3_USE_SSL": "false",
        "S3_KEY_ID": "WRITER",
        "S3_SECRET": "writer-secret",
    }.items():
        monkeypatch.setenv(f"DUCKLAKE_{key}", value)
    plugin = BasePlugin.create("srdp.io.dbt_plugin")
    conn = duckdb.connect()

    plugin.configure_connection(conn)

    [(scope, secret)] = conn.execute("SELECT scope, secret_string FROM duckdb_secrets() WHERE type = 's3'").fetchall()
    assert scope == ["s3://lake/dev/"]
    assert "key_id=WRITER" in secret
    [(data_path,)] = conn.execute("SELECT value FROM ducklake.options() WHERE option_name = 'data_path'").fetchall()
    assert data_path == "s3://lake/dev/"


def test_dbt_on_local_storage_needs_no_s3_secret(ducklake_env, tmp_path):
    plugin = BasePlugin.create("srdp.io.dbt_plugin")
    conn = duckdb.connect()

    plugin.configure_connection(conn)

    assert conn.execute("SELECT type FROM duckdb_secrets()").fetchall() == [("postgres",)]
    [(data_path,)] = conn.execute("SELECT value FROM ducklake.options() WHERE option_name = 'data_path'").fetchall()
    assert data_path.rstrip("/") == str(tmp_path / "lake")


def test_dbt_connection_attaches_as_writer(monkeypatch, ducklake_env):
    """The plugin writes the tuning options to the lake, because dbt models write tables."""
    monkeypatch.setenv("DUCKLAKE_PARQUET_COMPRESSION", "zstd")
    conn = duckdb.connect()

    BasePlugin.create("srdp.io.dbt_plugin").configure_connection(conn)

    query = "SELECT value FROM ducklake.options() WHERE option_name = 'parquet_compression'"
    assert conn.execute(query).fetchall() == [("zstd",)]


def test_dbt_connections_racing_to_set_up_a_new_catalog_all_attach(ducklake_env, tmp_path):
    """A dbt run next to Dagster, or a second dbt run, can make the first ATTACH of a new catalog at the same moment."""
    racers = 4
    start = threading.Barrier(racers)
    conns = [duckdb.connect() for _ in range(racers)]

    def attach(conn: duckdb.DuckDBPyConnection) -> None:
        start.wait()
        BasePlugin.create("srdp.io.dbt_plugin").configure_connection(conn)

    with ThreadPoolExecutor(racers) as pool:
        list(pool.map(attach, conns))

    for conn in conns:
        [(data_path,)] = conn.execute("SELECT value FROM ducklake.options() WHERE option_name = 'data_path'").fetchall()
        assert data_path.rstrip("/") == str(tmp_path / "lake")


def test_dbt_plugin_refuses_iceberg(monkeypatch):
    """On Iceberg the plugin stops before it attaches, and the error names the setting to change."""
    monkeypatch.setenv("LAKE_FORMAT", "iceberg")
    message = (
        "dbt-duckdb cannot run on Iceberg: it builds tables with a temp table, a rename and a drop. "
        "Set LAKE_FORMAT=ducklake for dbt."
    )

    with pytest.raises(NotImplementedError, match=f"^{re.escape(message)}$"):
        BasePlugin.create("srdp.io.dbt_plugin").configure_connection(duckdb.connect())
