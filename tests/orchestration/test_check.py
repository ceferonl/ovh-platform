# SPDX-License-Identifier: MPL-2.0
"""Tests for the orchestration evidence check."""

import email.message
import io
import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import NoReturn

import pytest

from srdp.orchestration.chain import CHAIN_SCHEDULE_NAME, RUN_FAILURE_SENSOR_NAME, RUN_SUCCESS_SENSOR_NAME
from srdp.orchestration.check import (
    CheckSettings,
    GraphQLResponse,
    OrchestrationCheckError,
    check_orchestration,
    parse_evidence,
    post_graphql,
    runs_query,
)
from srdp.orchestration.freshness import FRESHNESS_SENSOR_NAME

GRAPHQL_URL = "http://webserver.invalid/graphql"


def _runs(run_ids: list[str]) -> GraphQLResponse:
    results = [{"runId": run_id} for run_id in run_ids]
    return {"data": {"runsOrError": {"__typename": "Runs", "results": results}}}


def _ticks(tick_ids: list[str]) -> GraphQLResponse:
    ticks = [{"tickId": tick_id} for tick_id in tick_ids]
    return {"data": {"sensorOrError": {"__typename": "Sensor", "sensorState": {"ticks": ticks}}}}


def test_evidence_complete() -> None:
    """One run and two ticks leave nothing missing."""
    evidence = parse_evidence(_runs(["run-1"]), _ticks(["1", "2"]), _ticks(["3"]), _ticks(["4"]))
    assert evidence.scheduled_run_id == "run-1"
    assert evidence.sensor_tick_ids == ["1", "2"]
    assert evidence.freshness_tick_ids == ["3"]
    assert evidence.failure_tick_ids == ["4"]
    assert evidence.missing == []


def test_missing_scheduled_run_named() -> None:
    """An empty run list names the schedule."""
    evidence = parse_evidence(_runs([]), _ticks(["1"]), _ticks(["1"]), _ticks(["1"]))
    assert len(evidence.missing) == 1
    assert CHAIN_SCHEDULE_NAME in evidence.missing[0]


def test_missing_success_tick_named() -> None:
    """An empty tick list names the sensor."""
    evidence = parse_evidence(_runs(["run-1"]), _ticks([]), _ticks(["1"]), _ticks(["1"]))
    assert len(evidence.missing) == 1
    assert RUN_SUCCESS_SENSOR_NAME in evidence.missing[0]


def test_missing_freshness_tick_named() -> None:
    """An empty freshness tick list names the freshness sensor."""
    evidence = parse_evidence(_runs(["run-1"]), _ticks(["1"]), _ticks([]), _ticks(["1"]))
    assert len(evidence.missing) == 1
    assert FRESHNESS_SENSOR_NAME in evidence.missing[0]


def test_missing_failure_tick_named() -> None:
    """An empty failure tick list names the failure sensor."""
    evidence = parse_evidence(_runs(["run-1"]), _ticks(["1"]), _ticks(["1"]), _ticks([]))
    assert len(evidence.missing) == 1
    assert RUN_FAILURE_SENSOR_NAME in evidence.missing[0]


def test_graphql_error_raises() -> None:
    """A response with errors raises with the error text."""
    bad: GraphQLResponse = {"errors": [{"message": "boom from webserver"}]}
    with pytest.raises(OrchestrationCheckError, match="boom from webserver"):
        parse_evidence(bad, _ticks([]), _ticks([]), _ticks([]))


def test_python_error_result_raises() -> None:
    """A PythonError result raises with its message."""
    bad: GraphQLResponse = {"data": {"runsOrError": {"message": "repo not found"}}}
    with pytest.raises(OrchestrationCheckError, match="repo not found"):
        parse_evidence(bad, _ticks([]), _ticks([]), _ticks([]))


def test_missing_data_path_raises() -> None:
    """A response without the data path raises."""
    with pytest.raises(OrchestrationCheckError, match="sensorOrError"):
        parse_evidence(_runs([]), {"data": {}}, _ticks([]), _ticks([]))


def test_error_names_the_sensor() -> None:
    """A freshness response without sensorState names the freshness sensor."""
    with pytest.raises(OrchestrationCheckError, match=FRESHNESS_SENSOR_NAME):
        parse_evidence(_runs([]), _ticks([]), {"data": {}}, _ticks([]))


def _sent_tick_queries(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The sensor queries that the check sends, in the order success, freshness and failure."""
    sent: list[str] = []

    def post(_url: str, query: str) -> GraphQLResponse:
        sent.append(query)
        return _runs(["run-1"]) if query == runs_query("synthetic") else _ticks(["1"])

    monkeypatch.setattr("srdp.orchestration.check.post_graphql", post)
    check_orchestration(CheckSettings(graphql_url=GRAPHQL_URL), "synthetic")
    return sent[1:]


def test_runs_query_filters_location() -> None:
    """The run query asks for runs of the given code location only."""
    assert '{key: ".dagster/repository", value: "__repository__@hr"}' in runs_query("hr")


def test_queries_name_the_code_location(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each sensor query names the given code location."""
    queries = _sent_tick_queries(monkeypatch)
    assert len(queries) == 3
    assert all('repositoryLocationName: "synthetic"' in query for query in queries)


def test_queries_filter_on_success(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both queries filter on SUCCESS and name schedule and sensor."""
    runs = runs_query("synthetic")
    assert "statuses: [SUCCESS]" in runs
    success, _, _ = _sent_tick_queries(monkeypatch)
    assert "statuses: [SUCCESS]" in success
    assert CHAIN_SCHEDULE_NAME in runs
    assert RUN_SUCCESS_SENSOR_NAME in success


def test_queries_accept_skipped_for_new_sensors(monkeypatch: pytest.MonkeyPatch) -> None:
    """Freshness and failure queries accept SUCCESS and SKIPPED and name their sensor."""
    _, freshness, failure = _sent_tick_queries(monkeypatch)
    assert "statuses: [SUCCESS, SKIPPED]" in freshness
    assert "statuses: [SUCCESS, SKIPPED]" in failure
    assert FRESHNESS_SENSOR_NAME in freshness
    assert RUN_FAILURE_SENSOR_NAME in failure


def _raise_http_error(status: int, body: bytes) -> Callable[..., NoReturn]:
    def fake_urlopen(*_args: object, **_kwargs: object) -> NoReturn:
        raise urllib.error.HTTPError(GRAPHQL_URL, status, "Bad Request", email.message.Message(), io.BytesIO(body))

    return fake_urlopen


def test_post_http_400_raises_graphql_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """An HTTP 400 with a JSON errors body raises the webserver message."""
    body = b'{"errors": [{"message": "Cannot query field nope"}]}'
    monkeypatch.setattr("urllib.request.urlopen", _raise_http_error(400, body))
    response = post_graphql(GRAPHQL_URL, "query { nope }")
    with pytest.raises(OrchestrationCheckError, match="Cannot query field nope"):
        parse_evidence(response, _ticks([]), _ticks([]), _ticks([]))


def test_post_http_error_without_json_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """An HTTP error with a non-JSON body names the status and the body."""
    monkeypatch.setattr("urllib.request.urlopen", _raise_http_error(502, b"<html>Bad gateway</html>"))
    with pytest.raises(OrchestrationCheckError, match=r"502.*Bad gateway"):
        post_graphql(GRAPHQL_URL, "query { x }")


def test_check_logs_webserver_error_on_400(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """On HTTP 400 the check logs the webserver message once and exits 1."""
    body = b'{"errors": [{"message": "Cannot query field nope"}]}'
    monkeypatch.setattr("urllib.request.urlopen", _raise_http_error(400, body))
    with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exit_info:
        check_orchestration(CheckSettings(graphql_url=GRAPHQL_URL), "synthetic")
    assert exit_info.value.code == 1
    assert "Cannot query field nope" in caplog.text
    assert len(caplog.records) == 1


class _FakeResponse(io.BytesIO):
    """HTTP 200 response with a fixed body."""


def test_post_non_json_response_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 200 response with a non-JSON body raises OrchestrationCheckError."""
    monkeypatch.setattr("urllib.request.urlopen", lambda *_a, **_k: _FakeResponse(b"<html>login</html>"))
    with pytest.raises(OrchestrationCheckError, match="not valid GraphQL JSON"):
        post_graphql(GRAPHQL_URL, "query { x }")


def test_post_error_without_message_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """An error entry without `message` raises OrchestrationCheckError."""
    monkeypatch.setattr("urllib.request.urlopen", lambda *_a, **_k: _FakeResponse(b'{"errors": [{"path": []}]}'))
    with pytest.raises(OrchestrationCheckError, match="not valid GraphQL JSON"):
        post_graphql(GRAPHQL_URL, "query { x }")


def test_post_graphql_sends_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """The request body holds the query and the variables."""
    sent: list[bytes] = []

    def fake_urlopen(request: urllib.request.Request, **_kwargs: object) -> _FakeResponse:
        sent.append(bytes(request.data or b""))
        return _FakeResponse(b'{"data": {}}')

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    post_graphql(GRAPHQL_URL, "query { x }", {"id": "a"})
    assert json.loads(sent[0]) == {"query": "query { x }", "variables": {"id": "a"}}
