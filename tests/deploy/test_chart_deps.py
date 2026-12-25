"""Check that a failed subchart fetch gets retried and that CI caches the subcharts, offline."""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
JUSTFILE = REPO_ROOT / "Justfile"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
CHARTS_PATH = "deploy/kubernetes/srdp-chart/charts"
CHART_LOCK = "deploy/kubernetes/srdp-chart/Chart.lock"
JUST = shutil.which("just")
ATTEMPTS = 3

requires_just = pytest.mark.skipif(JUST is None, reason="just is not installed")


def write_helm_stub(stub_dir: Path, failures: int) -> Path:
    """Write a helm stub whose `dependency build` fails the first `failures` times.

    Returns:
        The file that gets one line per `dependency build` call.
    """
    calls = stub_dir / "calls.txt"
    helm = stub_dir / "helm"
    helm.write_text(
        "#!/bin/sh\n"
        '[ "$1" = dependency ] || exit 0\n'
        f'echo build >> "{calls}"\n'
        f'[ "$(wc -l < "{calls}")" -gt {failures} ]\n'
    )
    helm.chmod(helm.stat().st_mode | stat.S_IXUSR)
    return calls


def run_recipe(recipe: str, stub_dir: Path) -> subprocess.CompletedProcess[str]:
    """Run a fetch recipe without a retry delay, with the stubs first on PATH."""
    assert JUST is not None
    env = {**os.environ, "PATH": f"{stub_dir}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), "chart_deps_retry_delay=0", recipe],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


@requires_just
def test_chart_deps_retries_failed_build(tmp_path: Path) -> None:
    """A dependency build that fails twice succeeds on the third attempt."""
    calls = write_helm_stub(tmp_path, failures=ATTEMPTS - 1)
    result = run_recipe("chart-deps", tmp_path)
    assert result.returncode == 0, result.stderr
    assert len(calls.read_text().splitlines()) == ATTEMPTS


@requires_just
def test_chart_deps_fails_after_last_attempt(tmp_path: Path) -> None:
    """A dependency build that keeps failing stops after the last attempt, with a non-zero exit."""
    calls = write_helm_stub(tmp_path, failures=ATTEMPTS)
    result = run_recipe("chart-deps", tmp_path)
    assert result.returncode != 0
    assert len(calls.read_text().splitlines()) == ATTEMPTS


@requires_just
def test_openmetadata_charts_retries_failed_pull(tmp_path: Path) -> None:
    """A chart pull that fails twice succeeds on the third attempt, and the second chart is pulled too."""
    calls = tmp_path / "calls.txt"
    helm = tmp_path / "helm"
    helm.write_text(f'#!/bin/sh\necho "$2" >> "{calls}"\n[ "$(wc -l < "{calls}")" -gt {ATTEMPTS - 1} ]\n')
    helm.chmod(helm.stat().st_mode | stat.S_IXUSR)
    result = run_recipe("openmetadata-charts", tmp_path)
    assert result.returncode == 0, result.stderr
    assert calls.read_text().splitlines() == ["openmetadata", "openmetadata", "openmetadata", "opensearch"]


@requires_just
def test_openmetadata_charts_stops_after_last_attempt(tmp_path: Path) -> None:
    """A pull that keeps failing stops after the last attempt, with a non-zero exit."""
    calls = tmp_path / "calls.txt"
    helm = tmp_path / "helm"
    helm.write_text(f'#!/bin/sh\necho "$2" >> "{calls}"\nexit 1\n')
    helm.chmod(helm.stat().st_mode | stat.S_IXUSR)
    result = run_recipe("openmetadata-charts", tmp_path)
    assert result.returncode != 0
    assert calls.read_text().splitlines() == ["openmetadata"] * ATTEMPTS


def _pytest_steps() -> list[dict]:
    return yaml.safe_load(CI_WORKFLOW.read_text())["jobs"]["pytest"]["steps"]


@pytest.mark.parametrize(
    ("path", "hashed", "recipe"),
    [
        (CHARTS_PATH, CHART_LOCK, "just chart-deps"),
        (
            "deploy/gitops/openmetadata/charts",
            "deploy/gitops/openmetadata/base/helmrelease*.yaml",
            "just openmetadata-charts",
        ),
    ],
)
def test_ci_fetches_charts_on_cache_miss(path: str, hashed: str, recipe: str) -> None:
    """The test job restores the charts from a cache on the hash of their pins, and fetches them only on a miss."""
    steps = _pytest_steps()
    [cache_index] = [i for i, step in enumerate(steps) if step.get("with", {}).get("path") == path]
    cache = steps[cache_index]
    assert cache["uses"].startswith("actions/cache@")
    assert f"hashFiles('{hashed}')" in cache["with"]["key"]
    [fetch_index] = [i for i, step in enumerate(steps) if step.get("run") == recipe]
    assert cache_index < fetch_index
    assert steps[fetch_index]["if"] == f"steps.{cache['id']}.outputs.cache-hit != 'true'"
