# SPDX-License-Identifier: MPL-2.0
"""Check that the daemon ran the chain schedule and evaluated the run-success, freshness and run-failure sensors."""

import json
import logging
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import NotRequired, TypedDict

from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.orchestration.chain import (
    CHAIN_SCHEDULE_NAME,
    REPOSITORY_NAME,
    REPOSITORY_TAG_KEY,
    RUN_FAILURE_SENSOR_NAME,
    RUN_SUCCESS_SENSOR_NAME,
    repository_tag_value,
)
from srdp.orchestration.freshness import FRESHNESS_SENSOR_NAME

logger = logging.getLogger(__name__)

SCHEDULE_TAG_KEY = "dagster/schedule_name"
SENSOR_TICK_LIMIT = 10
REQUEST_TIMEOUT_SECONDS = 30
ERROR_BODY_PREVIEW_CHARS = 200


def runs_query(code_location: str) -> str:
    """Build the query for one successful run that the chain schedule started.

    Args:
        code_location: The code location of the run.

    Returns:
        The GraphQL query.
    """
    tags = ", ".join(
        f'{{key: "{key}", value: "{value}"}}'
        for key, value in (
            (SCHEDULE_TAG_KEY, CHAIN_SCHEDULE_NAME),
            (REPOSITORY_TAG_KEY, repository_tag_value(code_location)),
        )
    )
    return (
        f"query {{ runsOrError(filter: {{tags: [{tags}], statuses: [SUCCESS]}}, limit: 1) "
        "{ ... on Runs { results { runId } } ... on PythonError { message } } }"
    )


def _ticks_query(code_location: str, sensor_name: str, statuses: str) -> str:
    return (
        "query { sensorOrError(sensorSelector: {"
        f'repositoryLocationName: "{code_location}", '
        f'repositoryName: "{REPOSITORY_NAME}", '
        f'sensorName: "{sensor_name}"'
        "}) { ... on Sensor { sensorState { "
        f"ticks(limit: {SENSOR_TICK_LIMIT}, statuses: [{statuses}]) {{ tickId }}"
        " } } ... on PythonError { message } } }"
    )


class GraphQLError(TypedDict):
    """One entry of the GraphQL `errors` list."""

    message: str


class GraphQLResponse(TypedDict):
    """Body of a GraphQL response."""

    data: NotRequired[dict[str, dict[str, object] | None] | None]
    errors: NotRequired[list[GraphQLError] | None]


class OrchestrationCheckError(Exception):
    """The webserver returned an error or an unexpected response."""


class CheckSettings(BaseSettings):
    """Settings of the orchestration check."""

    model_config = SettingsConfigDict(env_prefix="CHECK_")

    graphql_url: str = "http://dagster-webserver:3000/graphql"


class OrchestrationEvidence(BaseModel):
    """Evidence that the daemon ran the schedule and the sensor."""

    scheduled_run_id: str | None
    sensor_tick_ids: list[str]
    freshness_tick_ids: list[str]
    failure_tick_ids: list[str]

    @property
    def missing(self) -> list[str]:
        """Describe each piece of evidence that is absent.

        Returns:
            One line per missing piece of evidence.
        """
        lines: list[str] = []
        if self.scheduled_run_id is None:
            lines.append(f"no successful run started by schedule {CHAIN_SCHEDULE_NAME}")
        if not self.sensor_tick_ids:
            lines.append(f"no successful tick of sensor {RUN_SUCCESS_SENSOR_NAME}")
        if not self.freshness_tick_ids:
            lines.append(f"no tick of sensor {FRESHNESS_SENSOR_NAME}")
        if not self.failure_tick_ids:
            lines.append(f"no tick of sensor {RUN_FAILURE_SENSOR_NAME}")
        return lines


def _result(response: GraphQLResponse, field: str) -> dict[str, object]:
    errors = response.get("errors")
    if errors:
        messages = "; ".join(error["message"] for error in errors)
        msg = f"GraphQL error in {field}: {messages}"
        raise OrchestrationCheckError(msg)
    data = response.get("data")
    result = data.get(field) if data else None
    if result is None:
        msg = f"GraphQL response has no data for {field}"
        raise OrchestrationCheckError(msg)
    if "message" in result:
        msg = f"GraphQL {field} returned an error: {result['message']}"
        raise OrchestrationCheckError(msg)
    return result


def _tick_ids(response: GraphQLResponse, sensor_name: str) -> list[str]:
    try:
        sensor_state = _result(response, "sensorOrError").get("sensorState")
    except OrchestrationCheckError as err:
        msg = f"Sensor {sensor_name}: {err}"
        raise OrchestrationCheckError(msg) from err
    if not isinstance(sensor_state, dict):
        msg = f"GraphQL response for sensor {sensor_name} lacks sensorState"
        raise OrchestrationCheckError(msg)
    ticks = sensor_state.get("ticks")
    if not isinstance(ticks, list):
        msg = f"GraphQL response for sensor {sensor_name} lacks sensorState.ticks"
        raise OrchestrationCheckError(msg)
    return [str(tick["tickId"]) for tick in ticks]


def parse_evidence(
    runs_response: GraphQLResponse,
    ticks_response: GraphQLResponse,
    freshness_response: GraphQLResponse,
    failure_response: GraphQLResponse,
) -> OrchestrationEvidence:
    """Build the evidence from the four GraphQL responses.

    Args:
        runs_response: Response to `runs_query`.
        ticks_response: Response to the tick query of the run-success sensor.
        freshness_response: Response to the tick query of the freshness sensor.
        failure_response: Response to the tick query of the run-failure sensor.

    Returns:
        The run id and the tick ids that the responses hold.

    Raises:
        OrchestrationCheckError: A response holds an error or lacks the expected data.
    """
    runs = _result(runs_response, "runsOrError").get("results")
    if not isinstance(runs, list):
        msg = "GraphQL response lacks results"
        raise OrchestrationCheckError(msg)
    return OrchestrationEvidence(
        scheduled_run_id=str(runs[0]["runId"]) if runs else None,
        sensor_tick_ids=_tick_ids(ticks_response, RUN_SUCCESS_SENSOR_NAME),
        freshness_tick_ids=_tick_ids(freshness_response, FRESHNESS_SENSOR_NAME),
        failure_tick_ids=_tick_ids(failure_response, RUN_FAILURE_SENSOR_NAME),
    )


def _parse_response(raw: bytes) -> GraphQLResponse:
    try:
        return TypeAdapter(GraphQLResponse).validate_json(raw)
    except (ValidationError, ValueError) as err:
        preview = raw[:ERROR_BODY_PREVIEW_CHARS].decode(errors="replace")
        msg = f"Response is not valid GraphQL JSON: {preview}"
        raise OrchestrationCheckError(msg) from err


def post_graphql(url: str, query: str, variables: Mapping[str, object] | None = None) -> GraphQLResponse:
    """Post a GraphQL document to the webserver.

    Args:
        url: The GraphQL endpoint.
        query: The query or mutation.
        variables: The variables of the document, if it has any.

    Returns:
        The parsed response body.

    Raises:
        OrchestrationCheckError: The response is not GraphQL JSON.
    """
    body: dict[str, object] = {"query": query}
    if variables is not None:
        body["variables"] = variables
    request = urllib.request.Request(  # noqa: S310
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:  # noqa: S310
            return _parse_response(response.read())
    except urllib.error.HTTPError as err:
        raw = err.read()
        try:
            return _parse_response(raw)
        except OrchestrationCheckError as parse_err:
            preview = raw[:ERROR_BODY_PREVIEW_CHARS].decode(errors="replace")
            msg = f"HTTP {err.code} from {url}: {preview}"
            raise OrchestrationCheckError(msg) from parse_err


def check_orchestration(settings: CheckSettings, code_location: str) -> None:
    """Query the webserver, write the evidence and exit 1 when evidence is missing.

    Args:
        settings: The GraphQL endpoint.
        code_location: The code location of the scheduled run and of the sensors that must have ticked.

    Raises:
        SystemExit: Code 1 when a request fails or evidence is missing.
    """
    try:
        evidence = parse_evidence(
            post_graphql(settings.graphql_url, runs_query(code_location)),
            post_graphql(settings.graphql_url, _ticks_query(code_location, RUN_SUCCESS_SENSOR_NAME, "SUCCESS")),
            post_graphql(settings.graphql_url, _ticks_query(code_location, FRESHNESS_SENSOR_NAME, "SUCCESS, SKIPPED")),
            post_graphql(
                settings.graphql_url, _ticks_query(code_location, RUN_FAILURE_SENSOR_NAME, "SUCCESS, SKIPPED")
            ),
        )
    except (OSError, OrchestrationCheckError) as err:
        logger.exception("Orchestration check failed")
        raise SystemExit(1) from err
    sys.stdout.write(f"scheduled run: {evidence.scheduled_run_id}\n")
    sys.stdout.write(f"sensor ticks: {', '.join(evidence.sensor_tick_ids)}\n")
    sys.stdout.write(f"freshness sensor ticks: {', '.join(evidence.freshness_tick_ids)}\n")
    sys.stdout.write(f"failure sensor ticks: {', '.join(evidence.failure_tick_ids)}\n")
    for line in evidence.missing:
        sys.stdout.write(f"MISSING: {line}\n")
    if evidence.missing:
        raise SystemExit(1)
