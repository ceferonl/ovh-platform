"""Drive Dagster and read DuckLake through `docker exec` or `kubectl exec`."""

import json
import subprocess
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Protocol

import polars as pl
from pydantic import BaseModel, ConfigDict, Field

from etl.location import CODE_LOCATION_NAME
from srdp.orchestration.chain import (
    ACTIVE_RUN_STATUSES,
    CHAIN_JOB_NAME,
    CHAIN_SCHEDULE_NAME,
    REPOSITORY_NAME,
    REPOSITORY_TAG_KEY,
    repository_tag_value,
)
from srdp.orchestration.freshness import FRESHNESS_SENSOR_NAME

DAGSTER_CONTAINER = "srdp-dagster-code-hr"
API_CONTAINER = "srdp-api"
SENSOR_TAG = "dagster/sensor_name"
RUN_WINDOW = 100
ERROR_PREFIX = b"ERROR "
TERMINAL_STATUSES = frozenset({"SUCCESS", "FAILURE", "CANCELED"})
CDC_POLL_SECONDS = 1
CDC_QUIET_SECONDS = 3
CDC_WAIT_SECONDS = 60

# The script moves file descriptor 1 to stderr before any import, so that only the
# Arrow stream reaches stdout. DuckDB prints its progress bar to file descriptor 1.
READ_SCRIPT = """
import json, os, sys
out = os.fdopen(os.dup(1), "wb")
os.dup2(2, 1)
import pyarrow as pa
from srdp.io.lake import LakeSettings, get_lake_catalog
try:
    request = json.load(sys.stdin)
    conn = get_lake_catalog(LakeSettings()).connect()
    table = conn.execute(request["sql"], request["params"]).to_arrow_table()
    with pa.ipc.new_stream(out, table.schema) as writer:
        writer.write_table(table)
except Exception as err:
    out.write(b"ERROR " + type(err).__name__.encode())
finally:
    out.flush()
"""

GRAPHQL_SCRIPT = """
import os, sys, urllib.request
request = urllib.request.Request(
    os.environ.get("CHECK_GRAPHQL_URL", "http://dagster-webserver:3000/graphql"),
    data=sys.stdin.buffer.read(),
    headers={"Content-Type": "application/json"},
)
with urllib.request.urlopen(request, timeout=30) as response:
    sys.stdout.write(response.read().decode())
"""

# The seed code logs to stderr. The script points stderr at stdout, so that the runner returns the log.
SEED_LOG_SCRIPT = """
import runpy, sys
sys.stderr = sys.stdout
sys.argv = ["seed", sys.argv[1]]
runpy.run_module("seed", run_name="__main__")
"""

CDC_OFFSETS_SCRIPT = """
from confluent_kafka import TopicPartition
from etl.cdc import HR_CDC, cdc_settings
from srdp.cdc import BROKER_TIMEOUT_SECONDS, kafka_consumer
consumer = kafka_consumer(cdc_settings(), HR_CDC.consumer_group)
try:
    total = 0
    for table in HR_CDC.keys:
        topic = HR_CDC.topic_name(table)
        metadata = consumer.list_topics(topic, BROKER_TIMEOUT_SECONDS)
        for partition in metadata.topics[topic].partitions:
            _, high = consumer.get_watermark_offsets(
                TopicPartition(topic, partition), BROKER_TIMEOUT_SECONDS, cached=False
            )
            total += high
    print(total)
finally:
    consumer.close()
"""

# A reset drops the source tables, and a publication FOR TABLE then stays empty. The script publishes empty tables,
# so that the rows of a later `seed init` reach the CDC topics. It does nothing for a publication FOR ALL TABLES.
PUBLISH_EMPTY_SOURCE_SCRIPT = """
from contextlib import closing
import psycopg2
from seed import source
from seed.generate import SourceTables, generate
from seed.settings import SourceSettings
with closing(psycopg2.connect(SourceSettings().dsn.get_secret_value())) as conn:
    with conn, conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM pg_publication WHERE pubname = %s AND NOT puballtables", (source.CDC_PUBLICATION,)
        )
        table_list = cur.fetchone() is not None
    if table_list:
        source.load(conn, SourceTables(*(frame.head(0) for frame in generate())))
        source.ensure_cdc_publication(conn)
"""

NOW_SCRIPT = "from datetime import UTC, datetime; print(datetime.now(UTC).isoformat())"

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
    ... on Run { runId status stepStats { stepKey status } }
  }
}
"""

ACTIVE_RUNS = """
query ActiveRuns($filter: RunsFilter!) {
  runsOrError(filter: $filter, limit: 1) {
    __typename
    ... on Runs { results { runId jobName } }
  }
}
"""

LOCATION_RUNS = """
query LocationRuns($filter: RunsFilter!, $limit: Int!) {
  runsOrError(filter: $filter, limit: $limit) {
    __typename
    ... on Runs { results { runId jobName tags { key value } } }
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

ASSET_NODE = """
query AssetNode($assetKey: AssetKeyInput!) {
  assetNodeOrError(assetKey: $assetKey) { __typename }
}
"""

CHECK_EXECUTIONS = """
query CheckExecutions($assetKey: AssetKeyInput!, $checkName: String!) {
  assetCheckExecutions(assetKey: $assetKey, checkName: $checkName, limit: 1) {
    runId
    evaluation { success severity }
  }
}
"""

Runner = Callable[[Sequence[str], bytes | None], bytes]
GraphQL = Callable[[str, Mapping[str, object]], Mapping[str, object]]


class StackError(AssertionError):
    """The stack did not do what the demo script needs."""


class CommandError(StackError):
    """A call to a program such as `docker` ended with a non-zero exit code."""

    def __init__(self, argv: Sequence[str], exit_code: int, program: str = "docker") -> None:
        """Store the exit code and name the call without its input or output."""
        super().__init__(f"{program} {' '.join(argv)} exited with {exit_code}")
        self.exit_code = exit_code


class RunLimits(BaseModel):
    """Timeouts of the Dagster calls in seconds."""

    run_timeout: float = 600
    idle_timeout: float = 600
    poll_interval: float = 2
    settle_seconds: float = 30


class CheckExecution(BaseModel):
    """Result of one asset check execution."""

    run_id: str
    success: bool
    severity: str


class Clock(Protocol):
    """Source of time that a test can replace."""

    def sleep(self, seconds: float) -> None:
        """Wait for the given time."""
        ...

    def monotonic(self) -> float:
        """Return a monotonic time in seconds."""
        ...


class _Typed(BaseModel):
    """GraphQL object with its `__typename`."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    typename: str = Field(alias="__typename")


class _RunId(BaseModel):
    runId: str  # noqa: N815


class _LaunchResult(_Typed):
    run: _RunId | None = None


class _Step(BaseModel):
    stepKey: str  # noqa: N815
    status: str


class _RunState(_Typed):
    runId: str = ""  # noqa: N815
    status: str = ""
    stepStats: list[_Step] = []  # noqa: N815


class _Tag(BaseModel):
    key: str
    value: str


class _RunSummary(BaseModel):
    runId: str  # noqa: N815
    jobName: str = ""  # noqa: N815
    tags: list[_Tag] = []


class _Runs(_Typed):
    results: list[_RunSummary] = []


class _StateId(BaseModel):
    id: str


class _Schedule(_Typed):
    scheduleState: _StateId | None = None  # noqa: N815


class _Evaluation(BaseModel):
    success: bool
    severity: str


class _CheckRow(BaseModel):
    runId: str  # noqa: N815
    evaluation: _Evaluation | None = None


def command_runner(program: str, timeout_seconds: float = 120) -> Runner:
    """Build a runner that calls a CLI program.

    Args:
        program: Program to run, such as `docker` or `kubectl`.
        timeout_seconds: Time limit of one call.

    Returns:
        A function that takes the argv after the program and stdin, and returns stdout.
    """

    def run(argv: Sequence[str], stdin: bytes | None) -> bytes:
        try:
            done = subprocess.run(  # noqa: S603
                [program, *argv],
                input=stdin,
                capture_output=True,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as err:
            msg = f"{program} {' '.join(argv)} timed out after {timeout_seconds} s"
            raise StackError(msg) from err
        if done.returncode != 0:
            raise CommandError(argv, done.returncode, program)
        return done.stdout

    return run


def docker_runner(timeout_seconds: float = 120) -> Runner:
    """Build a runner that calls the `docker` CLI.

    Args:
        timeout_seconds: Time limit of one call.

    Returns:
        A function that takes the argv after `docker` and stdin, and returns stdout.
    """
    return command_runner("docker", timeout_seconds)


def _exit_code(err: StackError) -> int | str:
    return err.exit_code if isinstance(err, CommandError) else "timeout"


def _seed_failure(command: str, err: StackError) -> StackError:
    msg = f"seed {command} failed with exit code {_exit_code(err)}. Run `just hr-seed {command}` to see the error."
    return StackError(msg)


def seed(runner: Runner, command: str) -> None:
    """Run `python -m seed <command>` in the Dagster code container.

    Args:
        runner: Runner that calls `docker`.
        command: Seed command, such as `reset`.

    Raises:
        StackError: The seed command failed.
    """
    try:
        runner(["exec", DAGSTER_CONTAINER, "python", "-m", "seed", command], None)
    except StackError as err:
        raise _seed_failure(command, err) from err


def seed_log(runner: Runner, command: str) -> str:
    """Run `python -m seed <command>` in the Dagster code container and return its log.

    Args:
        runner: Runner that calls `docker`.
        command: Seed command, such as `mutate-fte`.

    Returns:
        Stdout and stderr of the command as text.

    Raises:
        StackError: The seed command failed. The message names the command and the exit code only.
    """
    try:
        out = runner(["exec", DAGSTER_CONTAINER, "python", "-c", SEED_LOG_SCRIPT, command], None)
    except StackError as err:
        raise _seed_failure(command, err) from err
    return out.decode(errors="replace")


def read_frame(runner: Runner, sql: str, params: Sequence[str | int]) -> pl.DataFrame:
    """Run one DuckLake query in the API container.

    Args:
        runner: Runner that calls `docker`.
        sql: Query with `?` placeholders.
        params: Values for the placeholders.

    Returns:
        The query result.

    Raises:
        StackError: The query failed. The message names the error class only.
    """
    request = json.dumps({"sql": sql, "params": list(params)}).encode()
    out = runner(["exec", "-i", API_CONTAINER, "python", "-c", READ_SCRIPT], request)
    if out.startswith(ERROR_PREFIX):
        msg = f"DuckLake query failed: {out[len(ERROR_PREFIX) :].decode().strip()}"
        raise StackError(msg)
    return pl.read_ipc_stream(out)


def container_now(runner: Runner) -> datetime:
    """Return the current UTC time of the Dagster code container.

    Args:
        runner: Runner that calls `docker`.

    Returns:
        A timezone-aware time.
    """
    out = runner(["exec", DAGSTER_CONTAINER, "python", "-c", NOW_SCRIPT], None)
    return datetime.fromisoformat(out.decode().strip())


def cdc_offsets(runner: Runner) -> int:
    """Return the sum of the high watermarks of the CDC topics.

    Args:
        runner: Runner that calls `docker`.

    Returns:
        The sum over every partition of the topic of each source table.
    """
    out = runner(["exec", DAGSTER_CONTAINER, "python", "-c", CDC_OFFSETS_SCRIPT], None)
    return int(out.decode().strip())


def wait_for_cdc(runner: Runner, clock: Clock, before: int) -> None:
    """Wait until the CDC topics grew past `before` and stayed equal for `CDC_QUIET_SECONDS`.

    Args:
        runner: Runner that calls `docker`.
        clock: Clock that waits between the polls.
        before: Sum of the high watermarks before the seed command.

    Raises:
        StackError: The sum did not grow, or did not stay equal after it grew, within `CDC_WAIT_SECONDS`.
    """
    start = clock.monotonic()
    last = before
    last_change = start
    while True:
        current = cdc_offsets(runner)
        now = clock.monotonic()
        if current != last:
            last = current
            last_change = now
        elif current > before and now - last_change >= CDC_QUIET_SECONDS:
            return
        if now - start >= CDC_WAIT_SECONDS:
            verb = "grow" if current <= before else "settle"
            msg = f"the CDC topics did not {verb} within {CDC_WAIT_SECONDS} s after the seed command"
            raise StackError(msg)
        clock.sleep(CDC_POLL_SECONDS)


def publish_empty_source(runner: Runner) -> None:
    """Create the source tables without rows and publish them, if the CDC publication has a list of tables.

    Args:
        runner: Runner that calls `docker`.

    Raises:
        StackError: The script failed. The message names the exit code only.
    """
    try:
        runner(["exec", DAGSTER_CONTAINER, "python", "-c", PUBLISH_EMPTY_SOURCE_SCRIPT], None)
    except StackError as err:
        msg = f"publish_empty_source failed with exit code {_exit_code(err)}"
        raise StackError(msg) from err


def seed_with_cdc(runner: Runner, clock: Clock, command: str) -> None:
    """Run a seed command and wait until its changes are in the CDC topics.

    Args:
        runner: Runner that calls `docker`.
        clock: Clock that waits between the polls.
        command: Seed command, such as `init`.

    Raises:
        StackError: The publication or the seed command failed, or the topics did not grow and settle in time.
    """
    before = cdc_offsets(runner)
    if command == "init":
        publish_empty_source(runner)
    seed(runner, command)
    wait_for_cdc(runner, clock, before)


def docker_graphql(runner: Runner) -> GraphQL:
    """Build a GraphQL caller that posts from inside the Dagster code container.

    Args:
        runner: Runner that calls `docker`.

    Returns:
        A function that takes a document and variables, and returns `data`.
    """

    def call(document: str, variables: Mapping[str, object]) -> Mapping[str, object]:
        request = json.dumps({"query": document, "variables": variables}).encode()
        out = runner(["exec", "-i", DAGSTER_CONTAINER, "python", "-c", GRAPHQL_SCRIPT], request)
        body = json.loads(out)
        errors = body.get("errors")
        if errors:
            path = errors[0].get("path")
            msg = f"GraphQL returned {len(errors)} error(s), first path: {path}"
            raise StackError(msg)
        return body["data"]

    return call


def _check_typename(result: _Typed, expected: str, action: str) -> None:
    if result.typename != expected:
        msg = f"{action} returned {result.typename}"
        raise StackError(msg)


class Chain:
    """Start and watch the HR chain job and the schedules of its code location."""

    def __init__(self, graphql: GraphQL, limits: RunLimits, clock: Clock) -> None:
        """Store the GraphQL caller, the timeouts and the clock."""
        self._graphql = graphql
        self._limits = limits
        self._clock = clock

    @staticmethod
    def _location_filter() -> dict[str, object]:
        return {"tags": [{"key": REPOSITORY_TAG_KEY, "value": repository_tag_value(CODE_LOCATION_NAME)}]}

    @staticmethod
    def _schedule_selector(name: str) -> dict[str, str]:
        return {
            "repositoryLocationName": CODE_LOCATION_NAME,
            "repositoryName": REPOSITORY_NAME,
            "scheduleName": name,
        }

    def pause_schedule(self, name: str) -> None:
        """Stop a schedule of the code location.

        Args:
            name: Name of the schedule.

        Raises:
            StackError: Dagster did not return the success type.
        """
        selector = {"selector": self._schedule_selector(name)}
        found = _Schedule.model_validate(self._graphql(SCHEDULE_ID, selector)["scheduleOrError"])
        _check_typename(found, "Schedule", "scheduleOrError")
        if found.scheduleState is None:
            msg = "scheduleOrError returned no scheduleState"
            raise StackError(msg)
        stopped = self._graphql(STOP_SCHEDULE, {"id": found.scheduleState.id})
        result = _Typed.model_validate(stopped["stopRunningSchedule"])
        _check_typename(result, "ScheduleStateResult", "stopRunningSchedule")

    def resume_schedule(self, name: str) -> None:
        """Reset a schedule of the code location to the state in the code.

        Args:
            name: Name of the schedule.

        Raises:
            StackError: Dagster did not return the success type.
        """
        reset = self._graphql(RESET_SCHEDULE, {"selector": self._schedule_selector(name)})
        result = _Typed.model_validate(reset["resetSchedule"])
        _check_typename(result, "ScheduleStateResult", "resetSchedule")

    def wait_idle(self) -> None:
        """Wait until the code location has no active run.

        Raises:
            StackError: A run stays active longer than the idle timeout.
        """
        flt = {**self._location_filter(), "statuses": [s.value for s in ACTIVE_RUN_STATUSES]}
        start = self._clock.monotonic()
        while True:
            runs = _Runs.model_validate(self._graphql(ACTIVE_RUNS, {"filter": flt})["runsOrError"])
            _check_typename(runs, "Runs", "runsOrError")
            if not runs.results:
                return
            if self._clock.monotonic() - start >= self._limits.idle_timeout:
                active = runs.results[0]
                msg = f"run {active.runId} of job {active.jobName} is still active"
                raise StackError(msg)
            self._clock.sleep(self._limits.poll_interval)

    def _window(self) -> list[_RunSummary]:
        variables = {"filter": self._location_filter(), "limit": RUN_WINDOW}
        runs = _Runs.model_validate(self._graphql(LOCATION_RUNS, variables)["runsOrError"])
        _check_typename(runs, "Runs", "runsOrError")
        return runs.results

    def location_run_ids(self) -> frozenset[str]:
        """Return the ids of the newest runs of the code location.

        Returns:
            Run ids of at most `RUN_WINDOW` runs.
        """
        return frozenset(run.runId for run in self._window())

    def launch(self) -> str:
        """Start the chain job without waiting for it.

        Returns:
            The id of the new run.

        Raises:
            StackError: Dagster did not return the success type or a run.
        """
        params = {
            "selector": {
                "repositoryLocationName": CODE_LOCATION_NAME,
                "repositoryName": REPOSITORY_NAME,
                "jobName": CHAIN_JOB_NAME,
            },
            "runConfigData": {},
        }
        launched = _LaunchResult.model_validate(self._graphql(LAUNCH_RUN, {"params": params})["launchRun"])
        _check_typename(launched, "LaunchRunSuccess", "launchRun")
        if launched.run is None:
            msg = "launchRun returned no run"
            raise StackError(msg)
        return launched.run.runId

    def _await_run(self, run_id: str) -> _RunState:
        start = self._clock.monotonic()
        while True:
            state = _RunState.model_validate(self._graphql(RUN_STATUS, {"runId": run_id})["runOrError"])
            _check_typename(state, "Run", "runOrError")
            if state.status in TERMINAL_STATUSES:
                return state
            if self._clock.monotonic() - start >= self._limits.run_timeout:
                msg = f"run {run_id} timed out in status {state.status}"
                raise StackError(msg)
            self._clock.sleep(self._limits.poll_interval)

    def await_run(self, run_id: str, known_run_ids: frozenset[str]) -> None:
        """Wait for a launched run and check that no other session used the stack.

        Args:
            run_id: Id of the run that `launch` returned.
            known_run_ids: Run ids of the snapshot from before the demo.

        Raises:
            StackError: The run did not succeed or ended in time, or a run of another session appeared.
        """
        state = self._await_run(run_id)
        if state.status != "SUCCESS":
            failed = [step.stepKey for step in state.stepStats if step.status == "FAILURE"]
            msg = f"run {run_id} ended in status {state.status}, failed steps: {failed}"
            raise StackError(msg)
        for run in self._window():
            by_sensor = any(t.key == SENSOR_TAG and t.value == FRESHNESS_SENSOR_NAME for t in run.tags)
            if run.runId not in known_run_ids and run.runId != run_id and not by_sensor:
                msg = f"another session uses the stack: {run.runId}"
                raise StackError(msg)

    def materialize(self, known_run_ids: frozenset[str]) -> str:
        """Run the chain job and wait for it.

        Args:
            known_run_ids: Run ids of the snapshot from before the demo.

        Returns:
            The id of the new run.

        Raises:
            StackError: The launch failed, the run did not succeed or ended in time,
                or a run of another session appeared.
        """
        run_id = self.launch()
        self.await_run(run_id, known_run_ids)
        return run_id

    def has_asset(self, path: Sequence[str]) -> bool:
        """Tell whether Dagster knows an asset.

        Args:
            path: Asset key path, such as `["bronze", "hr_cdc_employee"]`.

        Returns:
            True for an `AssetNode`, False for an `AssetNotFoundError`.

        Raises:
            StackError: Dagster returned another type.
        """
        answer = self._graphql(ASSET_NODE, {"assetKey": {"path": list(path)}})
        found = _Typed.model_validate(answer["assetNodeOrError"])
        if found.typename == "AssetNotFoundError":
            return False
        _check_typename(found, "AssetNode", "assetNodeOrError")
        return True

    def latest_check(self, asset_path: Sequence[str], check_name: str) -> CheckExecution:
        """Return the newest execution of an asset check.

        Args:
            asset_path: Asset key path, such as `["gold", "hr_contract"]`.
            check_name: Name of the check.

        Returns:
            The newest execution.

        Raises:
            StackError: The check has no execution.
        """
        variables = {"assetKey": {"path": list(asset_path)}, "checkName": check_name}
        rows = self._graphql(CHECK_EXECUTIONS, variables)["assetCheckExecutions"]
        if not isinstance(rows, list) or not rows:
            msg = f"check {check_name} has no execution"
            raise StackError(msg)
        row = _CheckRow.model_validate(rows[0])
        if row.evaluation is None:
            msg = f"check {check_name} has no result yet in run {row.runId}"
            raise StackError(msg)
        return CheckExecution(run_id=row.runId, success=row.evaluation.success, severity=row.evaluation.severity)

    def settle(self) -> None:
        """Wait for a tick that the daemon evaluated before the schedule stopped."""
        self._clock.sleep(self._limits.settle_seconds)


@contextmanager
def stopped_schedule(chain: Chain) -> Generator[frozenset[str]]:
    """Stop the chain schedule for the block and reset it afterwards.

    Args:
        chain: Chain that controls the schedule.

    Yields:
        Run ids of the code location after the last active run ended.
    """
    chain.pause_schedule(CHAIN_SCHEDULE_NAME)
    try:
        chain.settle()
        chain.wait_idle()
        yield chain.location_run_ids()
    finally:
        chain.resume_schedule(CHAIN_SCHEDULE_NAME)
