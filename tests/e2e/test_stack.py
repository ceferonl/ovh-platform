"""Offline tests for the Dagster and DuckLake control in `e2e/stack.py`."""

import json
import os
import subprocess
import sys
import uuid
from collections import defaultdict, deque
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import polars as pl
import psycopg2
import pytest
from psycopg2.extensions import connection
from tests.conftest import Postgres

from seed.generate import generate
from seed.source import TABLES, drop_tables, ensure_cdc_publication, load
from srdp.orchestration.chain import ACTIVE_RUN_STATUSES, CHAIN_JOB_NAME, CHAIN_SCHEDULE_NAME
from srdp.orchestration.freshness import FRESHNESS_SENSOR_NAME
from stack import (
    ACTIVE_RUNS,
    ASSET_NODE,
    CDC_OFFSETS_SCRIPT,
    CHECK_EXECUTIONS,
    DAGSTER_CONTAINER,
    LAUNCH_RUN,
    LOCATION_RUNS,
    PUBLISH_EMPTY_SOURCE_SCRIPT,
    READ_SCRIPT,
    RESET_SCHEDULE,
    RUN_STATUS,
    SCHEDULE_ID,
    SENSOR_TAG,
    STOP_SCHEDULE,
    Chain,
    CheckExecution,
    CommandError,
    RunLimits,
    Runner,
    StackError,
    cdc_offsets,
    container_now,
    docker_graphql,
    docker_runner,
    publish_empty_source,
    read_frame,
    seed,
    seed_log,
    seed_with_cdc,
    stopped_schedule,
    wait_for_cdc,
)

SETTLE = 30.0


class FakeClock:
    """Clock that adds each sleep to a counter."""

    def __init__(self, log: list[str] | None = None) -> None:
        """Start at time zero, optionally sharing an event log with a GraphQL fake."""
        self.now = 0.0
        self.sleeps: list[float] = []
        self._log = log

    def sleep(self, seconds: float) -> None:
        """Advance the time."""
        self.sleeps.append(seconds)
        if self._log is not None:
            self._log.append("sleep")
        self.now += seconds

    def monotonic(self) -> float:
        """Return the time."""
        return self.now


class FakeGraphQL:
    """GraphQL fake that keeps a queue of answers per document constant."""

    def __init__(self, log: list[str] | None = None) -> None:
        """Start without answers, optionally sharing an event log with a clock."""
        self.log = log if log is not None else []
        self.answers: dict[str, deque[Mapping[str, object]]] = defaultdict(deque)
        self.calls: list[tuple[str, Mapping[str, object]]] = []

    def add(self, document: str, *answers: Mapping[str, object]) -> None:
        """Queue answers for a document."""
        self.answers[document].extend(answers)

    def __call__(self, document: str, variables: Mapping[str, object]) -> Mapping[str, object]:
        """Record the call and return the next answer."""
        self.calls.append((document, variables))
        self.log.append(document)
        queue = self.answers[document]
        if not queue:
            msg = "no answer left"
            raise AssertionError(msg)
        return queue[0] if len(queue) == 1 else queue.popleft()

    def documents(self) -> list[str]:
        """Return the documents in call order."""
        return [document for document, _ in self.calls]


def launched(run_id: str = "run-1") -> Mapping[str, object]:
    return {"launchRun": {"__typename": "LaunchRunSuccess", "run": {"runId": run_id}}}


def status(value: str, steps: Sequence[tuple[str, str]] = ()) -> Mapping[str, object]:
    stats = [{"stepKey": key, "status": step_status} for key, step_status in steps]
    return {"runOrError": {"__typename": "Run", "runId": "run-1", "status": value, "stepStats": stats}}


def runs(*items: tuple[str, Mapping[str, str]]) -> Mapping[str, object]:
    results = [
        {
            "runId": run_id,
            "jobName": CHAIN_JOB_NAME,
            "status": "STARTED",
            "tags": [{"key": key, "value": value} for key, value in tags.items()],
        }
        for run_id, tags in items
    ]
    return {"runsOrError": {"__typename": "Runs", "results": results}}


def ok(name: str, typename: str) -> Mapping[str, object]:
    return {name: {"__typename": typename}}


def schedule_found(state_id: str = "sched-1") -> Mapping[str, object]:
    return {"scheduleOrError": {"__typename": "Schedule", "scheduleState": {"id": state_id}}}


def schedule_missing() -> Mapping[str, object]:
    return {"scheduleOrError": {"__typename": "ScheduleNotFoundError"}}


def make_chain(graphql: FakeGraphQL, clock: FakeClock) -> Chain:
    return Chain(graphql, RunLimits(), clock)


def materialize_with(
    runs_answer: Mapping[str, object], known: frozenset[str] = frozenset(), *statuses: Mapping[str, object]
) -> str:
    clock = FakeClock()
    graphql = FakeGraphQL()
    graphql.add(LAUNCH_RUN, launched())
    graphql.add(RUN_STATUS, *(statuses or (status("SUCCESS"),)))
    graphql.add(LOCATION_RUNS, runs_answer)
    return make_chain(graphql, clock).materialize(known)


def test_materialize_returns_run_id() -> None:
    """Launch, STARTED, SUCCESS gives the new run id."""
    clock = FakeClock()
    graphql = FakeGraphQL()
    graphql.add(LAUNCH_RUN, launched())
    graphql.add(RUN_STATUS, status("STARTED"), status("SUCCESS"))
    graphql.add(LOCATION_RUNS, runs(("run-1", {})))
    assert make_chain(graphql, clock).materialize(frozenset()) == "run-1"
    variables = str(graphql.calls[0][1])
    assert "hr" in variables
    assert "__repository__" in variables
    assert CHAIN_JOB_NAME in variables
    assert clock.sleeps == [2.0]


def test_launch_then_await_returns_none() -> None:
    """Launch returns the id and await_run accepts a successful run."""
    graphql = FakeGraphQL()
    graphql.add(LAUNCH_RUN, launched())
    graphql.add(RUN_STATUS, status("SUCCESS"))
    graphql.add(LOCATION_RUNS, runs(("run-1", {})))
    chain = make_chain(graphql, FakeClock())
    assert chain.launch() == "run-1"
    assert chain.await_run("run-1", frozenset()) is None


def test_await_run_flags_foreign_run() -> None:
    """A foreign run that appears during the cut fails await_run."""
    graphql = FakeGraphQL()
    graphql.add(RUN_STATUS, status("SUCCESS"))
    graphql.add(LOCATION_RUNS, runs(("run-1", {}), ("other", {})))
    with pytest.raises(StackError, match="another session uses the stack: other"):
        make_chain(graphql, FakeClock()).await_run("run-1", frozenset())


def test_launch_failure_names_typename() -> None:
    """A launch error in `data` names its `__typename`."""
    graphql = FakeGraphQL()
    graphql.add(LAUNCH_RUN, {"launchRun": {"__typename": "PythonError", "message": "password=x"}})
    with pytest.raises(StackError) as err:
        make_chain(graphql, FakeClock()).materialize(frozenset())
    assert "PythonError" in str(err.value)
    assert "password" not in str(err.value)


def test_failed_run_names_steps_not_message() -> None:
    """A failed run names run id and failed steps, never an error text."""
    failed = status(
        "FAILURE",
        [("silver_hr_employment", "FAILURE"), ("bronze_x", "SUCCESS")],
    )
    run = failed["runOrError"]
    assert isinstance(run, dict)
    run["stepStats"][0]["error"] = {"message": "password=x"}
    with pytest.raises(StackError) as err:
        materialize_with(runs(("run-1", {})), frozenset(), failed)
    message = str(err.value)
    assert "silver_hr_employment" in message
    assert "run-1" in message
    assert "bronze_x" not in message
    assert "password=x" not in message


def test_canceled_run_fails() -> None:
    """A canceled run is an error that names the status."""
    with pytest.raises(StackError, match="CANCELED"):
        materialize_with(runs(("run-1", {})), frozenset(), status("CANCELED"))


def test_run_timeout_names_last_status() -> None:
    """A run that stays QUEUED fails after the run timeout."""
    graphql = FakeGraphQL()
    graphql.add(LAUNCH_RUN, launched())
    graphql.add(RUN_STATUS, status("QUEUED"))
    clock = FakeClock()
    with pytest.raises(StackError) as err:
        make_chain(graphql, clock).materialize(frozenset())
    assert "QUEUED" in str(err.value)
    assert "run-1" in str(err.value)
    assert clock.now >= RunLimits().run_timeout


def test_foreign_run_fails() -> None:
    """A run outside the snapshot means another session uses the stack."""
    with pytest.raises(StackError, match="another session uses the stack: run-x"):
        materialize_with(runs(("run-1", {}), ("run-x", {})), frozenset({"run-0"}))


def test_snapshot_run_is_not_foreign() -> None:
    """A run from the snapshot is no error."""
    assert materialize_with(runs(("run-1", {}), ("run-0", {})), frozenset({"run-0"})) == "run-1"


def test_materialize_ignores_freshness_run() -> None:
    """A run of the freshness sensor is no error."""
    answer = runs(("run-1", {}), ("run-f", {SENSOR_TAG: FRESHNESS_SENSOR_NAME}))
    assert materialize_with(answer) == "run-1"


def test_foreign_run_with_other_sensor_fails() -> None:
    """A run of another sensor is foreign."""
    answer = runs(("run-1", {}), ("run-s", {SENSOR_TAG: "other_sensor"}))
    with pytest.raises(StackError, match="run-s"):
        materialize_with(answer)


def test_wait_idle_waits_for_active_run() -> None:
    """One active run, then none: wait_idle polls twice."""
    clock = FakeClock()
    graphql = FakeGraphQL()
    graphql.add(ACTIVE_RUNS, runs(("run-a", {})), runs())
    make_chain(graphql, clock).wait_idle()
    assert clock.monotonic() == RunLimits().poll_interval
    first = graphql.calls[0][1]
    assert [s.value for s in ACTIVE_RUN_STATUSES] == _statuses(first)


def _statuses(variables: Mapping[str, object]) -> list[str]:
    flt = variables["filter"]
    assert isinstance(flt, dict)
    return list(flt["statuses"])


def test_wait_idle_timeout_names_run() -> None:
    """A run that stays active fails after the idle timeout."""
    graphql = FakeGraphQL()
    graphql.add(ACTIVE_RUNS, runs(("run-a", {})))
    with pytest.raises(StackError) as err:
        make_chain(graphql, FakeClock()).wait_idle()
    assert "run-a" in str(err.value)
    assert CHAIN_JOB_NAME in str(err.value)


def _schedule_graphql(log: list[str] | None = None) -> FakeGraphQL:
    graphql = FakeGraphQL(log)
    graphql.add(SCHEDULE_ID, schedule_found())
    graphql.add(STOP_SCHEDULE, ok("stopRunningSchedule", "ScheduleStateResult"))
    graphql.add(RESET_SCHEDULE, ok("resetSchedule", "ScheduleStateResult"))
    graphql.add(ACTIVE_RUNS, runs())
    graphql.add(LOCATION_RUNS, runs(("run-1", {}), ("run-0", {})))
    return graphql


def test_paused_schedule_settles_then_waits() -> None:
    """Stop, settle 30 s, wait for idle, snapshot, then reset."""
    log: list[str] = []
    clock = FakeClock(log)
    graphql = _schedule_graphql(log)
    with stopped_schedule(make_chain(graphql, clock)) as snapshot:
        assert snapshot == frozenset({"run-1", "run-0"})
        assert clock.sleeps == [SETTLE]
    assert log == [SCHEDULE_ID, STOP_SCHEDULE, "sleep", ACTIVE_RUNS, LOCATION_RUNS, RESET_SCHEDULE]


def test_missing_chain_schedule_fails() -> None:
    """The demo needs the chain schedule, so its absence is an error."""
    graphql = _schedule_graphql()
    graphql.answers[SCHEDULE_ID].clear()
    graphql.add(SCHEDULE_ID, schedule_missing())
    with (
        pytest.raises(StackError, match="ScheduleNotFoundError"),
        stopped_schedule(make_chain(graphql, FakeClock())),
    ):
        pytest.fail("body must not run")


def _fail_inside(chain: Chain) -> None:
    with stopped_schedule(chain):
        msg = "boom"
        raise RuntimeError(msg)


def test_schedule_resumed_after_error() -> None:
    """An error in the with block still resets the schedule."""
    graphql = _schedule_graphql()
    with pytest.raises(RuntimeError):
        _fail_inside(make_chain(graphql, FakeClock()))
    assert graphql.documents()[-1] == RESET_SCHEDULE


def test_schedule_resumed_after_idle_timeout() -> None:
    """A failed wait_idle still resets the schedule."""
    graphql = _schedule_graphql()
    graphql.answers[ACTIVE_RUNS].clear()
    graphql.add(ACTIVE_RUNS, runs(("run-a", {})))
    with pytest.raises(StackError, match="run-a"), stopped_schedule(make_chain(graphql, FakeClock())):
        pytest.fail("body must not run")
    assert graphql.documents()[-1] == RESET_SCHEDULE


def test_schedule_lookup_error_names_typename() -> None:
    """A failed schedule lookup names its `__typename`."""
    graphql = FakeGraphQL()
    graphql.add(SCHEDULE_ID, {"scheduleOrError": {"__typename": "PythonError"}})
    with pytest.raises(StackError, match="PythonError"):
        make_chain(graphql, FakeClock()).pause_schedule(CHAIN_SCHEDULE_NAME)


def test_pause_error_names_typename() -> None:
    """A failed stop names its `__typename`."""
    graphql = FakeGraphQL()
    graphql.add(SCHEDULE_ID, schedule_found())
    graphql.add(STOP_SCHEDULE, ok("stopRunningSchedule", "UnauthorizedError"))
    with pytest.raises(StackError, match="UnauthorizedError"):
        make_chain(graphql, FakeClock()).pause_schedule(CHAIN_SCHEDULE_NAME)


def test_resume_error_names_typename() -> None:
    """A failed reset names its `__typename`."""
    graphql = FakeGraphQL()
    graphql.add(RESET_SCHEDULE, ok("resetSchedule", "PythonError"))
    with pytest.raises(StackError, match="PythonError"):
        make_chain(graphql, FakeClock()).resume_schedule(CHAIN_SCHEDULE_NAME)


def test_latest_check_parses_execution() -> None:
    """The newest check execution becomes a CheckExecution."""
    graphql = FakeGraphQL()
    graphql.add(
        CHECK_EXECUTIONS,
        {
            "assetCheckExecutions": [
                {"runId": "run-1", "evaluation": {"success": False, "severity": "WARN"}},
            ]
        },
    )
    result = make_chain(graphql, FakeClock()).latest_check(["gold", "hr_contract"], "fresh")
    assert result == CheckExecution(run_id="run-1", success=False, severity="WARN")
    assert graphql.calls[0][1]["assetKey"] == {"path": ["gold", "hr_contract"]}
    assert graphql.calls[0][1]["checkName"] == "fresh"


def test_docker_runner_error_hides_io(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed docker call names argv and exit code, not stdin or stderr."""

    def fake_run(argv: Sequence[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(argv, 3, stdout=b"", stderr=b"password=x")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(StackError) as err:
        docker_runner()(["exec", "c"], b"secret")
    message = str(err.value)
    assert "exec c" in message
    assert "3" in message
    assert "secret" not in message
    assert "password" not in message


def test_docker_runner_timeout_names_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    """A docker timeout is a StackError with argv."""

    def fake_run(argv: Sequence[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(argv, 1)

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(StackError, match="exec c"):
        docker_runner(1)(["exec", "c"], None)


def test_seed_failure_names_command() -> None:
    """A failed seed names the command, exit code and the recipe."""

    def runner(argv: Sequence[str], stdin: bytes | None) -> bytes:
        raise CommandError(argv, 7)

    with pytest.raises(StackError) as err:
        seed(runner, "reset")
    message = str(err.value)
    assert "seed reset" in message
    assert "just hr-seed reset" in message
    assert "7" in message


def test_seed_log_returns_output() -> None:
    """seed_log sends the stderr log to stdout and returns it as text."""
    calls: list[Sequence[str]] = []

    def runner(argv: Sequence[str], stdin: bytes | None) -> bytes:
        calls.append(argv)
        return b"INFO seed.source: Set fte 1.0 on contract 100042-1.\n"

    assert "Set fte 1.0 on contract 100042-1." in seed_log(runner, "mutate-fte")
    assert list(calls[0][:4]) == ["exec", DAGSTER_CONTAINER, "python", "-c"]
    assert calls[0][-1] == "mutate-fte"


def test_seed_log_failure_names_command() -> None:
    """A failing seed_log names the command and the exit code, not the output."""

    def runner(argv: Sequence[str], stdin: bytes | None) -> bytes:
        raise CommandError(argv, 1)

    with pytest.raises(StackError, match="seed mutate-fte failed with exit code 1"):
        seed_log(runner, "mutate-fte")


def test_read_frame_error_names_class_only() -> None:
    """An ERROR line from the script names the class only."""

    def runner(argv: Sequence[str], stdin: bytes | None) -> bytes:
        return b"ERROR CatalogException"

    with pytest.raises(StackError, match="CatalogException"):
        read_frame(runner, "select 1", [])


def test_read_frame_parses_ipc_stream() -> None:
    """A query result in an Arrow IPC stream becomes a DataFrame."""
    expected = pl.DataFrame({"contract_id": ["a", "b"]})
    seen: list[bytes | None] = []

    def runner(argv: Sequence[str], stdin: bytes | None) -> bytes:
        seen.append(stdin)
        return expected.write_ipc_stream(None).getvalue()

    assert read_frame(runner, "select ?", ["x", 1]).equals(expected)
    assert json.loads(seen[0] or b"") == {"sql": "select ?", "params": ["x", 1]}


NOISY_LAKE = """
import os
import duckdb

class LakeSettings:
    pass

class Catalog:
    def connect(self):
        print("python noise")
        os.write(1, b"native noise")
        return duckdb.connect()

def get_lake_catalog(settings):
    return Catalog()
"""


def test_read_script_keeps_stdout_for_arrow(tmp_path: Path) -> None:
    """Output of the catalog setup on stdout does not break the Arrow stream."""
    package = tmp_path / "srdp" / "io"
    package.mkdir(parents=True)
    (tmp_path / "srdp" / "__init__.py").write_text("")
    (package / "__init__.py").write_text("")
    (package / "lake.py").write_text(NOISY_LAKE)
    env = {**os.environ, "PYTHONPATH": str(tmp_path)}

    def runner(argv: Sequence[str], stdin: bytes | None) -> bytes:
        assert argv[-1] == READ_SCRIPT
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-c", argv[-1]], input=stdin, capture_output=True, env=env, timeout=60, check=True
        )
        return done.stdout

    frame = read_frame(runner, "select ? as name, ? as n", ["x", 1])
    assert frame.to_dicts() == [{"name": "x", "n": 1}]


def test_container_now_is_timezone_aware() -> None:
    """The container time parses with its UTC offset."""

    def runner(argv: Sequence[str], stdin: bytes | None) -> bytes:
        return b"2026-12-22T10:00:00+00:00\n"

    assert container_now(runner).utcoffset() == timedelta(0)


def test_graphql_errors_name_count_and_path() -> None:
    """GraphQL errors name the count and first path, not the message."""
    body = {"errors": [{"message": "password=x", "path": ["launchRun"]}], "data": None}

    def runner(argv: Sequence[str], stdin: bytes | None) -> bytes:
        return json.dumps(body).encode()

    with pytest.raises(StackError) as err:
        docker_graphql(runner)("query", {})
    assert "1 error" in str(err.value)
    assert "launchRun" in str(err.value)
    assert "password" not in str(err.value)


def test_check_without_evaluation_fails() -> None:
    """A check execution without an evaluation is still running."""
    graphql = FakeGraphQL()
    graphql.add(CHECK_EXECUTIONS, {"assetCheckExecutions": [{"runId": "run-1", "evaluation": None}]})
    with pytest.raises(StackError, match="run-1"):
        make_chain(graphql, FakeClock()).latest_check(["gold"], "fresh")


def asset_node(typename: str) -> Mapping[str, object]:
    return {"assetNodeOrError": {"__typename": typename}}


def test_has_asset_reads_the_typename() -> None:
    """has_asset is true for AssetNode and false for AssetNotFoundError."""
    graphql = FakeGraphQL()
    graphql.add(ASSET_NODE, asset_node("AssetNode"), asset_node("AssetNotFoundError"))
    chain = make_chain(graphql, FakeClock())
    assert chain.has_asset(["bronze", "hr_cdc_employee"]) is True
    assert chain.has_asset(["bronze", "hr_cdc_employee"]) is False
    assert graphql.calls[0][1] == {"assetKey": {"path": ["bronze", "hr_cdc_employee"]}}


def test_has_asset_error_names_typename() -> None:
    """Another typename than the two answers is an error that names it."""
    graphql = FakeGraphQL()
    graphql.add(ASSET_NODE, asset_node("PythonError"))
    with pytest.raises(StackError, match="PythonError"):
        make_chain(graphql, FakeClock()).has_asset(["bronze", "hr_cdc_employee"])


def offsets_runner(*sums: int) -> tuple[list[Sequence[str]], Runner]:
    calls: list[Sequence[str]] = []
    answers = deque(sums)

    def runner(argv: Sequence[str], stdin: bytes | None) -> bytes:
        calls.append(argv)
        value = answers[0] if len(answers) == 1 else answers.popleft()
        return f"{value}\n".encode()

    return calls, runner


def test_cdc_offsets_runs_script_in_dagster() -> None:
    """cdc_offsets runs the script in the Dagster code container and parses the sum."""
    calls, runner = offsets_runner(42)
    assert cdc_offsets(runner) == 42
    assert calls == [["exec", DAGSTER_CONTAINER, "python", "-c", CDC_OFFSETS_SCRIPT]]


def test_cdc_wait_returns_after_quiet() -> None:
    """The wait ends when the offsets rose and stayed equal for three seconds."""
    calls, runner = offsets_runner(10, 12, 14, 14, 14, 14)
    clock = FakeClock()
    wait_for_cdc(runner, clock, 10)
    assert len(calls) == 6
    assert sum(clock.sleeps) == 5


def test_cdc_wait_fails_without_rise() -> None:
    """Offsets that stay at their start value fail after 60 seconds."""
    _, runner = offsets_runner(10)
    clock = FakeClock()
    with pytest.raises(StackError, match="did not grow within 60 s"):
        wait_for_cdc(runner, clock, 10)
    assert clock.now >= 60


def test_cdc_wait_fails_without_quiet() -> None:
    """Offsets that rise at every poll fail after 60 seconds."""
    _, runner = offsets_runner(*range(11, 200))
    clock = FakeClock()
    with pytest.raises(StackError, match="did not settle within 60 s"):
        wait_for_cdc(runner, clock, 10)
    assert clock.now >= 60


FAKE_CDC = """
import json
from pathlib import Path

BROKER_TIMEOUT_SECONDS = 1.0
LOG = Path(__file__).with_name("log.json")


class Metadata:
    def __init__(self, topic):
        self.topics = {topic: type("Topic", (), {"partitions": {0: None, 1: None}})()}


class Consumer:
    def list_topics(self, topic, timeout):
        return Metadata(topic)

    def get_watermark_offsets(self, partition, timeout, cached):
        return 0, {"t.a": 3, "t.b": 5}[partition.topic] + partition.partition

    def close(self):
        LOG.write_text(json.dumps("closed"))


def kafka_consumer(settings, group_id):
    assert (settings, group_id) == ("hr settings", "hr group")
    return Consumer()
"""

FAKE_HR_CDC = """
class Source:
    consumer_group = "hr group"
    keys = {"a": "a_id", "b": "b_id"}

    def topic_name(self, table):
        return "t." + table


HR_CDC = Source()


def cdc_settings():
    return "hr settings"
"""


def test_cdc_script_sums_high_watermarks(tmp_path: Path) -> None:
    """The script prints the sum of the high watermarks of every partition and closes."""
    for name, source in (("etl", FAKE_HR_CDC), ("srdp", FAKE_CDC)):
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").write_text("")
        (tmp_path / name / "cdc.py").write_text(source)
    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", CDC_OFFSETS_SCRIPT], capture_output=True, env=env, timeout=60, check=True
    )
    assert int(done.stdout) == (3 + 4) + (5 + 6)
    assert json.loads((tmp_path / "srdp" / "log.json").read_text()) == "closed"


@pytest.fixture
def hr_source(postgres: Postgres, monkeypatch: pytest.MonkeyPatch) -> Iterator[connection]:
    """Connect to a fresh HR source with role hr_cdc, and point HR_SOURCE_DSN at it."""
    database = f"hr_{uuid.uuid4().hex[:8]}"
    postgres.createdb(database)
    dsn = f"postgresql://postgres:pw@127.0.0.1:{postgres.port}/{database}"
    monkeypatch.setenv("HR_SOURCE_DSN", dsn)
    with closing(psycopg2.connect(dsn)) as conn:
        execute(conn, "CREATE ROLE hr_cdc")
        yield conn
        # A role belongs to the whole server, which the tests of one worker share.
        conn.rollback()
        execute(conn, "DROP OWNED BY hr_cdc")
        execute(conn, "DROP ROLE hr_cdc")


def execute(conn: connection, statement: str) -> None:
    """Run one statement in its own transaction."""
    with conn, conn.cursor() as cur:
        cur.execute(statement)


def query(conn: connection, statement: str) -> list[tuple[object, ...]]:
    """Return the rows of one query."""
    with conn, conn.cursor() as cur:
        cur.execute(statement)
        return cur.fetchall()


def published_tables(conn: connection) -> set[object]:
    """Return the tables in publication hr_cdc."""
    return {row[0] for row in query(conn, "SELECT tablename FROM pg_publication_tables WHERE pubname = 'hr_cdc'")}


def row_counts(conn: connection) -> list[object]:
    """Return the number of rows of each source table."""
    return [query(conn, f"SELECT count(*) FROM {table}")[0][0] for table in TABLES]


def test_publish_empty_source_restores_the_tables(hr_source: connection) -> None:
    """After a reset the script publishes three empty tables, and the load of init then succeeds."""
    load(hr_source, generate())
    ensure_cdc_publication(hr_source)
    drop_tables(hr_source)
    assert published_tables(hr_source) == set()
    exec(PUBLISH_EMPTY_SOURCE_SCRIPT, {})  # noqa: S102
    assert published_tables(hr_source) == set(TABLES)
    assert row_counts(hr_source) == [0, 0, 0]
    load(hr_source, generate())
    assert row_counts(hr_source) == [frame.height for frame in generate()]


@pytest.mark.parametrize("statement", [None, "CREATE PUBLICATION hr_cdc FOR ALL TABLES"])
def test_publish_empty_source_keeps_all_tables(hr_source: connection, statement: str | None) -> None:
    """With a publication FOR ALL TABLES, or without a publication, the script changes nothing."""
    if statement is not None:
        execute(hr_source, statement)
    publications = "SELECT oid, pubname, puballtables FROM pg_publication"
    before = query(hr_source, publications)
    exec(PUBLISH_EMPTY_SOURCE_SCRIPT, {})  # noqa: S102
    assert query(hr_source, publications) == before
    assert query(hr_source, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'") == []


def test_publish_empty_source_failure_hides_the_dsn() -> None:
    """A failed script gives an error with its name and exit code only."""

    def runner(argv: Sequence[str], stdin: bytes | None) -> bytes:
        raise CommandError(argv, 1)

    with pytest.raises(StackError) as caught:
        publish_empty_source(runner)
    assert str(caught.value) == "publish_empty_source failed with exit code 1"


def cdc_calls(command: str) -> list[Sequence[str]]:
    """Return the commands that seed_with_cdc runs in the Dagster container, with topics that grow after the seed."""
    calls: list[Sequence[str]] = []

    def runner(argv: Sequence[str], stdin: bytes | None) -> bytes:
        assert list(argv[:3]) == ["exec", DAGSTER_CONTAINER, "python"]
        calls.append(argv[3:])
        return b"12" if ["-m", "seed", command] in calls else b"10"

    seed_with_cdc(runner, FakeClock(), command)
    return calls


def test_init_publishes_before_the_load() -> None:
    """Init reads the offsets, publishes the empty tables, loads the rows and then waits for the topics."""
    offsets = ["-c", CDC_OFFSETS_SCRIPT]
    calls = cdc_calls("init")
    assert calls[:3] == [offsets, ["-c", PUBLISH_EMPTY_SOURCE_SCRIPT], ["-m", "seed", "init"]]
    assert calls[3:]
    assert all(call == offsets for call in calls[3:])


@pytest.mark.parametrize("command", ["reset", "mutate-fte"])
def test_other_commands_skip_the_publication(command: str) -> None:
    """Another command runs between the offsets and the wait, without the publication script."""
    offsets = ["-c", CDC_OFFSETS_SCRIPT]
    calls = cdc_calls(command)
    assert calls[:2] == [offsets, ["-m", "seed", command]]
    assert calls[2:]
    assert all(call == offsets for call in calls[2:])
