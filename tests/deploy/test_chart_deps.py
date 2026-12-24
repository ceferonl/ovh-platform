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


def run_chart_deps(stub_dir: Path) -> subprocess.CompletedProcess[str]:
    """Run the chart-deps recipe without a retry delay, with the stubs first on PATH."""
    assert JUST is not None
    env = {**os.environ, "PATH": f"{stub_dir}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), "chart_deps_retry_delay=0", "chart-deps"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


@requires_just
def test_chart_deps_retries_failed_build(tmp_path: Path) -> None:
    """A dependency build that fails twice succeeds on the third attempt."""
    calls = write_helm_stub(tmp_path, failures=ATTEMPTS - 1)
    result = run_chart_deps(tmp_path)
    assert result.returncode == 0, result.stderr
    assert len(calls.read_text().splitlines()) == ATTEMPTS


@requires_just
def test_chart_deps_fails_after_last_attempt(tmp_path: Path) -> None:
    """A dependency build that keeps failing stops after the last attempt, with a non-zero exit."""
    calls = write_helm_stub(tmp_path, failures=ATTEMPTS)
    result = run_chart_deps(tmp_path)
    assert result.returncode != 0
    assert len(calls.read_text().splitlines()) == ATTEMPTS


def _pytest_steps() -> list[dict]:
    return yaml.safe_load(CI_WORKFLOW.read_text())["jobs"]["pytest"]["steps"]


def test_ci_caches_subcharts_on_chart_lock() -> None:
    """The test job restores charts/ from a cache with a key on the hash of Chart.lock."""
    cache_steps = [step for step in _pytest_steps() if step.get("uses", "").startswith("actions/cache@")]
    assert len(cache_steps) == 1
    cache = cache_steps[0]["with"]
    assert cache["path"] == CHARTS_PATH
    assert f"hashFiles('{CHART_LOCK}')" in cache["key"]


def test_ci_fetches_subcharts_on_cache_miss() -> None:
    """The test job runs just chart-deps after the cache step, only when the cache missed."""
    steps = _pytest_steps()
    cache_index = next(i for i, step in enumerate(steps) if step.get("uses", "").startswith("actions/cache@"))
    deps_index = next(i for i, step in enumerate(steps) if step.get("run") == "just chart-deps")
    cache_id = steps[cache_index]["id"]
    assert cache_index < deps_index
    assert steps[deps_index]["if"] == f"steps.{cache_id}.outputs.cache-hit != 'true'"
