"""Tests for the OpenMetadata setup and check of a pad C environment."""

import json
import subprocess
import sys
import threading
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import override

import pytest

from srdp.setup import padc_openmetadata
from srdp.setup.padc_env import Cluster, Waiter
from srdp.setup.padc_openmetadata import Dagster, ModuleResult, SensorRef, check, find_sensor, main, setup

RUNNING = SensorRef("hr", "__repository__", "hr_openmetadata_sensor", "state-1", "RUNNING")
STOPPED = SensorRef("hr", "__repository__", "hr_openmetadata_sensor", "state-1", "STOPPED")
RC5 = SensorRef("hhs-hr", "__repository__", "hhs_hr_openmetadata_sensor", "state-2", "RUNNING")
OK = ModuleResult(0, "", "")


class FakeDagster(Dagster):
    """A workspace that shows its sensors from the given reload on."""

    def __init__(
        self,
        events: list[str],
        sensors: Sequence[SensorRef] = (RUNNING,),
        shown_after: int = 1,
        errors: Sequence[str] = (),
    ) -> None:
        """Store the event list, the sensors, the reloads before they show and the load errors."""
        self.errors = tuple(errors)
        self.events = events
        self.sensors = tuple(sensors)
        self.shown_after = shown_after
        self.reloads = 0

    def reload(self) -> None:
        """Record a reload."""
        self.reloads += 1
        self.events.append("reload")

    def openmetadata_sensors(self) -> tuple[SensorRef, ...]:
        """Return the sensors once enough reloads ran."""
        return self.sensors if self.reloads >= self.shown_after else ()

    def load_errors(self) -> tuple[str, ...]:
        """Return the load errors."""
        return self.errors

    def start(self, sensor: SensorRef) -> None:
        """Record a start."""
        self.events.append(f"start {sensor.name}")

    def stop(self, sensor: SensorRef) -> None:
        """Record a stop."""
        self.events.append(f"stop {sensor.name}")


def waiter(attempts: int = 30) -> Waiter:
    """Return a waiter that does not sleep."""
    return Waiter(attempts=attempts, sleep=lambda _: None)


def cluster(events: list[str], ready: Sequence[bool] = (True,)) -> Cluster:
    """Return a cluster whose openmetadata HelmRelease has the next readiness on each list call."""
    answers = iter(ready)

    def kubectl(*_args: str) -> str:
        status = "True" if next(answers) else "False"
        events.append("ready openmetadata" if status == "True" else "not ready openmetadata")
        item = {
            "metadata": {"namespace": "srdp", "name": "openmetadata"},
            "status": {"conditions": [{"type": "Ready", "status": status, "message": "installing"}]},
        }
        return json.dumps({"items": [item]})

    return Cluster(kubectl)


def run_setup(
    results: Sequence[ModuleResult],
    attempts: int = 30,
    sensor: SensorRef = RUNNING,
    events: list[str] | None = None,
    ready: Sequence[bool] = (True,),
) -> list[str]:
    """Run ``setup`` without sleeps and give each module call the next result."""
    events = [] if events is None else events
    answers = iter(results)

    def run_module(_location: str, module: str) -> ModuleResult:
        events.append(f"module {module}")
        return next(answers)

    waiters = (waiter(), waiter(attempts))
    setup(cluster(events, ready), FakeDagster(events, [sensor]), run_module, waiters)
    return events


def test_setup_order() -> None:
    """The sensor stops first and starts only after the setup exits 0."""
    events = run_setup(results=[OK])
    assert events == [
        "reload",
        "stop hr_openmetadata_sensor",
        "ready openmetadata",
        "module etl.openmetadata_setup",
        "start hr_openmetadata_sensor",
    ]


@pytest.mark.parametrize(
    "failure",
    [
        ModuleResult(1, "MISSING: table hr_source.hr.public.x\n", ""),
        ModuleResult(1, "", "OPENMETADATA_URL is not set\n"),
    ],
)
def test_setup_retries(failure: ModuleResult) -> None:
    """A missing table, an old pod or a blocked account is tried again."""
    events = run_setup(results=[failure, OK])
    assert events.count("module etl.openmetadata_setup") == 2
    assert events[-1] == "start hr_openmetadata_sensor"


def test_setup_waits_for_the_release() -> None:
    """The module runs only after the HelmRelease is Ready."""
    events = run_setup(results=[OK], ready=[False, True])
    assert events[2:5] == ["not ready openmetadata", "ready openmetadata", "module etl.openmetadata_setup"]


def test_setup_timeout_keeps_sensor_stopped() -> None:
    """After the last attempt the error holds the last output and the sensor stays stopped."""
    events: list[str] = []
    with pytest.raises(TimeoutError, match="MISSING: table x"):
        run_setup(results=[ModuleResult(1, "MISSING: table x\n", "")] * 2, attempts=2, events=events)
    assert not [event for event in events if event.startswith("start")]


class RestartingDagster(FakeDagster):
    """A webserver that fails the first reload and the first start, such as during a rollout."""

    @override
    def reload(self) -> None:
        """Fail the first reload."""
        super().reload()
        if self.reloads == 1:
            msg = "kubectl exec failed: connection refused"
            raise RuntimeError(msg)

    @override
    def start(self, sensor: SensorRef) -> None:
        """Fail the first start."""
        first = not any(event.startswith("start") for event in self.events)
        super().start(sensor)
        if first:
            msg = "kubectl exec failed: connection refused"
            raise RuntimeError(msg)


def test_restarting_webserver_is_retried() -> None:
    """A webserver that is briefly away does not end the reload or the start of the sensor."""
    events: list[str] = []
    setup(cluster(events), RestartingDagster(events), lambda *_: OK, (waiter(), waiter()))
    assert events.count("reload") == 2
    assert events.count("start hr_openmetadata_sensor") == 2


def test_lasting_error_is_in_the_timeout() -> None:
    """The timeout of the search holds the last error of the webserver."""
    with pytest.raises(TimeoutError, match="connection refused"):
        find_sensor(RestartingDagster([]), waiter(attempts=1))


def test_stopped_sensor_is_not_stopped_again() -> None:
    """A stopped sensor is only started."""
    events = run_setup(results=[OK], sensor=STOPPED)
    assert not [event for event in events if event.startswith("stop")]
    assert events[-1] == "start hr_openmetadata_sensor"


def test_sensor_appears_after_reload() -> None:
    """Each search reloads first, until the sensor shows."""
    events: list[str] = []
    assert find_sensor(FakeDagster(events, shown_after=2), waiter()) == RUNNING
    assert events == ["reload", "reload"]


def test_check_reloads_before_the_search() -> None:
    """The check finds a sensor that shows after a reload and runs in its location."""
    calls: list[tuple[str, str]] = []

    def run_module(location: str, module: str) -> ModuleResult:
        calls.append((location, module))
        return ModuleResult(1, "MISSING: table x\n", "")

    result = check(FakeDagster([], [RC5], shown_after=2), run_module, waiter())
    assert result.code == 1
    assert calls == [("hhs-hr", "etl.openmetadata_check")]


def test_two_sensors_are_refused() -> None:
    """Two matching sensors stop the recipe with both names."""
    with pytest.raises(ValueError, match=r"hr_openmetadata_sensor.*hhs_hr_openmetadata_sensor"):
        find_sensor(FakeDagster([], [RUNNING, RC5]), waiter())


def test_no_sensor_times_out() -> None:
    """A workspace without the sensor ends in a timeout."""
    with pytest.raises(TimeoutError, match="openmetadata_sensor"):
        find_sensor(FakeDagster([], []), waiter(2))


def test_timeout_names_the_load_error() -> None:
    """Without a sensor the timeout holds the load error of a code location."""
    dagster = FakeDagster([], [], errors=["code location hr: ImportError: no module x"])
    with pytest.raises(TimeoutError, match="code location hr: ImportError: no module x"):
        find_sensor(dagster, waiter(2))


def test_other_load_error_does_not_stop() -> None:
    """A broken code location does not matter when the sensor is there."""
    assert find_sensor(FakeDagster([], errors=["code location broken: boom"]), waiter()) == RUNNING


def test_load_errors_keep_the_first_line() -> None:
    """Each failed location gives its name and the first line of its message."""
    entries = [
        {"name": "broken", "locationOrLoadError": {"__typename": "PythonError", "message": "Boom: x\n  trace\n"}},
        {"name": "loading", "locationOrLoadError": None},
        {"name": "hr", "locationOrLoadError": {"__typename": "RepositoryLocation", "repositories": []}},
    ]
    answer = {"data": {"workspaceOrError": {"__typename": "Workspace", "locationEntries": entries}}}
    calls: list[tuple[str, ...]] = []
    assert graphql_kubectl(answer, calls).load_errors() == ("code location broken: Boom: x",)
    query = json.loads(calls[0][-1])["query"]
    assert "locationOrLoadError { __typename ... on PythonError { message }" in query


def test_hanging_module_ends_the_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    """A kubectl exec that exceeds the timeout gives a failed result, above the HTTP timeouts of the module."""
    timeouts: list[float] = []

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        timeout = kwargs["timeout"]
        assert isinstance(timeout, int)
        timeouts.append(timeout)
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(padc_openmetadata.shutil, "which", lambda _: "kubectl")
    monkeypatch.setattr(padc_openmetadata.subprocess, "run", run)
    result = padc_openmetadata.run_in_pod("hr", "etl.openmetadata_setup")
    assert result.code != 0
    assert "etl.openmetadata_setup did not end within 600 seconds" in result.stderr
    assert timeouts == [600]


def graphql_kubectl(answer: object, calls: list[tuple[str, ...]]) -> Dagster:
    """Return a Dagster whose webserver gives one answer."""

    def kubectl(*args: str) -> str:
        calls.append(args)
        return json.dumps(answer)

    return Dagster(kubectl)


def test_reload_sends_mutation() -> None:
    """The reload goes to the webserver pod as a GraphQL mutation."""
    calls: list[tuple[str, ...]] = []
    graphql_kubectl({"data": {"reloadWorkspace": {"__typename": "Workspace"}}}, calls).reload()
    (args,) = calls
    assert args[:6] == ("exec", "--namespace", "srdp", "--container", "dagster", "deployment/srdp-dagster-webserver")
    assert "http://localhost:80/graphql" in args[-2]
    assert "reloadWorkspace" in json.loads(args[-1])["query"]


def test_sensors_match_on_the_suffix() -> None:
    """Both location names give their sensor, and other sensors and failed locations are left out."""

    def sensor(name: str, state_id: str) -> dict[str, object]:
        return {"name": name, "sensorState": {"id": state_id, "status": "RUNNING"}}

    repository = {
        "name": "__repository__",
        "sensors": [sensor("hhs_hr_openmetadata_sensor", "state-2"), sensor("a", "b")],
    }
    entries = [
        {"name": "broken", "locationOrLoadError": {"__typename": "PythonError"}},
        {"name": "loading", "locationOrLoadError": None},
        {"name": "hhs-hr", "locationOrLoadError": {"__typename": "RepositoryLocation", "repositories": [repository]}},
    ]
    answer = {"data": {"workspaceOrError": {"__typename": "Workspace", "locationEntries": entries}}}
    assert graphql_kubectl(answer, []).openmetadata_sensors() == (RC5,)


def test_sensors_match_without_prefix() -> None:
    """A sensor named openmetadata_sensor, without a domain prefix, is found."""
    sensor = {"name": "openmetadata_sensor", "sensorState": {"id": "state-3", "status": "STOPPED"}}
    repository = {"name": "__repository__", "sensors": [sensor]}
    location = {"__typename": "RepositoryLocation", "repositories": [repository]}
    entries = [{"name": "hr", "locationOrLoadError": location}]
    answer = {"data": {"workspaceOrError": {"__typename": "Workspace", "locationEntries": entries}}}

    found = graphql_kubectl(answer, []).openmetadata_sensors()

    assert found == (SensorRef("hr", "__repository__", "openmetadata_sensor", "state-3", "STOPPED"),)


@pytest.mark.parametrize(
    ("sensor_call", "field", "variables"),
    [
        (
            Dagster.start,
            "startSensor",
            {
                "sensorSelector": {
                    "repositoryLocationName": "hr",
                    "repositoryName": "__repository__",
                    "sensorName": "hr_openmetadata_sensor",
                }
            },
        ),
        (Dagster.stop, "stopSensor", {"id": "state-1"}),
    ],
)
def test_sensor_mutations(sensor_call: object, field: str, variables: dict[str, object]) -> None:
    """A start names the sensor by its selector and a stop by its state ID."""
    assert callable(sensor_call)
    typename = "Sensor" if field == "startSensor" else "StopSensorMutationResult"
    calls: list[tuple[str, ...]] = []
    sensor_call(graphql_kubectl({"data": {field: {"__typename": typename}}}, calls), RUNNING)
    body = json.loads(calls[0][-1])
    assert field in body["query"]
    assert body["variables"] == variables


@pytest.mark.parametrize(
    ("answer", "match"),
    [
        ({"errors": [{"message": "Unknown field"}]}, "Unknown field"),
        ({"data": {"reloadWorkspace": {"__typename": "UnauthorizedError", "message": "no"}}}, "UnauthorizedError"),
    ],
)
def test_graphql_error_raises(answer: object, match: str) -> None:
    """An error answer raises with its message or type."""
    with pytest.raises(RuntimeError, match=match):
        graphql_kubectl(answer, []).reload()


@contextmanager
def webserver(status: int, body: str) -> Generator[Dagster]:
    """Yield a Dagster whose real pod script posts to a local server with one answer."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body.encode())

        @override
        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def kubectl(*args: str) -> str:
        script = args[-2].replace("localhost:80", f"127.0.0.1:{server.server_port}")
        # Fixed argv, no shell: the script is the one under test.
        done = subprocess.run([sys.executable, "-c", script, args[-1]], capture_output=True, text=True, check=False)  # noqa: S603
        if done.returncode != 0:
            raise RuntimeError(done.stderr)
        return done.stdout

    try:
        yield Dagster(kubectl)
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    ("status", "body", "match"),
    [
        (
            500,
            '{"data": {"reloadWorkspace": {"__typename": "PythonError", "message": "boom"}}}',
            "^reloadWorkspace gave PythonError: boom$",
        ),
        (400, '{"errors": [{"message": "Unknown field"}]}', "^reloadWorkspace failed: Unknown field$"),
        (400, "No GraphQL query found in the request.", "^reloadWorkspace got no JSON: No GraphQL query found"),
    ],
)
def test_http_error_keeps_the_cause(status: int, body: str, match: str) -> None:
    """An HTTP error answer reaches the operator with its message."""
    with webserver(status, body) as dagster, pytest.raises(RuntimeError, match=match):
        dagster.reload()


def test_check_passes_exit_code(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """``check`` writes the output of the module and ends with its exit code."""
    sensor = {"name": "hr_openmetadata_sensor", "sensorState": {"id": "state-1", "status": "RUNNING"}}
    location = {"__typename": "RepositoryLocation", "repositories": [{"name": "r", "sensors": [sensor]}]}
    entries = [{"name": "hr", "locationOrLoadError": location}]

    def kubectl(*args: str) -> str:
        if "reloadWorkspace" in args[-1]:
            return json.dumps({"data": {"reloadWorkspace": {"__typename": "Workspace"}}})
        return json.dumps({"data": {"workspaceOrError": {"__typename": "Workspace", "locationEntries": entries}}})

    commands: list[list[str]] = []

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return subprocess.CompletedProcess(command, 3, "tables found: 1 of 2\n", "a log line\n")

    monkeypatch.setattr(padc_openmetadata, "run_kubectl", kubectl)
    monkeypatch.setattr(padc_openmetadata.shutil, "which", lambda _: "kubectl")
    monkeypatch.setattr(padc_openmetadata.subprocess, "run", run)
    with pytest.raises(SystemExit) as stop:
        main(["check"])
    assert stop.value.code == 3
    assert capsys.readouterr() == ("tables found: 1 of 2\n", "a log line\n")
    assert commands == [
        [
            "kubectl",
            "exec",
            "--namespace",
            "srdp",
            "deployment/srdp-dagster-user-deployments-hr",
            "--",
            "python",
            "-m",
            "etl.openmetadata_check",
        ]
    ]


def test_unknown_command_shows_usage() -> None:
    """A command other than setup or check ends with the usage line."""
    with pytest.raises(SystemExit, match="usage"):
        main(["drain"])
