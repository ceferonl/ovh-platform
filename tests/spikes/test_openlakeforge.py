# SPDX-License-Identifier: MPL-2.0
"""Spike #602: the Compose stack and the recipes of the OpenLakeForge spike."""

import importlib.util
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import duckdb
import pytest
import yaml
from pyiceberg.exceptions import NoSuchTableError
from tests.recipes import JUSTFILE, recipe_body, script_function

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE = REPO_ROOT / "spikes" / "openlakeforge"
COMPOSE = SPIKE / "compose.yml"
PROFILES = SPIKE / "dbt" / "profiles.yml"
SCRIPT = SPIKE / "spike.sh"
KIND_CONFIG = SPIKE / "kind-config.yaml"
PIN = "6f96d68a3e0afe935805f47f24fb13b6bc18748f"
PROJECT = "srdp-openlakeforge-spike"
LIST_NODES = f"docker ps -aq --filter label=io.x-k8s.kind.cluster={PROJECT}"
LIST_IMAGES = "docker images --filter reference=olf.local/project-code --format {{.Repository}}:{{.Tag}}"
# Every tool that could reach a container, a cluster or a volume of the host.
HOST_TOOLS = ("docker", "podman", "kubectl", "helm", "kind", "tofu", "systemctl", "systemd-run")


@dataclass(frozen=True)
class Sandbox:
    """A copy of the Justfile and the spike, with a fake home and stubs for the host tools."""

    root: Path
    home: Path
    log: Path

    @property
    def data(self) -> Path:
        """The work directory of the copy."""
        return self.root / ".data"

    @property
    def config(self) -> Path:
        """The directory for secrets in the fake home."""
        return self.home / ".config" / "platform"

    def stub(self, tool: str, body: str = "exit 0") -> None:
        """Put a stub on PATH that logs its call and then runs `body`."""
        path = self.root / "bin" / tool
        path.parent.mkdir(exist_ok=True)
        path.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{self.log}"\n{body}\n')
        path.chmod(0o755)

    def just(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run a recipe of the copy. A project name of the caller must not leak into the spike."""
        env = os.environ | {
            "HOME": str(self.home),
            "PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "COMPOSE_PROJECT_NAME": "srdp",
        }
        command = ["just", "--justfile", str(self.root / "Justfile"), "--working-directory", str(self.root), *args]
        return subprocess.run(command, env=env, capture_output=True, text=True, check=False)  # noqa: S603

    def calls(self) -> list[str]:
        """Return the logged calls in order."""
        return self.log.read_text().splitlines()


@pytest.fixture
def sandbox(tmp_path: Path) -> Sandbox:
    box = Sandbox(root=tmp_path / "repo", home=tmp_path / "home", log=tmp_path / "calls.log")
    box.home.mkdir(parents=True)
    box.log.touch()
    shutil.copytree(SPIKE, box.root / "spikes" / "openlakeforge")
    # The Justfile reads srdp.toml when just loads it.
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, box.root / name)
    for tool in HOST_TOOLS:
        box.stub(tool)
    return box


def test_source_is_pinned_to_a_commit() -> None:
    assert f'spike_openlakeforge_commit := "{PIN}"' in JUSTFILE.read_text()


def test_compose_project_is_separate() -> None:
    compose = yaml.safe_load(COMPOSE.read_text())
    assert compose["name"] == PROJECT
    assert all("ports" not in service for service in compose["services"].values())


def test_recipes_stay_off_the_demo() -> None:
    for name in ("spike-openlakeforge-run", "spike-openlakeforge-down"):
        body = recipe_body(name)
        assert "deploy/docker" not in body
        assert "prune" not in body
        assert "srdp-iceberg-probe" not in body


def test_down_works_without_a_run() -> None:
    body = recipe_body("spike-openlakeforge-down")
    assert 'if [ -f "$f" ]' in body
    assert "rm -f" in body


def test_down_twice_without_a_run(sandbox: Sandbox) -> None:
    """Both runs exit 0 and address the cluster and the Compose project of the spike only."""
    for _ in range(2):
        result = sandbox.just("spike-openlakeforge-down")
        assert result.returncode == 0, result.stderr

    compose_down = (
        f"docker compose -p {PROJECT} -f spikes/openlakeforge/compose.yml --profile run down -v --remove-orphans"
    )
    assert sandbox.calls() == [LIST_NODES, LIST_IMAGES, compose_down] * 2


def test_down_removes_only_what_the_spike_owns(sandbox: Sandbox) -> None:
    """Secret, kubeconfig, work directory and recorded images go; logs and neighbours stay."""
    owned = [
        sandbox.config / "openlakeforge-spike.secrets",
        sandbox.config / "openlakeforge-spike.kubeconfig",
        sandbox.data / "openlakeforge-spike" / "src" / ".tmp" / "olf-host-images.txt",
    ]
    kept = [
        sandbox.config / "stackable-spike.secrets",
        sandbox.data / "openlakeforge-spike-logs" / "up.log",
        sandbox.data / "cube-spike" / "data",
    ]
    for path in [*owned, *kept]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    owned[2].write_text("local/project-code:abc\nlocal/superset:def\nlocal/project-code:abc\n")

    result = sandbox.just("spike-openlakeforge-down")

    assert result.returncode == 0, result.stderr
    assert [path for path in owned if path.exists()] == []
    assert not (sandbox.data / "openlakeforge-spike").exists()
    assert [path for path in kept if path.exists()] == kept
    assert sandbox.calls()[3:] == ["docker rmi local/project-code:abc", "docker rmi local/superset:def"]


def test_down_keeps_state_when_compose_fails(sandbox: Sandbox) -> None:
    """A failed cleanup is reported, and the record of the images stays for a second try."""
    record = sandbox.data / "openlakeforge-spike" / "olf-host-images.txt"
    record.parent.mkdir(parents=True)
    record.write_text("local/project-code:abc\n")
    sandbox.stub("docker", "exit 1")

    result = sandbox.just("spike-openlakeforge-down")

    assert result.returncode != 0
    assert record.exists()


def test_down_cleans_the_cluster_through_the_script(sandbox: Sandbox) -> None:
    script = sandbox.root / "spikes" / "openlakeforge" / "spike.sh"
    script.write_text(f'echo "spike.sh $*" >> "{sandbox.log}"\n')

    result = sandbox.just("spike-openlakeforge-down")

    assert result.returncode == 0, result.stderr
    assert sandbox.calls()[0] == "spike.sh down"


def prepare_run(sandbox: Sandbox, head: str = PIN) -> None:
    """Stub git with the given HEAD, and record each step that reaches spike.sh."""
    sandbox.stub(
        "git", f'case "$*" in clone*) for last; do :; done; mkdir -p "$last/.git" ;; *rev-parse*) echo {head} ;; esac'
    )
    script = sandbox.root / "spikes" / "openlakeforge" / "spike.sh"
    script.write_text(f'echo "spike.sh $*" >> "{sandbox.log}"\n')


def steps_of(sandbox: Sandbox) -> list[str]:
    return [call.removeprefix("spike.sh ") for call in sandbox.calls() if call.startswith("spike.sh ")]


@pytest.mark.parametrize(
    ("args", "steps"),
    [
        (("up", "abort", "costs"), ["up", "abort", "costs"]),
        (("engine", "duckdb"), ["engine duckdb"]),
        (("run", "duckdb", "1"), ["run duckdb 1"]),
        (("load", "1000000", "engines"), ["load 1000000", "engines"]),
        (("pipeline", "sales_core_pipeline", "costs"), ["pipeline sales_core_pipeline", "costs"]),
    ],
)
def test_run_dispatches_steps(sandbox: Sandbox, args: tuple[str, ...], steps: list[str]) -> None:
    prepare_run(sandbox)

    result = sandbox.just("spike-openlakeforge-run", *args)

    assert result.returncode == 0, result.stderr
    assert steps_of(sandbox) == steps


def test_run_lakekeeper_starts_fresh(sandbox: Sandbox) -> None:
    """The Compose track empties the project, waits for the stack and then starts the runner."""
    prepare_run(sandbox)

    result = sandbox.just("spike-openlakeforge-run", "lakekeeper")

    assert result.returncode == 0, result.stderr
    compose = f"docker compose -p {PROJECT} -f spikes/openlakeforge/compose.yml"
    assert [call for call in sandbox.calls() if call.startswith("docker ")] == [
        f"{compose} --profile run down -v --remove-orphans",
        f"{compose} up -d --wait lakekeeper silo",
        f"{compose} --profile run run --rm -T runner",
    ]
    secrets = sandbox.config / "openlakeforge-spike.secrets"
    assert secrets.stat().st_mode & 0o777 == 0o600


def test_run_stops_when_source_is_not_the_pin(sandbox: Sandbox) -> None:
    prepare_run(sandbox, head="0" * 40)

    result = sandbox.just("spike-openlakeforge-run", "up")

    assert result.returncode != 0
    assert PIN in result.stderr
    assert steps_of(sandbox) == []


def load_module(name: str) -> ModuleType:
    """Load a Python file of the spike, which is no package."""
    spec = importlib.util.spec_from_file_location(name, SPIKE / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # A dataclass looks its module up by name.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lakekeeper_spike = load_module("lakekeeper_spike")


class FakeUpstreamPlugin:
    """The part of the OpenLakeForge plugin that the killing plugin extends."""

    def initialize(self, plugin_config: dict[str, object]) -> None:
        """Keep what upstream would hand to PyIceberg."""
        self.catalog_config = plugin_config

    def _chunks(self, reader: Iterator[int]) -> Iterator[int]:
        yield from reader


@pytest.fixture
def killing_plugin(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The killing plugin on top of a fake OpenLakeForge."""
    upstream = ModuleType("openlakeforge_runtime.dbt.duckdb_iceberg")
    vars(upstream)["Plugin"] = FakeUpstreamPlugin
    package = ModuleType("openlakeforge_runtime.dbt")
    vars(package)["duckdb_iceberg"] = upstream
    monkeypatch.setitem(sys.modules, "openlakeforge_runtime", ModuleType("openlakeforge_runtime"))
    monkeypatch.setitem(sys.modules, "openlakeforge_runtime.dbt", package)
    monkeypatch.setitem(sys.modules, "openlakeforge_runtime.dbt.duckdb_iceberg", upstream)
    return load_module("killing_plugin")


def next_chunks_until_kill(module: ModuleType, chunks: int, kill_after: int) -> int:
    """Return how many chunks the plugin hands out."""
    plugin = module.Plugin()
    plugin.initialize({"uri": "http://catalog", "kill_after_chunks": kill_after})
    return len(list(plugin._chunks(iter(range(chunks)))))


def test_plugin_kills_after_the_chunk(killing_plugin: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    """The third chunk is never handed out when kill_after_chunks is 2."""
    killed: list[int] = []
    monkeypatch.setattr(killing_plugin.os, "kill", lambda _pid, sig: killed.append(sig))

    assert next_chunks_until_kill(killing_plugin, chunks=5, kill_after=2) == 2
    assert killed == [signal.SIGKILL]


def test_plugin_hides_its_key_from_pyiceberg(killing_plugin: ModuleType) -> None:
    plugin = killing_plugin.Plugin()

    plugin.initialize({"uri": "http://catalog", "kill_after_chunks": 2})

    assert plugin.catalog_config == {"uri": "http://catalog"}


def plugins(profiles: Path) -> list[dict[str, str]]:
    """Return the plugins of every output in the profiles file."""
    outputs = yaml.safe_load(profiles.read_text())["gold"]["outputs"].values()
    return [plugin for output in outputs for plugin in output["plugins"]]


def test_killing_plugin_keeps_the_upstream_name() -> None:
    """The materialization always asks for `duckdb_iceberg`, and dbt-duckdb names a plugin after its module."""
    assert [p["alias"] for p in plugins(PROFILES) if p["module"] == "killing_plugin"] == ["duckdb_iceberg"]


@pytest.mark.parametrize(
    ("returncode", "new_files", "valid"), [(-9, 1, True), (1, 3, False), (0, 3, False), (-9, 0, False)]
)
def test_kill_counts_only_after_a_write(returncode: int, new_files: int, *, valid: bool) -> None:
    """A kill proves something only with exit -9 and a new data file."""
    assert lakekeeper_spike.kill_is_valid(returncode, new_files) is valid


def test_every_scenario_is_listed() -> None:
    assert tuple(lakekeeper_spike.SCENARIOS) == (
        "first-build",
        "rebuild",
        "sql-error",
        "error-while-writing",
        "killed-while-writing",
        "killed-first-build",
        "rebuild-after-kill",
        "schema-change",
        "conflicting-commit",
        "killed-delete-insert",
        "vended",
        "keyed",
        "maintenance",
    )


def test_polder_runs_the_five_shared_scenarios() -> None:
    assert lakekeeper_spike.POLDER_SCENARIOS == (
        "first-build",
        "rebuild",
        "killed-while-writing",
        "rebuild-after-kill",
        "killed-delete-insert",
    )


def raising(error: Exception) -> Callable[[object], dict[str, object]]:
    """Return a scenario that raises the error."""

    def scenario(_run: object) -> dict[str, object]:
        raise error

    return scenario


REFUSED = lakekeeper_spike.SetupError("warehouse refused")
NO_TABLE = NoSuchTableError("no table")


@pytest.mark.parametrize(
    ("name", "scenario", "proves", "line"),
    [
        ("rebuild", lambda _run: {"rows": 5, "error": "two words"}, True, 'rows=5 error="two words"'),
        ("rebuild", raising(NO_TABLE), True, 'error="NoSuchTableError: no table"'),
        ("rebuild", raising(duckdb.IOException("no store")), True, 'error="IOException: no store"'),
        ("rebuild", raising(AttributeError("bug in the spike")), False, 'broken="AttributeError: bug in the spike"'),
        ("vended", raising(REFUSED), False, 'broken="SetupError: warehouse refused"'),
        ("killed-while-writing", raising(NO_TABLE), False, 'invalid="NoSuchTableError: no table"'),
        ("killed-first-build", raising(REFUSED), False, 'invalid="SetupError: warehouse refused"'),
        ("killed-delete-insert", raising(duckdb.IOException("no")), False, 'invalid="IOException: no"'),
        (
            "killed-while-writing",
            raising(lakekeeper_spike.InvalidKillError(returncode=1, new_data_files=3)),
            False,
            'invalid="InvalidKillError: returncode 1, new data files 3"',
        ),
    ],
)
def test_only_expected_errors_are_an_outcome(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    name: str,
    scenario: object,
    line: str,
    *,
    proves: bool,
) -> None:
    """A bug, a broken setup and every error of a kill scenario make the run fail."""
    caplog.set_level("INFO")
    monkeypatch.setitem(lakekeeper_spike.SCENARIOS, name, scenario)
    run = lakekeeper_spike.Run(versions="olf", lake=None, project=Path("unused"))

    assert lakekeeper_spike.report(run, name) is proves
    assert caplog.messages[-1] == f"RESULT {name} versions=olf {line}"


def test_attempt_lets_a_bug_through() -> None:
    """A step inside a scenario reports the same errors as the scenario itself."""

    def fail(error: Exception) -> None:
        raise error

    assert lakekeeper_spike.attempt(lambda: None) == "ok"
    assert lakekeeper_spike.attempt(lambda: fail(NO_TABLE)) == "NoSuchTableError: no table"
    with pytest.raises(AttributeError):
        lakekeeper_spike.attempt(lambda: fail(AttributeError("bug")))


@pytest.mark.parametrize(
    ("returncode", "error", "outcome"), [(0, "", "ok"), (1, "Binder Error", "Binder Error"), (2, "", "exit 2")]
)
def test_failed_build_is_never_ok(returncode: int, error: str, outcome: str) -> None:
    assert lakekeeper_spike.Build(returncode, error).outcome() == outcome


def test_kind_uses_free_loopback_ports() -> None:
    config = yaml.safe_load(KIND_CONFIG.read_text())
    mappings = [m for node in config["nodes"] for m in node.get("extraPortMappings", [])]
    assert {(m["containerPort"], m["hostPort"]) for m in mappings} == {(80, 18480), (443, 18481)}
    assert all(m["listenAddress"] == "127.0.0.1" for m in mappings)


def run_shim(tmp_path: Path, command: str, output: str, returncode: int = 0) -> subprocess.CompletedProcess[str]:
    """Run the shim before a fake docker that prints the output and its arguments on stderr."""
    fake = tmp_path / "real" / "docker"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text(
        f"#!/bin/sh\necho \"$* buildkit=$DOCKER_BUILDKIT\" >&2\nprintf '%s' '{output}'\nexit {returncode}\n"
    )
    fake.chmod(0o755)
    env = os.environ | {"PATH": f"{SPIKE / 'bin'}:{fake.parent}:{os.environ['PATH']}", "DOCKER_BUILDKIT": "1"}
    return subprocess.run(["docker", command, "--format", "{{json .}}"], env=env, capture_output=True, text=True)  # noqa: PLW1510, S603, S607


def test_shim_changes_only_docker_info(tmp_path: Path) -> None:
    """A fake docker on PATH: info gets CPUShares true, every other command passes unchanged."""
    assert (
        run_shim(tmp_path, "info", '{"CPUShares":false,"CPUSet":false}').stdout == '{"CPUShares":true,"CPUSet":false}'
    )
    assert run_shim(tmp_path, "ps", '{"CPUShares":false}').stdout == '{"CPUShares":false}'


@pytest.mark.parametrize("command", ["info", "ps"])
def test_shim_keeps_arguments_and_exit_code(tmp_path: Path, command: str) -> None:
    result = run_shim(tmp_path, command, "{}", returncode=3)
    assert result.returncode == 3
    assert result.stderr == f"{command} --format {{{{json .}}}} buildkit=0\n"


def test_shim_builds_without_buildkit(tmp_path: Path) -> None:
    """The olf command asks for BuildKit, which leaves the image in the builder container of another session."""
    assert run_shim(tmp_path, "build", "").stderr.endswith("buildkit=0\n")


def test_cluster_exists_before_olf_deploys() -> None:
    chain = script_function(SCRIPT, "cmd_up")
    assert chain.index("up-cluster") < chain.index("up-foundation")


def test_olf_gets_the_spike_cluster() -> None:
    assert "CLUSTER_NAME" in script_function(SCRIPT, "olf_run")
    assert "KUBE_CONTEXT" in script_function(SCRIPT, "olf_run")
    assert "--cluster-name" in script_function(SCRIPT, "olf_deploy")


def test_down_names_only_its_own_cluster() -> None:
    assert "CLUSTER=srdp-openlakeforge-spike" in SCRIPT.read_text()
    assert script_function(SCRIPT, "cmd_down").count("|| true") >= 1


def run_script(sandbox: Sandbox, *args: str) -> subprocess.CompletedProcess[str]:
    """Run spike.sh of the copy with the stubs on PATH."""
    env = os.environ | {
        "HOME": str(sandbox.home),
        "PATH": f"{sandbox.root / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "OPENLAKEFORGE_SPIKE_KUBECONFIG": str(sandbox.config / "openlakeforge-spike.kubeconfig"),
    }
    script = sandbox.root / "spikes" / "openlakeforge" / "spike.sh"
    return subprocess.run(["bash", str(script), *args], env=env, capture_output=True, text=True, check=False)  # noqa: S603, S607


def managed_stub(sandbox: Sandbox, tool: str, body: str) -> None:
    """Put a stub where olf installs its own tools."""
    path = sandbox.data / "openlakeforge-spike" / "olf-home" / "toolchains" / "0.8.0" / "linux-amd64" / "bin"
    path.mkdir(parents=True, exist_ok=True)
    stub = path / f"{tool}-abc"
    stub.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{sandbox.log}"\n{body}\n')
    stub.chmod(0o755)


def test_down_removes_nodes_that_kind_left(sandbox: Sandbox) -> None:
    """The toolchain is gone, but the node containers still go."""
    sandbox.stub("docker", 'case "$1" in ps) echo node1; echo node2 ;; esac')

    result = run_script(sandbox, "down")

    assert result.returncode == 0, result.stderr
    assert sandbox.calls() == [LIST_NODES, "docker rm -f -v node1 node2", LIST_IMAGES]


def test_down_removes_images_that_olf_does_not_record(sandbox: Sandbox) -> None:
    """Podman lists every name of a matching image. The recipe removes the recorded names."""
    names = "olf.local/project-code:sha256-abc ghcr.io/openlakeforge/project-code:local"
    sandbox.stub("docker", f'case "$1" in images) printf "%s\\n" {names} ;; esac')

    result = run_script(sandbox, "down")

    assert result.returncode == 0, result.stderr
    assert sandbox.calls() == [LIST_NODES, LIST_IMAGES, "docker rmi olf.local/project-code:sha256-abc"]


@pytest.mark.parametrize("failing", ["ps", "rm"])
def test_down_reports_a_failed_cleanup(sandbox: Sandbox, failing: str) -> None:
    sandbox.stub("docker", f'case "$1" in {failing}) exit 1 ;; ps) echo node1 ;; esac')

    assert run_script(sandbox, "down").returncode != 0


@pytest.mark.parametrize("args", [("maintain",), ()])
def test_unknown_step_is_an_error(sandbox: Sandbox, args: tuple[str, ...]) -> None:
    result = run_script(sandbox, *args)

    assert result.returncode == 2
    assert f"unknown step '{' '.join(args)}'" in result.stderr


def test_failed_step_fails_and_is_timed(sandbox: Sandbox) -> None:
    """The output goes to the log, the exit code to the caller and to the table of timings."""
    managed_stub(sandbox, "kind", 'case "$1" in create) echo "no cluster today"; exit 7 ;; esac')

    result = run_script(sandbox, "up-cluster")

    logs = sandbox.data / "openlakeforge-spike-logs"
    assert result.returncode == 7
    assert "no cluster today" in (logs / "up-cluster.log").read_text()
    name, _start, _end, _seconds, code = (logs / "timings.tsv").read_text().split()
    assert (name, code) == ("up-cluster", "7")


def existing_cluster(sandbox: Sandbox, nodes: int, wait_code: int = 0) -> None:
    """A cluster with this number of nodes, in which the wait for Ready ends with the given exit code."""
    managed_stub(sandbox, "kind", f'case "$*" in "get clusters") echo {PROJECT} ;; esac')
    names = " ".join(f"node/n{number}" for number in range(nodes))
    managed_stub(
        sandbox,
        "kubectl",
        f'case "$*" in *"get nodes"*) printf "%s\\n" {names} ;; *" wait "*) exit {wait_code} ;; esac',
    )
    kubeconfig = sandbox.config / "openlakeforge-spike.kubeconfig"
    kubeconfig.parent.mkdir(parents=True)
    kubeconfig.touch()


def test_existing_cluster_is_kept(sandbox: Sandbox) -> None:
    existing_cluster(sandbox, nodes=3)

    result = run_script(sandbox, "up-cluster")

    assert result.returncode == 0, result.stderr
    assert not [call for call in sandbox.calls() if call.startswith("kind create")]


@pytest.mark.parametrize(("nodes", "wait_code"), [(1, 0), (3, 1)])
def test_half_built_cluster_is_an_error(sandbox: Sandbox, nodes: int, wait_code: int) -> None:
    """An interrupted create leaves too few nodes, or nodes that never become Ready."""
    existing_cluster(sandbox, nodes, wait_code)

    result = run_script(sandbox, "up-cluster")

    assert result.returncode != 0
    assert "not complete" in result.stdout


def test_cluster_create_has_a_limit(sandbox: Sandbox) -> None:
    """A create that hangs is interrupted and gives exit 75."""
    script = sandbox.root / "spikes" / "openlakeforge" / "spike.sh"
    script.write_text(script.read_text().replace("LIMIT_SECONDS=540", "LIMIT_SECONDS=1"))
    managed_stub(sandbox, "kind", 'case "$1" in create) exec sleep 20 ;; esac')

    assert run_script(sandbox, "up-cluster").returncode == 75


def with_limit(seconds: int, command: str, grace: int = 20) -> int:
    script = f'{script_function(SCRIPT, "with_limit")}\nwith_limit {seconds} {grace} sh -c "$1"'
    return subprocess.run(["bash", "-c", script, "bash", command], check=False).returncode  # noqa: S603, S607


def test_limit_interrupts_a_late_command(tmp_path: Path) -> None:
    """A late command gets SIGINT, may finish its cleanup, and gives exit 75."""
    done = tmp_path / "cleaned-up"

    assert with_limit(1, f"trap 'touch {done}; exit 130' INT; sleep 20 & wait") == 75
    assert done.exists()


def test_limit_kills_a_command_that_ignores_it(tmp_path: Path) -> None:
    """A second SIGINT follows after the grace period, and then SIGKILL."""
    count = tmp_path / "interrupts"
    start = time.monotonic()

    assert with_limit(1, f"trap 'echo x >> {count}' INT; while :; do sleep 0.1; done", grace=1) == 75
    assert count.read_text() == "x\nx\n"
    assert time.monotonic() - start < 15


def test_limit_ends_within_ten_minutes() -> None:
    values = dict(re.findall(r"^([A-Z_]+)=(\d+)$", SCRIPT.read_text(), re.MULTILINE))
    kill_delay = re.search(r"my \$kill_delay = (\d+);", SCRIPT.read_text())
    assert kill_delay is not None
    assert int(values["LIMIT_SECONDS"]) + int(values["GRACE_SECONDS"]) + int(kill_delay[1]) < 600


@pytest.mark.parametrize("code", [0, 3])
def test_limit_keeps_the_exit_code(code: int) -> None:
    assert with_limit(20, f"exit {code}") == code


def dagster_stub(sandbox: Sandbox, status: str, kind: str = "Run") -> None:
    """A kubectl that answers as Dagster: a launch gives run `new`, and every run has the given status."""
    fields = f'"status":"{status}","startTime":10,"endTime":52,' if kind == "Run" else ""
    managed_stub(
        sandbox,
        "kubectl",
        f"""body=$(cat)
echo "$body" >> "{sandbox.log}"
case "$body" in
*launchRun*) echo '{{"data":{{"launchRun":{{"__typename":"LaunchRunSuccess","run":{{"runId":"new"}}}}}}}}' ;;
*runOrError*) echo '{{"data":{{"runOrError":{{{fields}"__typename":"{kind}"}}}}}}' ;;
*) echo '{{"data":{{"repositoriesOrError":{{"nodes":[{{"name":"repo","location":{{"name":"loc"}},"pipelines":[{{"name":"a_pipeline"}}]}}]}}}}}}' ;;
esac""",
    )


@pytest.mark.parametrize(("status", "code"), [("SUCCESS", 0), ("FAILURE", 1)])
def test_pipeline_reports_its_run(sandbox: Sandbox, status: str, code: int) -> None:
    dagster_stub(sandbox, status)

    result = run_script(sandbox, "pipeline", "a_pipeline")

    assert result.returncode == code, result.stderr
    assert f"RESULT pipeline a_pipeline run=new status={status} seconds=42" in result.stdout


def test_pipeline_waits_on_the_stored_run(sandbox: Sandbox) -> None:
    """A run of an earlier call is not launched again, and the call after it starts a new run."""
    stored = sandbox.data / "openlakeforge-spike-logs" / "a_pipeline.run"
    stored.parent.mkdir(parents=True)
    stored.write_text("old\n")
    dagster_stub(sandbox, "SUCCESS")

    result = run_script(sandbox, "pipeline", "a_pipeline")

    assert "run=old status=SUCCESS" in result.stdout, result.stderr
    assert "launchRun" not in sandbox.log.read_text()
    assert not stored.exists()


def test_run_of_an_older_cluster_is_reported(sandbox: Sandbox) -> None:
    """The message names the run and the file, and the next call starts a new run."""
    stored = sandbox.data / "openlakeforge-spike-logs" / "a_pipeline.run"
    stored.parent.mkdir(parents=True)
    stored.write_text("old\n")
    dagster_stub(sandbox, "", kind="RunNotFoundError")

    result = run_script(sandbox, "pipeline", "a_pipeline")

    assert result.returncode != 0
    assert "run old" in result.stdout
    assert str(stored) in result.stdout
    assert not stored.exists()


def test_run_file_stays_when_dagster_fails(sandbox: Sandbox) -> None:
    """An error of Dagster itself says nothing about the run."""
    stored = sandbox.data / "openlakeforge-spike-logs" / "a_pipeline.run"
    stored.parent.mkdir(parents=True)
    stored.write_text("old\n")
    dagster_stub(sandbox, "", kind="PythonError")

    result = run_script(sandbox, "pipeline", "a_pipeline")

    assert result.returncode != 0
    assert "PythonError" in result.stdout
    assert stored.exists()


def test_down_forgets_the_runs_of_the_cluster(sandbox: Sandbox) -> None:
    logs = sandbox.data / "openlakeforge-spike-logs"
    logs.mkdir(parents=True)
    for name in ("a_pipeline.run", "timings.tsv"):
        (logs / name).write_text("x\n")

    result = run_script(sandbox, "down")

    assert result.returncode == 0, result.stderr
    assert [path.name for path in logs.iterdir()] == ["timings.tsv"]


def test_unknown_pipeline_is_not_launched(sandbox: Sandbox) -> None:
    dagster_stub(sandbox, "SUCCESS")

    result = run_script(sandbox, "pipeline", "b_pipeline")

    assert result.returncode != 0
    assert "b_pipeline" in result.stdout + result.stderr
    assert "launchRun" not in sandbox.log.read_text()
