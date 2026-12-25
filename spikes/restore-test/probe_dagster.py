# SPDX-License-Identifier: MPL-2.0
"""List, stop and start the schedules and sensors of Dagster, count its active runs and read the status of a run.

Runs in the hr image as ``python - <command> < probe_dagster.py``.
``stop`` and ``start`` take a list from ``list`` as their second argument.
"""

import json
import logging
import sys
from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, TypeAdapter

from srdp.orchestration.chain import REPOSITORY_NAME
from srdp.orchestration.check import OrchestrationCheckError, post_graphql

logger = logging.getLogger("probe_dagster")

URL = "http://srdp-dagster-webserver.srdp.svc.cluster.local:80/graphql"
ACTIVE = ("QUEUED", "NOT_STARTED", "STARTING", "STARTED", "CANCELING")
LOCATIONS = """
query {
  workspaceOrError {
    __typename
    ... on Workspace { locationEntries { name loadStatus locationOrLoadError { __typename } } }
    ... on Error { message }
  }
}
"""
INSTIGATORS = """
query {
  repositoriesOrError {
    __typename
    ... on RepositoryConnection {
      nodes {
        location { name }
        schedules { name scheduleState { id status } }
        sensors { name sensorState { id status } }
      }
    }
    ... on Error { message }
  }
}
"""
ACTIVE_RUNS = """
query Active($statuses: [RunStatus!]) {
  runsOrError(filter: {statuses: $statuses}) {
    __typename
    ... on Runs { count }
    ... on Error { message }
  }
}
"""
RUN_STATUS = """
query Status($id: ID!) {
  runOrError(runId: $id) {
    __typename
    ... on Run { status }
    ... on Error { message }
  }
}
"""
STOP_SCHEDULE = """
mutation Stop($id: String!) {
  stopRunningSchedule(id: $id) {
    __typename
    ... on ScheduleStateResult { scheduleState { id status } }
    ... on Error { message }
  }
}
"""
STOP_SENSOR = """
mutation Stop($id: String!) {
  stopSensor(id: $id) {
    __typename
    ... on StopSensorMutationResult { instigationState { id status } }
    ... on Error { message }
  }
}
"""
START_SCHEDULE = """
mutation Start($selector: ScheduleSelector!) {
  startSchedule(scheduleSelector: $selector) {
    __typename
    ... on ScheduleStateResult { scheduleState { id status } }
    ... on Error { message }
  }
}
"""
START_SENSOR = """
mutation Start($selector: SensorSelector!) {
  startSensor(sensorSelector: $selector) {
    __typename
    ... on Sensor { sensorState { id status } }
    ... on Error { message }
  }
}
"""

Status = Literal["RUNNING", "STOPPED"]


class ProbeError(RuntimeError):
    """Dagster gives an error, or not the answer that the command needs."""


class Instigator(BaseModel):
    """One schedule or sensor."""

    kind: Literal["schedule", "sensor"]
    location: str
    name: str
    id: str
    status: Status


class _State(BaseModel):
    id: str
    status: Status


class _Entry(BaseModel):
    name: str
    loadStatus: str  # noqa: N815
    locationOrLoadError: dict[str, str] | None  # noqa: N815


class _Workspace(BaseModel):
    locationEntries: list[_Entry]  # noqa: N815


class _Location(BaseModel):
    name: str


class _Schedule(BaseModel):
    name: str
    scheduleState: _State  # noqa: N815


class _Sensor(BaseModel):
    name: str
    sensorState: _State  # noqa: N815


class _Repository(BaseModel):
    location: _Location
    schedules: list[_Schedule]
    sensors: list[_Sensor]


class _Repositories(BaseModel):
    nodes: list[_Repository]


class _Runs(BaseModel):
    count: int


class _Run(BaseModel):
    status: str


class Document(BaseModel):
    """A GraphQL document with one root field, and the type of its answer without an error."""

    text: str
    field: str
    expected: str


def ask(document: Document, variables: Mapping[str, object] | None = None) -> dict[str, object]:
    """Post a document and return the answer of its root field.

    Raises:
        ProbeError: The answer has an error or another type.
    """
    response = post_graphql(URL, document.text, variables)
    errors = response.get("errors")
    if errors:
        msg = f"{document.field}: {'; '.join(error['message'] for error in errors)}"
        raise ProbeError(msg)
    answer = (response.get("data") or {}).get(document.field)
    if answer is None:
        msg = f"{document.field}: no data"
        raise ProbeError(msg)
    if answer.get("__typename") != document.expected:
        msg = f"{document.field}: {answer.get('__typename')}: {answer.get('message', '')}"
        raise ProbeError(msg)
    return answer


def require_locations() -> None:
    """Check that every code location is loaded, because one that is not hides its schedules and sensors.

    Raises:
        ProbeError: There is no location, or one is not loaded.
    """
    answer = ask(Document(text=LOCATIONS, field="workspaceOrError", expected="Workspace"))
    entries = _Workspace.model_validate(answer).locationEntries
    bad = [
        entry.name
        for entry in entries
        if entry.loadStatus != "LOADED" or (entry.locationOrLoadError or {}).get("__typename") != "RepositoryLocation"
    ]
    if bad or not entries:
        msg = f"code locations not loaded: {', '.join(bad) or 'there are none'}"
        raise ProbeError(msg)


def list_instigators() -> list[Instigator]:
    """Return every schedule and sensor of every code location.

    Raises:
        ProbeError: Dagster gives an error, or a code location is not loaded.
    """
    require_locations()
    answer = ask(Document(text=INSTIGATORS, field="repositoriesOrError", expected="RepositoryConnection"))
    found: list[Instigator] = []
    for node in _Repositories.model_validate(answer).nodes:
        states = [("schedule", item.name, item.scheduleState) for item in node.schedules]
        states += [("sensor", item.name, item.sensorState) for item in node.sensors]
        found += [
            Instigator.model_validate(
                {"kind": kind, "location": node.location.name, "name": name, **state.model_dump()}
            )
            for kind, name, state in states
        ]
    return found


def _switch(item: Instigator, status: Status) -> None:
    """Give one schedule or sensor a status.

    Raises:
        ProbeError: Dagster gives an error, or the status differs afterwards.
    """
    place = {"repositoryLocationName": item.location, "repositoryName": REPOSITORY_NAME}
    match (item.kind, status):
        case ("schedule", "STOPPED"):
            document = Document(text=STOP_SCHEDULE, field="stopRunningSchedule", expected="ScheduleStateResult")
            state = ask(document, {"id": item.id}).get("scheduleState")
        case ("sensor", "STOPPED"):
            document = Document(text=STOP_SENSOR, field="stopSensor", expected="StopSensorMutationResult")
            state = ask(document, {"id": item.id}).get("instigationState")
        case ("schedule", _):
            document = Document(text=START_SCHEDULE, field="startSchedule", expected="ScheduleStateResult")
            state = ask(document, {"selector": {**place, "scheduleName": item.name}}).get("scheduleState")
        case _:
            document = Document(text=START_SENSOR, field="startSensor", expected="Sensor")
            state = ask(document, {"selector": {**place, "sensorName": item.name}}).get("sensorState")
    if _State.model_validate(state).status != status:
        msg = f"{item.kind} {item.name} of {item.location} is not {status}"
        raise ProbeError(msg)


def switch_all(items: Sequence[Instigator], status: Status) -> None:
    """Give every schedule and sensor in a list a status, also after a failure of an earlier one.

    Raises:
        ProbeError: At least one did not get the status.
    """
    failures: list[str] = []
    for item in items:
        try:
            _switch(item, status)
        except ProbeError as err:
            failures.append(str(err))
        except (OrchestrationCheckError, OSError) as err:
            failures.append(f"{item.kind} {item.name} of {item.location}: {err}")
    if failures:
        raise ProbeError("; ".join(failures))


def count_active() -> int:
    """Return the number of runs that have not ended."""
    document = Document(text=ACTIVE_RUNS, field="runsOrError", expected="Runs")
    return _Runs.model_validate(ask(document, {"statuses": list(ACTIVE)})).count


def run_status(run_id: str) -> str:
    """Return the status of one run.

    Raises:
        ProbeError: Dagster gives an error, such as for an unknown run.
    """
    document = Document(text=RUN_STATUS, field="runOrError", expected="Run")
    return _Run.model_validate(ask(document, {"id": run_id})).status


def main(argv: Sequence[str]) -> None:
    """Run one command and write its answer to stdout.

    Args:
        argv: ``list``, ``active``, ``run <id>``, ``stop <json>`` or ``start <json>``.

    Raises:
        ProbeError: The command is unknown, or Dagster gives an error.
    """
    match list(argv):
        case ["list"]:
            sys.stdout.write(json.dumps([item.model_dump() for item in list_instigators()]) + "\n")
        case ["active"]:
            sys.stdout.write(f"{count_active()}\n")
        case ["run", run_id]:
            sys.stdout.write(f"{run_status(run_id)}\n")
        case ["stop" | "start" as command, text]:
            items = TypeAdapter(list[Instigator]).validate_json(text)
            switch_all(items, "STOPPED" if command == "stop" else "RUNNING")
            logger.info("%s: %d schedules and sensors.", command, len(items))
        case _:
            msg = "usage: probe_dagster.py list | active | run <id> | stop <json> | start <json>"
            raise ProbeError(msg)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    main(sys.argv[1:])
