import importlib
from contextlib import closing

import dagster as dg
import psycopg2
import pytest
from tests.delivery.fakes import FakeConsumer
from tests.lake_connection import connect_lake

from etl.uc3 import UC3_ROUTE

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
ODS_KEYS = {dg.AssetKey("gold_ods")}
CDC_KEYS = {
    dg.AssetKey([layer, f"hr_cdc_{table}"])
    for layer in ("bronze", "silver")
    for table in ("organisation_unit", "employee", "contract")
}
LINK_KEYS = {dg.AssetKey(["silver", "hr_employment_linked"]), dg.AssetKey(["silver", "hr_employment_unlinked"])}


def _load_defs() -> dg.Definitions:
    return importlib.reload(importlib.import_module("etl.definitions")).defs


def test_graph_holds_all_layers(minimal_env):
    """The loadable definitions hold exactly the bronze, silver, quarantine, gold and platinum keys."""
    defs = _load_defs()

    dg.Definitions.validate_loadable(defs)
    assert (
        set(defs.resolve_asset_graph().get_all_asset_keys())
        == BRONZE_KEYS | SILVER_KEYS | QUARANTINE_KEYS | GOLD_KEYS | PLATINUM_KEYS | ODS_KEYS
    )
    check_keys = defs.resolve_asset_graph().asset_check_keys
    assert {k.asset_key for k in check_keys} == QUARANTINE_KEYS | GOLD_KEYS | PLATINUM_KEYS | ODS_KEYS
    assert dg.AssetCheckKey(dg.AssetKey("gold_ods"), "ods_matches_gold") in check_keys
    freshness = {k for k in check_keys if k.name == "freshness_check"}
    assert {k.asset_key for k in freshness} == GOLD_KEYS | PLATINUM_KEYS


def test_materialize_loads_bronze_rows(source_dsn, ducklake_settings, monkeypatch):
    """Materializing all assets fills bronze.hr_contract with the source rows."""
    monkeypatch.setenv("HR_SOURCE_DSN", source_dsn)
    defs = _load_defs()

    result = dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)

    with closing(psycopg2.connect(source_dsn)) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM contract")
        expected = cur.fetchone()[0]
    with connect_lake(ducklake_settings) as conn:
        loaded = conn.execute("SELECT count(*) FROM ducklake.bronze.hr_contract").fetchone()[0]
    events = result.get_asset_materialization_events()
    assert {e.asset_key for e in events} == (
        BRONZE_KEYS | SILVER_KEYS | QUARANTINE_KEYS | GOLD_KEYS | PLATINUM_KEYS | ODS_KEYS
    )
    assert loaded == expected > 0
    assert all(e.materialization.metadata["dlt_load_ids"].value for e in events if e.asset_key in BRONZE_KEYS)
    assert not any(
        "dlt_load_ids" in e.materialization.metadata
        for e in events
        if e.asset_key in SILVER_KEYS | QUARANTINE_KEYS | GOLD_KEYS | PLATINUM_KEYS | ODS_KEYS
    )


def test_assets_opt_out_of_default_io_manager(minimal_env):
    """Each bronze asset carries the io manager key dlt_bronze."""
    graph = _load_defs().resolve_asset_graph()

    assert {graph.get(key).io_manager_key for key in BRONZE_KEYS} == {"dlt_bronze"}


def test_chain_job_selects_gold_ods(minimal_env):
    """The chain job runs gold_ods and its check ods_matches_gold."""
    job = _load_defs().resolve_job_def("chain_job")

    assert dg.AssetKey("gold_ods") in job.asset_layer.executable_asset_keys
    check_key = dg.AssetCheckKey(dg.AssetKey("gold_ods"), "ods_matches_gold")
    assert job.asset_layer.get_op_output_handle(check_key)


def test_gold_ods_opts_out_of_default_io_manager(minimal_env):
    """gold_ods carries the io manager key gold_ods_postgres."""
    graph = _load_defs().resolve_asset_graph()

    assert graph.get(dg.AssetKey("gold_ods")).io_manager_key == "gold_ods_postgres"


def test_pad_d_holds_its_own_route(cdc_env):
    """With the broker the graph holds the CDC route and no bronze.hr_<table>."""
    defs = _load_defs()
    dg.Definitions.validate_loadable(defs)
    assert set(defs.resolve_asset_graph().get_all_asset_keys()) == (
        CDC_KEYS | SILVER_KEYS | LINK_KEYS | QUARANTINE_KEYS | GOLD_KEYS | PLATINUM_KEYS | ODS_KEYS
    )


def _sensor_names(defs: dg.Definitions) -> set[str]:
    return {sensor.name for sensor in defs.sensors or []}


def test_uc3_off_without_event_servers(minimal_env):
    """Without UC3_EVENTS_BOOTSTRAP_SERVERS the location has no UC3 assets or sensors."""
    defs = _load_defs()

    keys = set(defs.resolve_asset_graph().get_all_asset_keys())
    assert not {UC3_ROUTE.api_asset_key, UC3_ROUTE.delivery_asset_key} & keys
    assert not {"uc3_delivery_sensor", "uc3_lineage_sensor"} & _sensor_names(defs)


@pytest.mark.filterwarnings("ignore:Initializing OpenLineageClient with url:DeprecationWarning")
def test_uc3_on_with_integration_env(uc3_env):
    """With the pad D variables the location has both assets and both sensors, outside the chain job."""
    defs = _load_defs()

    dg.Definitions.validate_loadable(defs)
    keys = set(defs.resolve_asset_graph().get_all_asset_keys())
    chain_job_keys = defs.resolve_job_def("chain_job").asset_layer.executable_asset_keys
    assert {UC3_ROUTE.api_asset_key, UC3_ROUTE.delivery_asset_key} <= keys
    assert {"uc3_delivery_sensor", "uc3_lineage_sensor"} <= _sensor_names(defs)
    assert UC3_ROUTE.delivery_asset_key not in chain_job_keys
    assert UC3_ROUTE.api_asset_key not in chain_job_keys


@pytest.mark.filterwarnings("ignore:Initializing OpenLineageClient with url:DeprecationWarning")
def test_sensors_get_lake_namespace(uc3_env, monkeypatch):
    """Each sensor that emits lineage receives the namespace of the lake format."""
    received: dict[str, str] = {}

    def record(path: str) -> None:
        module_name, name = path.rsplit(".", 1)
        real = getattr(importlib.import_module(module_name), name)

        def spy(*args):
            received[name] = args[-1]
            return real(*args)

        monkeypatch.setattr(path, spy)

    record("srdp.lineage.sensor.make_lineage_sensor")
    record("srdp.openmetadata.sensor.make_openmetadata_sensor")
    record("srdp.delivery.lineage_sensor.make_delivery_lineage_sensor")
    monkeypatch.setattr("srdp.io.lake.lineage_namespace", lambda _format: "sentinel")
    monkeypatch.setenv("OPENMETADATA_ENABLED", "true")
    monkeypatch.setenv("OPENMETADATA_URL", "http://om.invalid:8585")
    monkeypatch.setenv("OPENMETADATA_ADMIN_PASSWORD", "synthetic")

    _load_defs()

    assert received == {
        "make_lineage_sensor": "sentinel",
        "make_openmetadata_sensor": "sentinel",
        "make_delivery_lineage_sensor": "sentinel",
    }


@pytest.mark.filterwarnings("ignore:Initializing OpenLineageClient with url:DeprecationWarning")
def test_uc3_sensor_consumer_group(uc3_env, monkeypatch, dagster_instance):
    """The delivery sensor of the definitions joins the Kafka group uc3-delivery-sensor."""
    groups: list[str] = []

    def open_consumer(config: dict[str, str]) -> FakeConsumer:
        groups.append(config["group.id"])
        return FakeConsumer()

    monkeypatch.setattr("confluent_kafka.Consumer", open_consumer)
    sensor = _load_defs().resolve_sensor_def("uc3_delivery_sensor")

    sensor(dg.build_sensor_context(instance=dagster_instance))

    assert groups == ["uc3-delivery-sensor"]


def _definition_names(env: str, request: pytest.FixtureRequest) -> list[str]:
    """Names of the jobs, schedules and sensors of the location, with every opt-in sensor on."""
    request.getfixturevalue(env)
    monkeypatch: pytest.MonkeyPatch = request.getfixturevalue("monkeypatch")
    monkeypatch.setenv("OPENMETADATA_ENABLED", "true")
    monkeypatch.setenv("OPENMETADATA_URL", "http://openmetadata.invalid:8585")
    monkeypatch.setenv("OPENMETADATA_ADMIN_PASSWORD", "synthetic")
    defs = _load_defs()
    return [
        definition.name for definitions in (defs.jobs, defs.schedules, defs.sensors) for definition in definitions or []
    ]


@pytest.mark.filterwarnings("ignore:Initializing OpenLineageClient with url:DeprecationWarning")
@pytest.mark.parametrize("env", ["minimal_env", "cdc_env", "uc3_env"])
def test_no_name_starts_with_hr(env: str, request: pytest.FixtureRequest) -> None:
    """No job, schedule or sensor of the location starts with hr_."""
    names = _definition_names(env, request)

    assert {"openmetadata_sensor", "gold_event_sensor"} <= set(names)
    assert [name for name in names if name.startswith("hr_")] == []


def test_pad_d_gold_reads_linked(cdc_env):
    """In pad D gold.hr_contract reads silver.hr_employment_linked."""
    graph = _load_defs().resolve_asset_graph()
    parents = graph.get(dg.AssetKey(["gold", "hr_contract"])).parent_keys
    assert dg.AssetKey(["silver", "hr_employment_linked"]) in parents
    assert dg.AssetKey(["silver", "hr_employment"]) not in parents
