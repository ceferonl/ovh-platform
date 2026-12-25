# SPDX-License-Identifier: MPL-2.0
"""Tests that project code reaches the lake only through the platform interface."""

import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DUCKLAKE_LEAKS = (
    "ducklake_snapshots|DuckLakeCredentials|dlt.destinations.ducklake|ducklake_set_option"
    "|ducklake_merge_adjacent_files|ducklake_expire_snapshots|ducklake_cleanup_old_files|ducklake_delete_orphaned_files"
)
GIT_GREP_NO_MATCH = 1


def test_projects_do_not_use_ducklake_directly() -> None:
    """Git grep finds no DuckLake function, credential class or dlt destination under projects/."""
    git = shutil.which("git")
    assert git
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [git, "grep", "-n", "-E", DUCKLAKE_LEAKS, "--", "projects/"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == GIT_GREP_NO_MATCH, result.stdout or result.stderr
