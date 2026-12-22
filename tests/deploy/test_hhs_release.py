# SPDX-License-Identifier: MPL-2.0
"""Tests for scripts/hhs_release.py and the hhs-release workflow."""

import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "hhs_release.py"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "hhs-release.yml"


@pytest.fixture(scope="module")
def hhs_release() -> ModuleType:
    """Load scripts/hhs_release.py as a module."""
    spec = importlib.util.spec_from_file_location("hhs_release", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hhs_release"] = module
    spec.loader.exec_module(module)
    return module


def workflow() -> dict:
    """Load the hhs-release workflow. PyYAML reads the key `on` as True."""
    return yaml.safe_load(WORKFLOW.read_text())


def job_scripts(job: str) -> str:
    """Return every `run` script of a workflow job, joined."""
    return "\n".join(step.get("run", "") for step in workflow()["jobs"][job]["steps"])


def run_cli(tag: str) -> subprocess.CompletedProcess[str]:
    """Run `hhs_release.py outputs <tag>` from the repo root."""
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT), "outputs", tag], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(("tag", "version"), [("hhs-v0.1.0", "0.1.0"), ("hhs-v1.2.3-rc.4", "1.2.3-rc.4")])
def test_release_version_strips_prefix(hhs_release: ModuleType, tag: str, version: str) -> None:
    """A valid release tag gives the version without `hhs-v`."""
    assert hhs_release.release_version(tag) == version


@pytest.mark.parametrize("tag", ["v0.1.0", "hhs-v1.0", "hhs-v1.0.0-beta", "hhs-v1.0.0-rc.1x", "srdp-base-5512ad0"])
def test_release_version_rejects_bad_tag(hhs_release: ModuleType, tag: str) -> None:
    """A tag outside hhs-vX.Y.Z[-rc.N] raises ValueError that names the tag."""
    with pytest.raises(ValueError, match=re.escape(tag)):
        hhs_release.release_version(tag)


def test_rc_is_not_stable(hhs_release: ModuleType) -> None:
    """Only a version without `-rc.` is stable."""
    assert hhs_release.is_stable("0.1.0")
    assert not hhs_release.is_stable("0.1.0-rc.1")


def test_registry_comes_from_srdp_toml(hhs_release: ModuleType) -> None:
    """The registry is srdp.toml [deploy] hhs_registry."""
    assert hhs_release.hhs_registry(REPO_ROOT / "srdp.toml") == "ghcr.io/ceferonl"


def test_registry_missing_names_the_key(hhs_release: ModuleType, tmp_path: Path) -> None:
    """A srdp.toml without hhs_registry raises KeyError that names the key."""
    srdp_toml = tmp_path / "srdp.toml"
    srdp_toml.write_text('[deploy]\nregistry = "ghcr.io/srdp-hub"\n')
    with pytest.raises(KeyError, match="hhs_registry"):
        hhs_release.hhs_registry(srdp_toml)


def test_cli_writes_github_outputs() -> None:
    """The CLI output is what the version job appends to GITHUB_OUTPUT."""
    result = run_cli("hhs-v0.1.0-rc.1")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["version=0.1.0-rc.1", "stable=false", "registry=ghcr.io/ceferonl"]


def test_cli_fails_on_bad_tag() -> None:
    """An invalid tag exits 1, names the tag on stderr and writes no outputs."""
    result = run_cli("hhs-v1.0")
    assert result.returncode == 1
    assert "hhs-v1.0" in result.stderr
    assert result.stdout == ""


def test_workflow_runs_only_on_release_tags() -> None:
    """Only a pushed hhs-v* tag starts the workflow."""
    assert workflow()[True] == {"push": {"tags": ["hhs-v*"]}}


def test_workflow_builds_the_hhs_images() -> None:
    """The build matrix holds the two HHs images and their Dockerfiles exist."""
    matrix = workflow()["jobs"]["build"]["strategy"]["matrix"]["include"]
    assert {(m["name"], m["dockerfile"]) for m in matrix} == {
        ("hhs-hr", "projects/hhs-hr/Dockerfile"),
        ("srdp-hhs-api", "projects/hhs-hr/api/Dockerfile"),
    }
    assert all((REPO_ROOT / m["dockerfile"]).is_file() for m in matrix)


def test_workflow_signs_images_and_chart() -> None:
    """Build signs the images, chart signs the chart, verify checks both."""
    assert "cosign sign --yes --recursive" in job_scripts("build")
    assert "cosign sign --yes" in job_scripts("chart")
    assert "cosign verify" in job_scripts("verify")


def test_stable_release_must_be_on_main() -> None:
    """The main check sits in the run script, guarded by stable=true, and build needs version."""
    jobs = workflow()["jobs"]
    step = next(s for s in jobs["version"]["steps"] if "merge-base --is-ancestor" in s.get("run", ""))
    assert "if" not in step
    assert "grep -qx 'stable=true'" in step["run"]
    assert "exit 1" in step["run"]
    assert "version" in jobs["build"]["needs"]


def test_main_check_uses_full_remote_ref() -> None:
    """The main check fetches and compares refs/remotes/origin/main, which no tag can shadow."""
    step = next(s for s in workflow()["jobs"]["version"]["steps"] if "merge-base --is-ancestor" in s.get("run", ""))
    assert "+refs/heads/main:refs/remotes/origin/main" in step["run"]
    assert '--is-ancestor "$GITHUB_SHA" refs/remotes/origin/main' in step["run"]


def test_workflow_never_moves_a_version() -> None:
    """Tag refuses a moved image tag, chart refuses an existing version and reads only known errors as free."""
    assert "refusing to move a version tag" in job_scripts("tag")
    assert "manifest unknown" in job_scripts("tag")
    assert "already exists" in job_scripts("chart")
    assert "manifest unknown" in job_scripts("chart")
    assert "name unknown" in job_scripts("chart")
    assert "docker/login-action" in str(workflow()["jobs"]["chart"])


def test_chart_runs_repo_code_before_login() -> None:
    """In the chart job, just chart-deps and helm package run before the ghcr login."""
    steps = workflow()["jobs"]["chart"]["steps"]
    login = next(i for i, s in enumerate(steps) if "docker/login-action" in s.get("uses", ""))
    repo_code = [i for i, s in enumerate(steps) if "just " in s.get("run", "") or "helm package" in s.get("run", "")]
    assert len(repo_code) == 2
    assert max(repo_code) < login


def test_verify_pulls_without_login() -> None:
    """Verify has no login and inspects every ref with --no-creds."""
    verify = workflow()["jobs"]["verify"]
    assert "docker/login-action" not in str(verify)
    assert "--no-creds" in job_scripts("verify")
