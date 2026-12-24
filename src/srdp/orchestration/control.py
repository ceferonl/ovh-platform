# SPDX-License-Identifier: MPL-2.0
"""Control the UC3 chain through Dagster GraphQL: switch the chain schedule and launch the chain job."""

import logging
import sys
import time
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from etl.location import CODE_LOCATION_NAME
from srdp.orchestration.chain import CHAIN_JOB_NAME, CHAIN_SCHEDULE_NAME
from srdp.orchestration.check import (
    REPOSITORY_NAME,
    CheckSettings,
    GraphQLResponse,
    OrchestrationCheckError,
    post_graphql,
)

logger = logging.getLogger(__name__)

POLL_SECONDS = 5
TIMEOUT_SECONDS = 900
EXIT_USAGE = 2
END_STATUSES = frozenset({"SUCCESS", "FAILURE", "CANCELED"})
SCHEDULE_ARGS = 2

LAUNCH_RUN = """
mutation Launch($params: ExecutionParams!) {
  launchRun(executionParams: $params) {
    __typename
    ... on LaunchRunSuccess { run { runId } }
  }
}
"""

RUN_STATUS = """
query RunStatus($runId: ID!) {
  runOrError(runId: $runId) {
    __typename
    ... on Run { runId status }
  }
}
"""

SCHEDULE_ID = """
query ScheduleId($selector: ScheduleSelector!) {
  scheduleOrError(scheduleSelector: $selector) {
    __typename
    ... on Schedule { scheduleState { id } }
  }
}
"""

STOP_SCHEDULE = """
mutation StopSchedule($id: String!) {
  stopRunningSchedule(id: $id) { __typename }
}
"""

RESET_SCHEDULE = """
mutation ResetSchedule($selector: ScheduleSelector!) {
  resetSchedule(scheduleSelector: $selector) { __typename }
}
"""

SCHEDULE_SELECTOR = {
    "repositoryLocationName": CODE_LOCATION_NAME,
    "repositoryName": REPOSITORY_NAME,
    "scheduleName": CHAIN_SCHEDULE_NAME,
}
CHAIN_PARAMS = {
    "selector": {
        "repositoryLocationName": CODE_LOCATION_NAME,
        "repositoryName": REPOSITORY_NAME,
        "jobName": CHAIN_JOB_NAME,
    },
    "runConfigData": {},
}


class _Id(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str


class _Run(BaseModel):
    model_config = ConfigDict(extra="ignore")

    runId: str  # noqa: N815


class _Result(BaseModel):
    """A GraphQL union member, with the fields this module reads."""

    model_config = ConfigDict(extra="ignore")

    typename: str
    scheduleState: _Id | None = None  # noqa: N815
    run: _Run | None = None
    runId: str | None = None  # noqa: N815
    status: str | None = None


def _result(response: GraphQLResponse, field: str, expected: str) -> _Result:
    errors = response.get("errors")
    if errors:
        msg = f"GraphQL error in {field}: " + "; ".join(error["message"] for error in errors)
        raise OrchestrationCheckError(msg)
    data = response.get("data")
    raw = data.get(field) if data else None
    if raw is None:
        msg = f"GraphQL response has no data for {field}"
        raise OrchestrationCheckError(msg)
    result = _Result.model_validate({**raw, "typename": raw.get("__typename")})
    if result.typename != expected:
        msg = f"{field} returned {result.typename}, expected {expected}"
        raise OrchestrationCheckError(msg)
    return result


def _switch_schedule(url: str, *, on: bool) -> None:
    if on:
        reset = post_graphql(url, RESET_SCHEDULE, {"selector": SCHEDULE_SELECTOR})
        _result(reset, "resetSchedule", "ScheduleStateResult")
        return
    found = _result(post_graphql(url, SCHEDULE_ID, {"selector": SCHEDULE_SELECTOR}), "scheduleOrError", "Schedule")
    if found.scheduleState is None:
        msg = "scheduleOrError returned no scheduleState"
        raise OrchestrationCheckError(msg)
    stopped = post_graphql(url, STOP_SCHEDULE, {"id": found.scheduleState.id})
    _result(stopped, "stopRunningSchedule", "ScheduleStateResult")


def _launch_chain(url: str) -> str:
    launched = _result(post_graphql(url, LAUNCH_RUN, {"params": CHAIN_PARAMS}), "launchRun", "LaunchRunSuccess")
    if launched.run is None:
        msg = "launchRun returned no run"
        raise OrchestrationCheckError(msg)
    logger.info("Launched run %s", launched.run.runId)
    return launched.run.runId


def _wait_for_end(url: str, run_id: str) -> str:
    status = "UNKNOWN"
    previous = None
    for _ in range(TIMEOUT_SECONDS // POLL_SECONDS):
        state = _result(post_graphql(url, RUN_STATUS, {"runId": run_id}), "runOrError", "Run")
        status = state.status or "UNKNOWN"
        if status != previous:
            logger.info("Run %s status %s", run_id, status)
            previous = status
        if status in END_STATUSES:
            return status
        time.sleep(POLL_SECONDS)
    msg = f"run {run_id} did not end within {TIMEOUT_SECONDS} seconds, last status {status}"
    raise OrchestrationCheckError(msg)


def _run_chain(url: str) -> None:
    run_id = _launch_chain(url)
    status = _wait_for_end(url, run_id)
    sys.stdout.write(f"run_id={run_id}\n")
    if status != "SUCCESS":
        logger.error("Run %s ended in status %s", run_id, status)
        raise SystemExit(1)


def main(argv: Sequence[str]) -> None:
    """Switch the chain schedule on or off, or run the chain job once.

    Args:
        argv: ``schedule on``, ``schedule off`` or ``chain``.

    Raises:
        SystemExit: Code 1 when a request fails or the run does not succeed, code 2 on a wrong argument.
    """
    command = tuple(argv)
    if command not in {("schedule", "on"), ("schedule", "off"), ("chain",)}:
        sys.stderr.write("usage: uc3_stack schedule on|off | chain\n")
        raise SystemExit(EXIT_USAGE)
    url = CheckSettings().graphql_url
    try:
        if command == ("chain",):
            _run_chain(url)
        else:
            _switch_schedule(url, on=command[1] == "on")
    except (OSError, OrchestrationCheckError) as err:
        logger.exception("UC3 stack command %s failed", " ".join(command))
        raise SystemExit(1) from err


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main(sys.argv[1:])
