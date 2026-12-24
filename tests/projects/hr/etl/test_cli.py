# SPDX-License-Identifier: MPL-2.0
"""Tests for the command line of the hr code location."""

import sys
from collections.abc import Mapping
from types import SimpleNamespace

import pytest

from etl.cli import main
from srdp.orchestration.check import GraphQLResponse
from srdp.orchestration.control import SCHEDULE_ID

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
    assert capsys.readouterr().err == "usage: etl.cli check-orchestration | check-lineage | schedule on|off | chain\n"


def test_schedule_needs_no_definitions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Schedule off works while the definitions do not load."""
    queries: list[str] = []

    def post(_url: str, query: str, _variables: Mapping[str, object] | None = None) -> GraphQLResponse:
        queries.append(query)
        return STOPPED[len(queries) - 1]

    monkeypatch.setitem(sys.modules, "etl.definitions", None)
    monkeypatch.setattr("srdp.orchestration.control.post_graphql", post)
    main(["schedule", "off"])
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
