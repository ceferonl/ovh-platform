"""Tests of the shared fixtures in tests/conftest.py."""

import importlib.util
import os
import select
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.containers import DOCKER, OWNER_LABEL, docker, remove_orphans

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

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


def _pytest_env(temproot: Path) -> dict[str, str]:
    """The environment for a pytest run of its own, with its temporary directories under ``temproot``."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("PYTEST_")}
    return env | {"PYTEST_DEBUG_TEMPROOT": str(temproot)}


def _kept_files(tmp_path: Path, body: str, returncode: int) -> list[str]:
    """Run one test that writes ``data.txt`` under two workers, and list the test files that stay behind."""
    test_file = tmp_path / "test_sample.py"
    test_file.write_text(f"def test_sample(tmp_path):\n    (tmp_path / 'data.txt').touch()\n    {body}\n")
    temproot = tmp_path / "temproot"
    temproot.mkdir()
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", "-c", PYPROJECT, "-p", "no:cacheprovider", "-n", "2", test_file],
        env=_pytest_env(temproot),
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


WAIT_LINE = b"Another pytest run with workers is active in this worktree. Waiting for it to finish.\n"
HOLD_TEST = """
import time
from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_hold():
    (ROOT / "started").touch()
    while not (ROOT / "release").exists():
        time.sleep(0.05)
"""


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    """A worktree with the real pytest configuration, a test that holds its run, and a quick test."""
    root = tmp_path / "worktree"
    (root / "tests").mkdir(parents=True)
    shutil.copy(PYPROJECT, root)
    for name in ("conftest.py", "containers.py", "host_tools.py"):
        shutil.copy(Path(__file__).with_name(name), root / "tests")
    (root / "tests/test_hold.py").write_text(HOLD_TEST)
    (root / "tests/test_quick.py").write_text("def test_quick():\n    pass\n")
    return root


@pytest.fixture
def start_run(worktree: Path, tmp_path: Path) -> "Iterator[Callable[..., subprocess.Popen[bytes]]]":
    """Start pytest runs in the worktree, and stop the ones that are left."""
    env = _pytest_env(tmp_path)
    runs: list[subprocess.Popen[bytes]] = []

    def start(*args: str, unbuffered: bool = True) -> subprocess.Popen[bytes]:
        command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args]
        run = subprocess.Popen(  # noqa: S603
            command,
            cwd=worktree,
            env=env | {"PYTHONUNBUFFERED": "1" if unbuffered else ""},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
        )
        runs.append(run)
        return run

    yield start
    (worktree / "release").touch()  # also ends a worker that outlives a killed run
    for run in runs:
        run.kill()
        run.communicate()


@pytest.fixture
def active_run(worktree: Path, start_run: "Callable[..., subprocess.Popen[bytes]]") -> "subprocess.Popen[bytes]":
    """A run with one worker that stays busy until the file ``release`` exists."""
    run = start_run("-n", "1", "tests/test_hold.py")
    deadline = time.monotonic() + 60
    while not (worktree / "started").exists():
        assert run.poll() is None, run.communicate(timeout=5)[0]
        assert time.monotonic() < deadline
        time.sleep(0.05)
    return run


def _read_line(run: "subprocess.Popen[bytes]") -> bytes:
    """Read the next output line of a run, and fail when no output comes within 60 seconds."""
    assert run.stdout is not None
    assert select.select([run.stdout], [], [], 60)[0], "no output within 60 s"
    return run.stdout.readline()


def test_second_worker_run_waits(
    active_run: "subprocess.Popen[bytes]",
    start_run: "Callable[..., subprocess.Popen[bytes]]",
    worktree: Path,
) -> None:
    """A second run with workers reports that it waits, and starts after the first run."""
    second = start_run("-n", "1", "tests/test_quick.py")
    assert _read_line(second) == WAIT_LINE
    assert second.stdout is not None
    assert select.select([second.stdout], [], [], 1)[0] == []
    (worktree / "release").touch()
    assert active_run.wait(timeout=60) == 0
    output, _ = second.communicate(timeout=60)
    assert second.returncode == 0, output


@pytest.mark.usefixtures("active_run")
def test_waiting_run_stops_on_interrupt(start_run: "Callable[..., subprocess.Popen[bytes]]") -> None:
    """Ctrl-C ends a second run that waits, and its wait line reaches a pipe at once."""
    second = start_run("-n", "1", "tests/test_quick.py", unbuffered=False)
    assert _read_line(second) == WAIT_LINE
    second.send_signal(signal.SIGINT)
    output, _ = second.communicate(timeout=30)
    assert second.returncode == pytest.ExitCode.INTERRUPTED, output


def test_run_without_workers_does_not_wait(
    active_run: "subprocess.Popen[bytes]", start_run: "Callable[..., subprocess.Popen[bytes]]"
) -> None:
    """A serial run finishes while a run with workers is active."""
    serial = start_run("tests/test_quick.py")
    output, _ = serial.communicate(timeout=60)
    assert serial.returncode == 0, output
    assert WAIT_LINE not in output


def test_killed_run_leaves_no_lock(
    active_run: "subprocess.Popen[bytes]", start_run: "Callable[..., subprocess.Popen[bytes]]"
) -> None:
    """A run after a killed one starts at once."""
    active_run.kill()
    active_run.wait()
    following = start_run("-n", "1", "tests/test_quick.py")
    output, _ = following.communicate(timeout=60)
    assert following.returncode == 0, output
    assert WAIT_LINE not in output


IMAGE = "postgres:18-alpine"
HOLD_CONTAINERS_TEST = """
import time
from pathlib import Path

from tests.containers import docker

ROOT = Path(__file__).parents[1]


def test_hold(postgres):
    created = docker("create", "postgres:18-alpine").stdout.decode().strip()
    (ROOT / "names.part").write_text(f"{postgres.name} {created}")
    (ROOT / "names.part").rename(ROOT / "names")
    time.sleep(600)
"""


def _exists(container: str) -> bool:
    """Report whether the container exists, also when it does not run."""
    return docker("container", "inspect", container).returncode == 0


@pytest.fixture
def create_container(postgres: "Postgres") -> "Iterator[Callable[..., str]]":
    """Create containers that never start, and remove them afterwards. Needs a working Docker, as ``postgres`` does."""
    containers: list[str] = []

    def create(*options: str) -> str:
        created = docker("create", *options, IMAGE)
        assert created.returncode == 0, created.stderr
        containers.append(created.stdout.decode().strip())
        return containers[-1]

    yield create
    for container in containers:
        docker("rm", "-f", "-v", container)


def _owner(container: str) -> str:
    """Read the owner label of a container."""
    template = f'{{{{index .Config.Labels "{OWNER_LABEL}"}}}}'
    return docker("container", "inspect", "-f", template, container).stdout.decode().strip()


@pytest.mark.usefixtures("postgres")
def test_new_session_removes_orphans(start_run: "Callable[..., subprocess.Popen[bytes]]", worktree: Path) -> None:
    """The containers of a killed run stay behind, and disappear at the start of the next run."""
    (worktree / "tests/test_hold.py").write_text(HOLD_CONTAINERS_TEST)
    killed = start_run("tests/test_hold.py")
    deadline = time.monotonic() + 90
    while not (worktree / "names").exists():
        assert killed.poll() is None, killed.communicate(timeout=5)[0]
        assert time.monotonic() < deadline
        time.sleep(0.05)
    containers = (worktree / "names").read_text().split()
    killed.kill()
    killed.wait()
    try:
        assert [_exists(container) for container in containers] == [True, True]
        following = start_run("tests/test_quick.py")
        output, _ = following.communicate(timeout=60)
        assert following.returncode == 0, output
        assert [_exists(container) for container in containers] == [False, False]
    finally:
        docker("rm", "-f", "-v", *containers)


def test_new_session_keeps_live_containers(
    create_container: "Callable[..., str]", start_run: "Callable[..., subprocess.Popen[bytes]]"
) -> None:
    """A run in another worktree leaves the container of this live process alone."""
    container = create_container()
    other = start_run("tests/test_quick.py")
    output, _ = other.communicate(timeout=60)
    assert other.returncode == 0, output
    assert _exists(container)


def test_reused_pid_keeps_live_container(create_container: "Callable[..., str]") -> None:
    """Of two owners with the same process number, only the container of the one that ended disappears."""
    in_use = create_container()
    host, pid, _start = _owner(in_use).rsplit("/", 2)
    orphan = create_container("--label", f"{OWNER_LABEL}={host}/{pid}/1")
    remove_orphans()
    assert _exists(in_use)
    assert not _exists(orphan)


@pytest.mark.parametrize("label", ["other-host/1/1", "", "no-owner"])
def test_unknown_owner_keeps_container(create_container: "Callable[..., str]", label: str) -> None:
    """The owner on another host, or in another format, can still be alive."""
    container = create_container("--label", f"{OWNER_LABEL}={label}")
    remove_orphans()
    assert _exists(container)


@pytest.mark.usefixtures("postgres")
def test_container_without_label_stays() -> None:
    """A container that no test run labelled is not ours to remove."""
    assert DOCKER is not None
    created = subprocess.run([DOCKER, "create", IMAGE], capture_output=True, text=True, check=True)  # noqa: S603
    container = created.stdout.strip()
    try:
        remove_orphans()
        assert _exists(container)
    finally:
        docker("rm", "-f", "-v", container)
