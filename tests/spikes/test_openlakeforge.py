# SPDX-License-Identifier: MPL-2.0
"""Spike #602: the Compose stack and the recipes of the OpenLakeForge spike."""

import importlib.util
import os
import shutil
import signal
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import duckdb
import pytest
import yaml
from pyiceberg.exceptions import NoSuchTableError
from tests.recipes import JUSTFILE, recipe_body

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE = REPO_ROOT / "spikes" / "openlakeforge"
COMPOSE = SPIKE / "compose.yml"
PROFILES = SPIKE / "dbt" / "profiles.yml"
PIN = "6f96d68a3e0afe935805f47f24fb13b6bc18748f"
PROJECT = "srdp-openlakeforge-spike"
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
    """Both runs exit 0 and address the Compose project of the spike only."""
    for _ in range(2):
        result = sandbox.just("spike-openlakeforge-down")
        assert result.returncode == 0, result.stderr

    compose_down = (
        f"docker compose -p {PROJECT} -f spikes/openlakeforge/compose.yml --profile run down -v --remove-orphans"
    )
    assert sandbox.calls() == [compose_down, compose_down]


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
    assert sandbox.calls()[1:] == ["docker rmi local/project-code:abc", "docker rmi local/superset:def"]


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
