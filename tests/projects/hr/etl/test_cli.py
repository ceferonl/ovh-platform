# SPDX-License-Identifier: MPL-2.0
"""Tests for the command line of the hr code location."""

import importlib
import pkgutil
import runpy
import sys
from collections.abc import Mapping
from types import SimpleNamespace

import dagster as dg
import pytest

import etl.cli
from etl.catalog import hr_catalog
from etl.cli import main
from srdp.openmetadata.check import CatalogState
from srdp.orchestration.check import GraphQLResponse
from srdp.orchestration.control import SCHEDULE_ID
from srdp.setup.padc_openmetadata import CHECK_MODULE, SETUP_MODULE

STOPPED: list[GraphQLResponse] = [
    {"data": {"scheduleOrError": {"__typename": "Schedule", "scheduleState": {"id": "state-7"}}}},
    {"data": {"stopRunningSchedule": {"__typename": "ScheduleStateResult"}}},
]


@pytest.mark.parametrize("argv", [[], ["bogus"], ["schedule", "maybe"]])
def test_unknown_command_exits_two(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unknown command writes the usage to stderr, exits 2 and sends no request."""
    calls: list[object] = []
    monkeypatch.setattr("srdp.orchestration.control.post_graphql", lambda *a: calls.append(a))
    monkeypatch.setattr("srdp.orchestration.check.post_graphql", lambda *a: calls.append(a))
    with pytest.raises(SystemExit) as exit_info:
        main(argv)
    assert exit_info.value.code == 2
    assert calls == []
    assert capsys.readouterr().err == (
        "usage: etl.cli check-orchestration | check-lineage | openmetadata-setup | check-openmetadata"
        " | schedule on|off | chain | check-uc3 [deliveries <ce_id>]\n"
    )


def _forget_etl(monkeypatch: pytest.MonkeyPatch, blocked: set[str]) -> None:
    """Empty the module cache of etl for one test, and make the import of each blocked module fail."""
    for name in ["etl", *(f"etl.{module.name}" for module in pkgutil.iter_modules(etl.__path__))]:
        monkeypatch.setitem(sys.modules, name, None)
        if name.removeprefix("etl.") not in blocked:
            monkeypatch.delitem(sys.modules, name)


def test_schedule_needs_no_definitions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Schedule off works while the definitions do not load."""
    queries: list[str] = []

    def post(_url: str, query: str, _variables: Mapping[str, object] | None = None) -> GraphQLResponse:
        queries.append(query)
        return STOPPED[len(queries) - 1]

    _forget_etl(monkeypatch, blocked={"definitions", "uc3", "gold", "silver", "gold_ods"})
    monkeypatch.setattr("srdp.orchestration.control.post_graphql", post)
    importlib.import_module("etl.cli").main(["schedule", "off"])
    assert queries[0] == SCHEDULE_ID
    assert len(queries) == 2


def test_check_uses_hr_location(monkeypatch: pytest.MonkeyPatch) -> None:
    """The sensor queries of the orchestration check name the hr code location."""
    queries: list[str] = []

    def post(_url: str, query: str) -> GraphQLResponse:
        queries.append(query)
        if "runsOrError" in query:
            return {"data": {"runsOrError": {"results": [{"runId": "run-1"}]}}}
        return {"data": {"sensorOrError": {"sensorState": {"ticks": [{"tickId": "1"}]}}}}

    monkeypatch.setattr("srdp.orchestration.check.post_graphql", post)
    main(["check-orchestration"])
    sensor_queries = [query for query in queries if "sensorOrError" in query]
    assert len(sensor_queries) == 3
    assert all('repositoryLocationName: "hr"' in query for query in sensor_queries)


def test_check_lineage_passes_namespace(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check-lineage passes the definitions and the namespace of the lake format."""
    passed: list[tuple[object, str]] = []
    defs = object()
    monkeypatch.setitem(sys.modules, "etl.definitions", SimpleNamespace(defs=defs))
    monkeypatch.setattr("etl.cli.check_lineage", lambda _settings, found, namespace: passed.append((found, namespace)))
    monkeypatch.setenv("LAKE_FORMAT", "iceberg")
    main(["check-lineage"])
    assert passed == [(defs, "iceberg")]


def test_setup_passes_hr_source(monkeypatch: pytest.MonkeyPatch) -> None:
    """Openmetadata-setup passes the hr source and its DSN, and needs no definitions."""
    passed: list[tuple[object, ...]] = []
    monkeypatch.setitem(sys.modules, "etl.definitions", None)
    monkeypatch.setattr("etl.cli.setup_openmetadata", lambda *args: passed.append(args))
    monkeypatch.delenv("HR_CDC_BOOTSTRAP_SERVERS", raising=False)
    monkeypatch.setenv("HR_SOURCE_DSN", "postgresql://u:p@127.0.0.1:1/none")
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    main(["openmetadata-setup"])
    ((_settings, catalog, source, dsn),) = passed
    assert catalog.lineage_namespace == "ducklake"
    assert source == hr_catalog(cdc=False)
    assert dsn.get_secret_value() == "postgresql://u:p@127.0.0.1:1/none"


def test_check_needs_no_source_dsn(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Check-openmetadata succeeds while HR_SOURCE_DSN is not set."""
    monkeypatch.delenv("HR_SOURCE_DSN", raising=False)
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("OPENMETADATA_URL", "http://om.invalid:8585")
    monkeypatch.setenv("OPENMETADATA_ADMIN_PASSWORD", "pw")
    monkeypatch.setitem(sys.modules, "etl.definitions", SimpleNamespace(defs=dg.Definitions()))
    monkeypatch.setattr("srdp.openmetadata.check.login", lambda *_: "t")
    monkeypatch.setattr("srdp.openmetadata.check.lake_columns", lambda _catalog: [])
    monkeypatch.setattr(
        "srdp.openmetadata.check.fetch_state",
        lambda _client, expected, _table: CatalogState(version="2.1.2", tables=expected, platinum_upstream_edges=1),
    )
    main(["check-openmetadata"])
    assert "tables found: 3 of 3" in capsys.readouterr().out


def test_control_reads_url_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """A control command posts to the endpoint in CHECK_GRAPHQL_URL."""
    urls: list[str] = []

    def post(url: str, _query: str, _variables: Mapping[str, object] | None = None) -> GraphQLResponse:
        urls.append(url)
        return STOPPED[len(urls) - 1]

    monkeypatch.setenv("CHECK_GRAPHQL_URL", "http://webserver.invalid/graphql")
    monkeypatch.setattr("srdp.orchestration.control.post_graphql", post)
    main(["schedule", "off"])
    assert urls == ["http://webserver.invalid/graphql"] * 2


@pytest.mark.parametrize(
    ("module", "command"), [(SETUP_MODULE, "openmetadata-setup"), (CHECK_MODULE, "check-openmetadata")]
)
def test_pad_c_modules_run_the_cli(module: str, command: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The module names that the pad C recipes start in the pod run the matching cli command."""
    calls: list[list[str]] = []
    monkeypatch.setattr("etl.cli.main", calls.append)
    runpy.run_module(module, run_name="__main__")
    assert calls == [[command]]
