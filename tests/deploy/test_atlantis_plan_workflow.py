# SPDX-License-Identifier: MPL-2.0
"""Tests for .github/workflows/atlantis-plan.yml."""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "atlantis-plan.yml"
PLAN_SCRIPT = REPO_ROOT / "scripts" / "atlantis-plan-commands.sh"
HEAD_SHA = "a" * 40
PAD_C = "deploy/opentofu/ovhcloud/pad-c"
LOOP_TIMEOUT_SECONDS = 30

STUB_GH = """#!/bin/sh
case "$1 $2" in
  "api repos/"*"/pulls?"*) echo 7 ;;
  "api repos/"*"/pulls/"*) printf '%s\\t%s\\n' "$STUB_SHA" "$STUB_STATE" ;;
  "pr diff")
    [ "${STUB_DIFF_FAILS:-}" = 1 ] && exit 1
    echo "$STUB_FILE" ;;
  "pr comment") echo "$7" >> "$STUB_LOG" ;;
  *) echo "unexpected gh call: $*" >&2; exit 2 ;;
esac
"""


def workflow() -> dict:
    """Load the workflow file."""
    return yaml.safe_load(WORKFLOW.read_text())


def on_block() -> dict:
    """Return the trigger block, which PyYAML reads under the key True."""
    return workflow()[True]


def job() -> dict:
    """Return the plan job."""
    return workflow()["jobs"]["plan"]


def comment_step() -> dict:
    """Return the step that posts the comments."""
    return next(step for step in job()["steps"] if "gh pr comment" in step.get("run", ""))


def run_script() -> str:
    """Return the run script of the comment step."""
    return comment_step()["run"]


def run_loop(
    tmp_path: Path, pr_sha: str, state: str, *, diff_fails: bool = False
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run the comment script against a stub gh and return the result and the comments."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(STUB_GH)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    (tmp_path / "scripts").mkdir()
    shutil.copy(PLAN_SCRIPT, tmp_path / "scripts" / PLAN_SCRIPT.name)
    log = tmp_path / "comments.log"
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HEAD_SHA": HEAD_SHA,
        "HEAD_BRANCH": "feature",
        "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_REPOSITORY_OWNER": "owner",
        "WAIT_SECONDS": "2",
        "POLL_SECONDS": "1",
        "STUB_SHA": pr_sha,
        "STUB_STATE": state,
        "STUB_FILE": f"{PAD_C}/envs/dev/main.tf",
        "STUB_LOG": str(log),
        "STUB_DIFF_FAILS": "1" if diff_fails else "0",
    }
    # Fixed argv with the script text from our own workflow file.
    result = subprocess.run(  # noqa: S603
        ["bash", "-eo", "pipefail", "-c", run_script()],  # noqa: S607
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=LOOP_TIMEOUT_SECONDS,
        check=False,
    )
    comments = log.read_text().splitlines() if log.exists() else []
    return result, comments


def test_triggers_on_ci_completion() -> None:
    """The workflow runs only on a completed CI run."""
    assert on_block() == {"workflow_run": {"workflows": ["CI"], "types": ["completed"]}}


def test_permissions_are_minimal() -> None:
    """Top level grants nothing, the job only reads contents and writes PRs."""
    assert workflow()["permissions"] == {}
    assert job()["permissions"] == {"contents": "read", "pull-requests": "write"}


def test_job_guard_success_same_repo() -> None:
    """The job runs only for a successful same-repo pull request run."""
    guard = job()["if"]
    for part in (
        "github.event.workflow_run.conclusion == 'success'",
        "github.event.workflow_run.event == 'pull_request'",
        "github.event.workflow_run.head_repository.full_name == github.repository",
    ):
        assert part in guard


def test_script_has_no_expressions() -> None:
    """No run script interpolates a GitHub expression."""
    assert all("${{" not in step.get("run", "") for step in job()["steps"])


def test_script_waits_for_mergeable() -> None:
    """The script checks head sha and mergeable_state before it comments."""
    run = run_script()
    assert "mergeable_state" in run
    assert "HEAD_SHA" in run
    assert run.index("mergeable_state") < run.index("gh pr comment")


def test_script_shell_is_bash() -> None:
    """The comment step runs under bash, so a failed pipe fails the step."""
    assert comment_step()["shell"] == "bash"


def test_script_uses_plan_commands() -> None:
    """The script reads the comments from scripts/atlantis-plan-commands.sh."""
    assert "scripts/atlantis-plan-commands.sh" in run_script()


def test_loop_comments_when_clean(tmp_path: Path) -> None:
    """A clean pull request on the head sha gets one plan comment."""
    result, comments = run_loop(tmp_path, HEAD_SHA, "clean")
    assert result.returncode == 0
    assert comments == ["atlantis plan"]


def test_loop_skips_newer_push(tmp_path: Path) -> None:
    """A pull request head that differs from the run sha gets no comment."""
    result, comments = run_loop(tmp_path, "b" * 40, "clean")
    assert result.returncode == 0
    assert comments == []


def test_loop_stops_when_blocked(tmp_path: Path) -> None:
    """A pull request that stays blocked gets a warning and no comment."""
    result, comments = run_loop(tmp_path, HEAD_SHA, "blocked")
    assert result.returncode == 0
    assert comments == []
    assert "::warning::" in result.stdout


def test_loop_fails_on_diff_error(tmp_path: Path) -> None:
    """A failing gh pr diff fails the step and posts nothing."""
    result, comments = run_loop(tmp_path, HEAD_SHA, "clean", diff_fails=True)
    assert result.returncode != 0
    assert comments == []
