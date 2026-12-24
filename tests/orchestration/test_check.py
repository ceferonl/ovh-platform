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
    FAILURE_TICKS_QUERY,
    FRESHNESS_TICKS_QUERY,
    RUNS_QUERY,
    SENSOR_TICKS_QUERY,
    GraphQLResponse,
    OrchestrationCheckError,
    main,
    parse_evidence,
    post_graphql,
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


def test_queries_filter_on_success() -> None:
    """Both queries filter on SUCCESS and name schedule and sensor."""
    assert "statuses: [SUCCESS]" in RUNS_QUERY
    assert "statuses: [SUCCESS]" in SENSOR_TICKS_QUERY
    assert CHAIN_SCHEDULE_NAME in RUNS_QUERY
    assert RUN_SUCCESS_SENSOR_NAME in SENSOR_TICKS_QUERY


def test_queries_accept_skipped_for_new_sensors() -> None:
    """Freshness and failure queries accept SUCCESS and SKIPPED and name their sensor."""
    assert "statuses: [SUCCESS, SKIPPED]" in FRESHNESS_TICKS_QUERY
    assert "statuses: [SUCCESS, SKIPPED]" in FAILURE_TICKS_QUERY
    assert FRESHNESS_SENSOR_NAME in FRESHNESS_TICKS_QUERY
    assert RUN_FAILURE_SENSOR_NAME in FAILURE_TICKS_QUERY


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


def test_main_logs_webserver_error_on_400(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """On HTTP 400 main logs the webserver message once and exits 1."""
    body = b'{"errors": [{"message": "Cannot query field nope"}]}'
    monkeypatch.setattr("urllib.request.urlopen", _raise_http_error(400, body))
    monkeypatch.setenv("CHECK_GRAPHQL_URL", GRAPHQL_URL)
    with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exit_info:
        main()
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
