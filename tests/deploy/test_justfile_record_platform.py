# SPDX-License-Identifier: MPL-2.0
"""Check the demo-record-platform recipe with stub tools, offline."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")

pytestmark = pytest.mark.skipif(JUST is None, reason="just is not installed")


def run_recipe(tmp_path: Path, *args: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run the recipe in a folder with a stub session script and a stub uv, and return the calls."""
    assert JUST is not None
    log = tmp_path / "log.txt"
    log.touch()
    (tmp_path / "bin").mkdir()
    (tmp_path / "scripts").mkdir()
    stubs = {
        # The variables of the Justfile also call uv, and those calls do not count.
        tmp_path / "bin" / "uv": 'case "$*" in *"--group recording"*) echo "uv $*" >> "$STUB_LOG" ;; esac\n',
        tmp_path / "scripts" / "padc-mesh-session.sh": (
            'echo "session $1 $SRDP_DOMAIN $SRDP_RECORD_ENV ${SSL_CERT_FILE-unset}" >> "$STUB_LOG"\n'
            "shift\n"
            '"$@"\n'
            "exit 3\n"
        ),
    }
    for path, body in stubs.items():
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "STUB_LOG": str(log),
        "SSL_CERT_FILE": "/synthetic/ca.pem",
    }
    command = [JUST, "--justfile", str(REPO_ROOT / "Justfile"), "--working-directory", str(tmp_path)]
    result = subprocess.run(  # noqa: S603
        [*command, "--set", "padc_zone", "example.test", "demo-record-platform", *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    return result, log.read_text().splitlines()


@pytest.mark.parametrize("args", [(), ("dev",)], ids=["default", "dev"])
def test_recorder_runs_in_mesh_session(tmp_path: Path, args: tuple[str, ...]) -> None:
    """The installs come first, the recorder runs inside the session, and its exit code stays."""
    result, calls = run_recipe(tmp_path, *args)

    assert result.returncode == 3, result.stderr
    install, session, recorder = calls
    assert install.endswith("playwright install chromium")
    assert session == "session dev dev.hhs.example.test dev unset"
    assert recorder.startswith("uv run --no-sync ")
    assert recorder.endswith("python e2e/record_platform.py")


@pytest.mark.parametrize("env_name", ["stage", "prod", "beelink", "", "Dev"])
def test_other_env_starts_nothing(tmp_path: Path, env_name: str) -> None:
    """Every environment except dev stops the recipe before the installs and the mesh session."""
    result, calls = run_recipe(tmp_path, env_name)

    assert result.returncode == 2
    assert f"cannot film env '{env_name}', use dev" in result.stderr
    assert calls == []
