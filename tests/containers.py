"""Throwaway containers of the tests, and the cleanup of the ones that a killed test run left behind.

Each container has a label with the process that started it. A new test session removes a container only when that
process ended.
"""

import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

DOCKER = shutil.which("docker")
OWNER_LABEL = "srdp.test.owner"
CREATE_COMMANDS = ("run", "create")
# Field 22 of /proc/<pid>/stat, counted from the first field after the process name.
START_TIME_FIELD = 19


def _host() -> str:
    """Identify the boot and the process namespace in which a process number has a meaning."""
    if sys.platform != "linux":
        return socket.gethostname()
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    return f"{boot}:{Path('/proc/self/ns/pid').readlink()}"


def _start_time(pid: int) -> str | None:
    """Return the start time of a process, or None when no process has this number."""
    if sys.platform != "linux":
        # macOS has no /proc. A fixed locale and time zone give the same text in each session.
        command = ["/bin/ps", "-p", str(pid), "-o", "lstart="]
        env = {"LC_ALL": "C", "TZ": "UTC"}
        shown = subprocess.run(command, env=env, capture_output=True, text=True, check=False)  # noqa: S603
        return shown.stdout.strip() or None
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return None
    # The process name is between parentheses and can contain spaces.
    return stat.rpartition(")")[2].split()[START_TIME_FIELD]


def _owner() -> str:
    """Return the label value of this process."""
    pid = os.getpid()
    return f"{_host()}/{pid}/{_start_time(pid)}"


def _has_ended(owner: str) -> bool:
    """Report whether the process of a label value ended. An owner that cannot be checked counts as alive."""
    host, _, process = owner.partition("/")
    pid, _, start_time = process.partition("/")
    if host != _host() or not pid.isdecimal() or not start_time:
        return False
    # Another start time means that a later process got the same number.
    return _start_time(int(pid)) != start_time


def docker(*args: str) -> subprocess.CompletedProcess[bytes]:
    """Run the docker CLI with fixed arguments and capture its output. A new container gets the owner label."""
    if DOCKER is None:
        pytest.skip("needs Docker for a throwaway container")
    command, *rest = args
    label = ("--label", f"{OWNER_LABEL}={_owner()}") if command in CREATE_COMMANDS else ()
    return subprocess.run([DOCKER, command, *label, *rest], capture_output=True, check=False)  # noqa: S603


def remove_orphans() -> None:
    """Remove the containers of test runs that ended without their cleanup, such as after a SIGKILL."""
    if DOCKER is None:
        return
    template = f'{{{{.ID}}}} {{{{.Label "{OWNER_LABEL}"}}}}'
    listed = docker("ps", "-a", "--no-trunc", "--filter", f"label={OWNER_LABEL}", "--format", template)
    rows = [line.partition(" ") for line in listed.stdout.decode().splitlines()]
    if orphans := [container for container, _, owner in rows if _has_ended(owner)]:
        docker("rm", "-f", "-v", *orphans)
