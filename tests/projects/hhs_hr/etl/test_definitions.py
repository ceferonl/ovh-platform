import importlib
from contextlib import closing

import dagster as dg
import psycopg2
import pytest

from srdp.io.ducklake import setup_ducklake

BRONZE_KEYS = {
    dg.AssetKey(["bronze", "hr_organisation_unit"]),
    dg.AssetKey(["bronze", "hr_employee"]),
    dg.AssetKey(["bronze", "hr_contract"]),
}


def _load_defs() -> dg.Definitions:
    return importlib.reload(importlib.import_module("etl.definitions")).defs


@pytest.fixture
def minimal_env(monkeypatch):
    """Environment that makes the code location loadable without any database."""
    monkeypatch.setenv("HR_SOURCE_DSN", "postgresql://u:p@127.0.0.1:1/none")
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")


def test_graph_holds_three_bronze_assets(minimal_env):
    """The loadable definitions hold exactly the three bronze keys."""
    defs = _load_defs()

    dg.Definitions.validate_loadable(defs)
    assert set(defs.resolve_asset_graph().get_all_asset_keys()) == BRONZE_KEYS


def test_materialize_loads_bronze_rows(source_dsn, ducklake_settings, monkeypatch):
    """Materializing the multi-asset fills bronze.hr_contract with the source rows."""
    monkeypatch.setenv("HR_SOURCE_DSN", source_dsn)
    defs = _load_defs()

    result = dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)

    with closing(psycopg2.connect(source_dsn)) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM contract")
        expected = cur.fetchone()[0]
    with setup_ducklake(ducklake_settings) as conn:
        loaded = conn.execute("SELECT count(*) FROM ducklake.bronze.hr_contract").fetchone()[0]
    assert {e.asset_key for e in result.get_asset_materialization_events()} == BRONZE_KEYS
    assert loaded == expected > 0
    for event in result.get_asset_materialization_events():
        assert event.materialization.metadata["dlt_load_ids"].value


def test_assets_opt_out_of_default_io_manager(minimal_env):
    """Each bronze asset carries the io manager key dlt_bronze."""
    graph = _load_defs().resolve_asset_graph()

    assert {graph.get(key).io_manager_key for key in BRONZE_KEYS} == {"dlt_bronze"}
