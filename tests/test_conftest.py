"""Tests of the shared fixtures in tests/conftest.py."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.conftest import Postgres

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"


def test_cluster_has_its_own_container(postgres: "Postgres", postgres_cluster: "Postgres") -> None:
    """postgres_cluster starts a container apart from the shared session one."""
    assert postgres_cluster.name != postgres.name
    assert postgres_cluster.port != postgres.port


@pytest.fixture
def auto_workers(monkeypatch: pytest.MonkeyPatch, pytestconfig: pytest.Config) -> "Callable[[int], int]":
    """Resolve the worker count of ``-n auto`` on a machine with the given number of cores."""
    monkeypatch.delenv("PYTEST_XDIST_AUTO_NUM_WORKERS", raising=False)

    def resolve(cores: int) -> int:
        monkeypatch.setattr(os, "sched_getaffinity", lambda _pid: set(range(cores)), raising=False)
        if importlib.util.find_spec("psutil"):
            monkeypatch.setattr("psutil.cpu_count", lambda **_kwargs: cores)
        return pytestconfig.hook.pytest_xdist_auto_num_workers(config=pytestconfig)

    return resolve


@pytest.mark.parametrize(("cores", "workers"), [(32, 8), (9, 8), (8, 8), (4, 4), (1, 1)])
def test_auto_workers_capped_at_eight(auto_workers: "Callable[[int], int]", cores: int, workers: int) -> None:
    """More than 8 cores give 8 workers, and fewer cores give one worker per core."""
    assert auto_workers(cores) == workers


def test_auto_workers_env_beats_the_cap(auto_workers: "Callable[[int], int]", monkeypatch: pytest.MonkeyPatch) -> None:
    """PYTEST_XDIST_AUTO_NUM_WORKERS sets a count above the cap."""
    monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "12")
    assert auto_workers(32) == 12


@pytest.mark.filterwarnings("ignore:PYTEST_XDIST_AUTO_NUM_WORKERS is not a number")
def test_invalid_env_keeps_the_cap(auto_workers: "Callable[[int], int]", monkeypatch: pytest.MonkeyPatch) -> None:
    """pytest-xdist ignores a value that is not a number, so the cap still applies."""
    monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "many")
    assert auto_workers(32) == 8


def _kept_files(tmp_path: Path, body: str, returncode: int) -> list[str]:
    """Run one test that writes ``data.txt`` under two workers, and list the test files that stay behind."""
    test_file = tmp_path / "test_sample.py"
    test_file.write_text(f"def test_sample(tmp_path):\n    (tmp_path / 'data.txt').touch()\n    {body}\n")
    temproot = tmp_path / "temproot"
    temproot.mkdir()
    env = {name: value for name, value in os.environ.items() if not name.startswith("PYTEST_")}
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", "-c", PYPROJECT, "-p", "no:cacheprovider", "-n", "2", test_file],
        env=env | {"PYTEST_DEBUG_TEMPROOT": str(temproot)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == returncode, result.stdout + result.stderr
    return [path.name for path in temproot.rglob("*") if path.is_file() and path.name != ".lock"]


def test_green_run_leaves_no_files(tmp_path: Path) -> None:
    """A run without failures removes its temporary directories."""
    assert _kept_files(tmp_path, "assert True", 0) == []


def test_failed_run_keeps_its_files(tmp_path: Path) -> None:
    """The directory of a failed test stays for debugging."""
    assert _kept_files(tmp_path, "assert False", 1) == ["data.txt"]
