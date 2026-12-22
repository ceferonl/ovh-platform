# SPDX-License-Identifier: MPL-2.0
"""Tests for the orchestration evidence check."""

import pytest

from etl.orchestration import CHAIN_SCHEDULE_NAME, RUN_SUCCESS_SENSOR_NAME
from etl.orchestration_check import (
    RUNS_QUERY,
    SENSOR_TICKS_QUERY,
    GraphQLResponse,
    OrchestrationCheckError,
    parse_evidence,
)


def _runs(run_ids: list[str]) -> GraphQLResponse:
    results = [{"runId": run_id} for run_id in run_ids]
    return {"data": {"runsOrError": {"__typename": "Runs", "results": results}}}


def _ticks(tick_ids: list[str]) -> GraphQLResponse:
    ticks = [{"tickId": tick_id} for tick_id in tick_ids]
    return {"data": {"sensorOrError": {"__typename": "Sensor", "sensorState": {"ticks": ticks}}}}


def test_evidence_complete() -> None:
    """One run and two ticks leave nothing missing."""
    evidence = parse_evidence(_runs(["run-1"]), _ticks(["1", "2"]))
    assert evidence.scheduled_run_id == "run-1"
    assert evidence.sensor_tick_ids == ["1", "2"]
    assert evidence.missing == []


def test_missing_scheduled_run_named() -> None:
    """An empty run list names the schedule."""
    evidence = parse_evidence(_runs([]), _ticks(["1"]))
    assert len(evidence.missing) == 1
    assert CHAIN_SCHEDULE_NAME in evidence.missing[0]


def test_missing_success_tick_named() -> None:
    """An empty tick list names the sensor."""
    evidence = parse_evidence(_runs(["run-1"]), _ticks([]))
    assert len(evidence.missing) == 1
    assert RUN_SUCCESS_SENSOR_NAME in evidence.missing[0]


def test_graphql_error_raises() -> None:
    """A response with errors raises with the error text."""
    bad: GraphQLResponse = {"errors": [{"message": "boom from webserver"}]}
    with pytest.raises(OrchestrationCheckError, match="boom from webserver"):
        parse_evidence(bad, _ticks([]))


def test_python_error_result_raises() -> None:
    """A PythonError result raises with its message."""
    bad: GraphQLResponse = {"data": {"runsOrError": {"message": "repo not found"}}}
    with pytest.raises(OrchestrationCheckError, match="repo not found"):
        parse_evidence(bad, _ticks([]))


def test_missing_data_path_raises() -> None:
    """A response without the data path raises."""
    with pytest.raises(OrchestrationCheckError, match="sensorOrError"):
        parse_evidence(_runs([]), {"data": {}})


def test_queries_filter_on_success() -> None:
    """Both queries filter on SUCCESS and name schedule and sensor."""
    assert "statuses: [SUCCESS]" in RUNS_QUERY
    assert "statuses: [SUCCESS]" in SENSOR_TICKS_QUERY
    assert CHAIN_SCHEDULE_NAME in RUNS_QUERY
    assert RUN_SUCCESS_SENSOR_NAME in SENSOR_TICKS_QUERY
