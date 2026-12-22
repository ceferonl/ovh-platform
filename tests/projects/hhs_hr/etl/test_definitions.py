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
SILVER_KEYS = {
    dg.AssetKey(["silver", f"hr_{entity}{suffix}"])
    for entity in ("person", "organisation", "employment")
    for suffix in ("", "_rejected")
}
QUARANTINE_KEYS = {dg.AssetKey(["quarantine", f"hr_{entity}"]) for entity in ("person", "organisation", "employment")}
GOLD_KEYS = {dg.AssetKey(["gold", f"hr_{entity}"]) for entity in ("organisation", "contract", "employee")}
PLATINUM_KEYS = {dg.AssetKey(["platinum", "fte_per_ou"])}


def _load_defs() -> dg.Definitions:
    return importlib.reload(importlib.import_module("etl.definitions")).defs


@pytest.fixture
def minimal_env(monkeypatch):
    """Environment that makes the code location loadable without any database."""
    monkeypatch.setenv("HR_SOURCE_DSN", "postgresql://u:p@127.0.0.1:1/none")
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")


def test_graph_holds_all_layers(minimal_env):
    """The loadable definitions hold exactly the bronze, silver, quarantine, gold and platinum keys."""
    defs = _load_defs()

    dg.Definitions.validate_loadable(defs)
    assert (
        set(defs.resolve_asset_graph().get_all_asset_keys())
        == BRONZE_KEYS | SILVER_KEYS | QUARANTINE_KEYS | GOLD_KEYS | PLATINUM_KEYS
    )
    assert {k.asset_key for k in defs.resolve_asset_graph().asset_check_keys} == QUARANTINE_KEYS | {
        dg.AssetKey(["gold", "hr_employee"])
    }


def test_materialize_loads_bronze_rows(source_dsn, ducklake_settings, monkeypatch):
    """Materializing all assets fills bronze.hr_contract with the source rows."""
    monkeypatch.setenv("HR_SOURCE_DSN", source_dsn)
    defs = _load_defs()

    result = dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)

    with closing(psycopg2.connect(source_dsn)) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM contract")
        expected = cur.fetchone()[0]
    with setup_ducklake(ducklake_settings) as conn:
        loaded = conn.execute("SELECT count(*) FROM ducklake.bronze.hr_contract").fetchone()[0]
    events = result.get_asset_materialization_events()
    assert {e.asset_key for e in events} == BRONZE_KEYS | SILVER_KEYS | QUARANTINE_KEYS | GOLD_KEYS | PLATINUM_KEYS
    assert loaded == expected > 0
    assert all(e.materialization.metadata["dlt_load_ids"].value for e in events if e.asset_key in BRONZE_KEYS)
    assert not any(
        "dlt_load_ids" in e.materialization.metadata
        for e in events
        if e.asset_key in SILVER_KEYS | QUARANTINE_KEYS | GOLD_KEYS | PLATINUM_KEYS
    )


def test_assets_opt_out_of_default_io_manager(minimal_env):
    """Each bronze asset carries the io manager key dlt_bronze."""
    graph = _load_defs().resolve_asset_graph()

    assert {graph.get(key).io_manager_key for key in BRONZE_KEYS} == {"dlt_bronze"}
