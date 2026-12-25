# SPDX-License-Identifier: MPL-2.0
"""Run the recipe of video 7 with a stub of `uv` and a fake home, offline."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")
TIMEOUT_SECONDS = 60
UV_STUB = """#!/bin/sh
all="$*"
case "$all" in *"--group recording"*) ;; *) exit 0 ;; esac
echo "${SSL_CERT_FILE-unset} $PYTHONPATH ${all##*openlineage }" >> "$HOME/seen"
"""

pytestmark = pytest.mark.skipif(JUST is None, reason="just is not installed")


@pytest.mark.parametrize("args", ["rollout", "uc3 retake", "finish"])
def test_recorder_gets_stage_and_retake(tmp_path: Path, args: str) -> None:
    assert JUST is not None
    stub = tmp_path / "bin/uv"
    stub.parent.mkdir()
    stub.write_text(UV_STUB)
    stub.chmod(0o755)
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "PATH": f"{stub.parent}{os.pathsep}{os.environ['PATH']}",
        "SSL_CERT_FILE": "/synthetic/ca.pem",
    }

    result = subprocess.run(  # noqa: S603
        [JUST, "demo-record-integration", *args.split()],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=TIMEOUT_SECONDS,
    )

    prefix = "unset projects/hr/src:e2e"
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "seen").read_text().splitlines() == [
        f"{prefix} playwright install chromium",
        f"{prefix} python e2e/record_integration.py {args}",
    ]
