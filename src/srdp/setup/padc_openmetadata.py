"""Set up and check OpenMetadata in the cluster of one pad C environment.

``setup`` stops the OpenMetadata sensor, waits for the HelmRelease, runs the setup module and starts the sensor.
``check`` runs the check module and ends with its exit code.
Both commands read no secret, because the modules run in the pod of the code location.

Run through ``just padc-openmetadata-setup <env>`` and ``just padc-check-openmetadata <env>``.
"""

import json
import logging
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import NotRequired, TypedDict

from srdp.setup.padc_env import HELM_RELEASE, Cluster, Waiter, run_kubectl

logger = logging.getLogger(__name__)

NAMESPACE = "srdp"
RELEASE = "openmetadata"
# The chart release names the code location, so the sensor and the location differ per release.
SENSOR_SUFFIX = "_openmetadata_sensor"
SETUP_MODULE = "etl.openmetadata_setup"
CHECK_MODULE = "etl.openmetadata_check"
SETUP_ATTEMPTS = 30
SETUP_INTERVAL_SECONDS = 60
# One run of a module sends many requests of at most 30 seconds each, so the limit is far above one request.
MODULE_TIMEOUT_SECONDS = 600
# The exit code of the timeout command.
TIMEOUT_EXIT_CODE = 124
LOG_LINES = 10
ERROR_TEXT_LENGTH = 200
USAGE = "usage: padc_openmetadata setup | check"

# A NetworkPolicy closes the webserver for other pods, so the request runs in its own pod.
# An HTTP error answer holds the cause in its body, so the script passes that body on.
GRAPHQL_SCRIPT = """import sys, urllib.error, urllib.request
headers = {"Content-Type": "application/json"}
request = urllib.request.Request("http://localhost:80/graphql", data=sys.argv[1].encode(), headers=headers)
try:
    response = urllib.request.urlopen(request, timeout=300)
except urllib.error.HTTPError as err:
    response = err
sys.stdout.write(response.read().decode())
"""
ERRORS = "... on PythonError { message } ... on UnauthorizedError { message }"
RELOAD_MUTATION = f"mutation {{ reloadWorkspace {{ __typename {ERRORS} }} }}"
SENSORS_QUERY = (
    "query { workspaceOrError { __typename ... on PythonError { message } ... on Workspace { locationEntries {"
    " name locationOrLoadError { __typename ... on PythonError { message } ... on RepositoryLocation {"
    " repositories { name sensors { name sensorState { id status } } } } } } } } }"
)
START_MUTATION = (
    "mutation($sensorSelector: SensorSelector!) { startSensor(sensorSelector: $sensorSelector) {"
    f" __typename {ERRORS} ... on SensorNotFoundError {{ message }} }} }}"
)
STOP_MUTATION = f"mutation($id: String) {{ stopSensor(id: $id) {{ __typename {ERRORS} }} }}"


class _SensorState(TypedDict):
    id: str
    status: str


class _Sensor(TypedDict):
    name: str
    sensorState: _SensorState


class _Repository(TypedDict):
    name: str
    sensors: list[_Sensor]


# The functional syntax keeps the key "__typename", which the class syntax would mangle.
_Location = TypedDict(
    "_Location",
    {"__typename": str, "message": NotRequired[str], "repositories": NotRequired[list[_Repository]]},
)


class _Entry(TypedDict):
    name: str
    locationOrLoadError: _Location | None


_Result = TypedDict(
    "_Result",
    {"__typename": str, "message": NotRequired[str], "locationEntries": NotRequired[list[_Entry]]},
)


class _Error(TypedDict):
    message: str


class _Response(TypedDict):
    data: NotRequired[dict[str, _Result]]
    errors: NotRequired[list[_Error]]


@dataclass(frozen=True)
class SensorRef:
    """One sensor in the Dagster workspace."""

    location: str
    repository: str
    name: str
    state_id: str
    status: str


@dataclass(frozen=True)
class ModuleResult:
    """The exit code and the output of a module in the pod."""

    code: int
    stdout: str
    stderr: str


RunModule = Callable[[str, str], ModuleResult]


class Dagster:
    """The GraphQL calls to the Dagster webserver."""

    def __init__(self, kubectl: Callable[..., str]) -> None:
        """Store the function that runs kubectl and returns its output."""
        self._kubectl = kubectl

    def reload(self) -> None:
        """Load the definitions of every code location again.

        Raises:
            RuntimeError: If kubectl fails or the webserver answers with an error.
        """
        self._call(RELOAD_MUTATION, {}, "reloadWorkspace", "Workspace")

    def openmetadata_sensors(self) -> tuple[SensorRef, ...]:
        """Return every sensor whose name ends in ``_openmetadata_sensor``.

        A code location that did not load has no sensors here.

        Raises:
            RuntimeError: If kubectl fails or the webserver answers with an error.
        """
        return tuple(
            SensorRef(
                location=entry["name"],
                repository=repository["name"],
                name=sensor["name"],
                state_id=sensor["sensorState"]["id"],
                status=sensor["sensorState"]["status"],
            )
            for entry in self._location_entries()
            for repository in (entry["locationOrLoadError"] or {}).get("repositories", [])
            for sensor in repository["sensors"]
            if sensor["name"].endswith(SENSOR_SUFFIX)
        )

    def load_errors(self) -> tuple[str, ...]:
        """Return the name and the first line of the error of every code location that did not load.

        Raises:
            RuntimeError: If kubectl fails or the webserver answers with an error.
        """
        return tuple(
            f"code location {entry['name']}: {location.get('message', '').partition(chr(10))[0]}"
            for entry in self._location_entries()
            if (location := entry["locationOrLoadError"]) and location["__typename"] == "PythonError"
        )

    def _location_entries(self) -> list[_Entry]:
        workspace = self._call(SENSORS_QUERY, {}, "workspaceOrError", "Workspace")
        return workspace.get("locationEntries", [])

    def start(self, sensor: SensorRef) -> None:
        """Start a sensor.

        Raises:
            RuntimeError: If kubectl fails or the webserver answers with an error.
        """
        selector = {
            "repositoryLocationName": sensor.location,
            "repositoryName": sensor.repository,
            "sensorName": sensor.name,
        }
        self._call(START_MUTATION, {"sensorSelector": selector}, "startSensor", "Sensor")

    def stop(self, sensor: SensorRef) -> None:
        """Stop a sensor.

        Raises:
            RuntimeError: If kubectl fails or the webserver answers with an error.
        """
        self._call(STOP_MUTATION, {"id": sensor.state_id}, "stopSensor", "StopSensorMutationResult")

    def _call(self, query: str, variables: dict[str, object], field: str, expected: str) -> _Result:
        """Post one operation and return the result of ``field`` when it has the expected type."""
        body = json.dumps({"query": query, "variables": variables})
        output = self._kubectl(
            "exec",
            "--namespace",
            NAMESPACE,
            "--container",
            "dagster",
            "deployment/srdp-dagster-webserver",
            "--",
            "python",
            "-c",
            GRAPHQL_SCRIPT,
            body,
        )
        try:
            response: _Response = json.loads(output)
        except json.JSONDecodeError as err:
            msg = f"{field} got no JSON: {output[:ERROR_TEXT_LENGTH]}"
            raise RuntimeError(msg) from err
        if errors := response.get("errors"):
            msg = f"{field} failed: {'; '.join(error['message'] for error in errors)}"
            raise RuntimeError(msg)
        result = response.get("data", {})[field]
        if result["__typename"] != expected:
            msg = f"{field} gave {result['__typename']}: {result.get('message', '')}"
            raise RuntimeError(msg)
        return result


def _errors_of(call: Callable[[], None]) -> list[str]:
    """Run a call to the webserver and return its error as a pending item, because a rollout can interrupt it."""
    try:
        call()
    except RuntimeError as err:
        return [str(err)]
    return []


def find_sensor(dagster: Dagster, waiter: Waiter) -> SensorRef:
    """Reload the workspace until it shows the OpenMetadata sensor.

    The webserver keeps the old definitions, without the sensor, until a reload.

    Args:
        dagster: The Dagster webserver.
        waiter: The limit of the search.

    Returns:
        The sensor.

    Raises:
        TimeoutError: If no sensor shows. The message holds the last error of the webserver and of each code location.
        ValueError: If more than one sensor matches.
    """
    found: list[SensorRef] = []

    def search() -> None:
        dagster.reload()
        sensors = dagster.openmetadata_sensors()
        if len(sensors) > 1:
            msg = f"more than one OpenMetadata sensor: {', '.join(s.name for s in sensors)}"
            raise ValueError(msg)
        found.extend(sensors)
        if not sensors:
            raise RuntimeError(", ".join((f"no sensor *{SENSOR_SUFFIX}", *dagster.load_errors())))

    waiter.until_empty("the OpenMetadata sensor", lambda: _errors_of(search))
    return found[0]


def _wait_for_release(cluster: Cluster, waiter: Waiter) -> None:
    def pending() -> list[str]:
        found = [r for r in cluster.list(HELM_RELEASE) if r.name == RELEASE]
        if not found:
            return [f"no HelmRelease {RELEASE}"]
        return [f"{r.label}: {r.message}" for r in found if not r.ready]

    waiter.until_empty(f"HelmRelease {RELEASE}", pending)


def _last_lines(result: ModuleResult) -> str:
    """Return the last lines of the output, with stdout last because it names the missing tables."""
    lines = result.stderr.splitlines()[-LOG_LINES:] + result.stdout.splitlines()[-LOG_LINES:]
    return "\n".join(lines)


def setup(cluster: Cluster, dagster: Dagster, run_module: RunModule, waiters: tuple[Waiter, Waiter]) -> None:
    """Stop the sensor, run the setup module until it exits 0, then start the sensor.

    The sensor logs in as admin, so it stays stopped until the setup has replaced the default password.
    It also stays stopped when the setup does not succeed.

    Args:
        cluster: The cluster of the environment.
        dagster: The Dagster webserver.
        run_module: Runs a module in the pod of a code location.
        waiters: The limit of the sensor, release and start waits, and the limit of the module attempts.

    Raises:
        TimeoutError: If a wait or the last module attempt fails. The message holds the last output.
        ValueError: If more than one sensor matches.
    """
    wait, attempts = waiters
    sensor = find_sensor(dagster, wait)
    if sensor.status == "RUNNING":
        logger.info("stopping sensor %s", sensor.name)
        dagster.stop(sensor)
    _wait_for_release(cluster, wait)

    def pending() -> list[str]:
        result = run_module(sensor.location, SETUP_MODULE)
        output = _last_lines(result)
        logger.info("%s exited %s\n%s", SETUP_MODULE, result.code, output)
        return [] if result.code == 0 else [output]

    attempts.until_empty("the OpenMetadata setup", pending)
    wait.until_empty(f"the start of sensor {sensor.name}", lambda: _errors_of(lambda: dagster.start(sensor)))


def check(dagster: Dagster, run_module: RunModule, waiter: Waiter) -> ModuleResult:
    """Run the check module in the code location of the sensor.

    Args:
        dagster: The Dagster webserver.
        run_module: Runs a module in the pod of a code location.
        waiter: The limit of the sensor search.

    Returns:
        The exit code and the output of the module.

    Raises:
        TimeoutError: If no sensor shows.
        ValueError: If more than one sensor matches.
    """
    return run_module(find_sensor(dagster, waiter).location, CHECK_MODULE)


def run_in_pod(location: str, module: str) -> ModuleResult:
    """Run a Python module in the Deployment of a code location.

    A run that exceeds ``MODULE_TIMEOUT_SECONDS`` gives a result with ``TIMEOUT_EXIT_CODE``.

    Raises:
        FileNotFoundError: If kubectl is not on PATH.
    """
    kubectl = shutil.which("kubectl")
    if kubectl is None:
        msg = "kubectl is not on PATH"
        raise FileNotFoundError(msg)
    deployment = f"deployment/srdp-dagster-user-deployments-{location}"
    command = [kubectl, "exec", "--namespace", NAMESPACE, deployment, "--", "python", "-m", module]
    try:
        done = subprocess.run(  # noqa: S603
            command, capture_output=True, text=True, timeout=MODULE_TIMEOUT_SECONDS, check=False
        )
    except subprocess.TimeoutExpired:
        message = f"{module} did not end within {MODULE_TIMEOUT_SECONDS} seconds\n"
        return ModuleResult(TIMEOUT_EXIT_CODE, "", message)
    return ModuleResult(done.returncode, done.stdout, done.stderr)


def main(argv: list[str]) -> None:
    """Run ``setup`` or ``check`` on the cluster in ``KUBECONFIG``."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    dagster = Dagster(run_kubectl)
    match argv:
        case ["setup"]:
            attempts = Waiter(attempts=SETUP_ATTEMPTS, interval_seconds=SETUP_INTERVAL_SECONDS)
            setup(Cluster(run_kubectl), dagster, run_in_pod, (Waiter(), attempts))
        case ["check"]:
            result = check(dagster, run_in_pod, Waiter())
            sys.stdout.write(result.stdout)
            sys.stderr.write(result.stderr)
            raise SystemExit(result.code)
        case _:
            raise SystemExit(USAGE)


if __name__ == "__main__":
    main(sys.argv[1:])
