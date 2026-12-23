# SPDX-License-Identifier: MPL-2.0
"""Tests for the per-server Atlantis repo files of pad C."""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
import yaml

PAD_C = Path(__file__).resolve().parents[2] / "deploy/opentofu/ovhcloud/pad-c"
ENVS_DIR = "deploy/opentofu/ovhcloud/pad-c/envs"
REPO_FILES = ("atlantis-nonprod.yaml", "atlantis-prod.yaml")


def load_projects(name: str) -> list[dict[str, object]]:
    """Return the projects of one repo file."""
    return yaml.safe_load((PAD_C / name).read_text())["projects"]


def test_nonprod_projects_dev_and_stage() -> None:
    """The nonprod file lists dev and stage, each with its own workflow."""
    projects = load_projects("atlantis-nonprod.yaml")
    assert {p["dir"] for p in projects} == {f"{ENVS_DIR}/dev", f"{ENVS_DIR}/stage"}
    assert all(p["workflow"] == str(p["dir"]).rsplit("/", 1)[-1] for p in projects)


def test_prod_projects_prod_only() -> None:
    """The prod file lists envs/prod only, with the prod workflow."""
    projects = load_projects("atlantis-prod.yaml")
    assert [(p["dir"], p["workflow"]) for p in projects] == [(f"{ENVS_DIR}/prod", "prod")]


@pytest.mark.parametrize("name", REPO_FILES)
def test_repo_configs_disable_autodiscover(name: str) -> None:
    """Both files use version 3 and turn autodiscover off."""
    config = yaml.safe_load((PAD_C / name).read_text())
    assert config["version"] == 3
    assert config["autodiscover"] == {"mode": "disabled"}


@pytest.mark.parametrize("name", REPO_FILES)
def test_repo_configs_skip_hub(name: str) -> None:
    """No project plans the hub or the access root (C18)."""
    for project in load_projects(name):
        assert not str(project["dir"]).startswith(
            (
                "deploy/opentofu/ovhcloud/pad-c/hub",
                "deploy/opentofu/ovhcloud/pad-c/access",
            )
        )


AUTHZ_TEMPLATE = PAD_C / "hub/templates/atlantis-authz.sh.tftpl"
COMMAND_USERS = ["srdp-hhs-agent[bot]", "CorneeldH"]


def render_authz() -> str:
    """Render the authz template with tofu console."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    expr = (
        f'jsonencode(templatefile("{AUTHZ_TEMPLATE}", '
        f'{{command = "atlantis-prod", users = {json.dumps(COMMAND_USERS)}}}))'
    )
    with tempfile.TemporaryDirectory() as empty:
        # Fixed argv, no shell: the expression is built from constants of this module.
        result = subprocess.run(  # noqa: S603
            [tofu, f"-chdir={empty}", "console"],
            input=expr,
            capture_output=True,
            text=True,
            check=False,
        )
    assert result.returncode == 0, result.stderr
    return json.loads(json.loads(result.stdout))


def run_authz(script: str, user: str) -> subprocess.CompletedProcess[str]:
    """Run the rendered script with sh for one user name."""
    # Fixed argv, no shell string: the script text and user name are test constants.
    return subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script],
        env={"USER_NAME": user, "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.xdist_group("tofu")
def test_authz_passes_listed_user() -> None:
    """A listed user, bot suffix included, gets pass as the last line."""
    result = run_authz(render_authz(), "srdp-hhs-agent[bot]")
    assert result.returncode == 0
    assert result.stdout.strip().splitlines()[-1] == "pass"


@pytest.mark.xdist_group("tofu")
@pytest.mark.parametrize("user", ["srdp-hhs-agentb", "mallory"])
def test_authz_denies_other_user(user: str) -> None:
    """An unlisted user gets exit 0 and no pass line."""
    result = run_authz(render_authz(), user)
    assert result.returncode == 0
    assert result.stdout.strip().splitlines()[-1] != "pass"


PADC_TOFU_TEMPLATE = PAD_C / "hub/templates/padc-tofu.sh.tftpl"
ENV_DIR = "/nonexistent/atlantis-env"


def render_padc_tofu() -> str:
    """Render the padc-tofu template with tofu console."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    expr = (
        f'jsonencode(templatefile("{PADC_TOFU_TEMPLATE}", {{env_dir = "{ENV_DIR}", tofu_bin = "/nonexistent/tofu"}}))'
    )
    with tempfile.TemporaryDirectory() as empty:
        # Fixed argv, no shell: the expression is built from constants of this module.
        result = subprocess.run(  # noqa: S603
            [tofu, f"-chdir={empty}", "console"],
            input=expr,
            capture_output=True,
            text=True,
            check=False,
        )
    assert result.returncode == 0, result.stderr
    return json.loads(json.loads(result.stdout))


def run_padc_tofu(script: Path, env: str, repo_rel_dir: str) -> subprocess.CompletedProcess[str]:
    """Run the rendered padc-tofu with sh for one environment and project directory."""
    # Fixed argv, no shell string: all values are test constants.
    return subprocess.run(  # noqa: S603
        ["/bin/sh", str(script), env, "PLAN", "version"],
        env={"REPO_REL_DIR": repo_rel_dir, "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def padc_tofu_script(tmp_path: Path) -> Path:
    """Write the rendered padc-tofu to a temporary file."""
    script = tmp_path / "padc-tofu"
    script.write_text(render_padc_tofu())
    return script


@pytest.mark.xdist_group("tofu")
@pytest.mark.parametrize(
    ("env", "repo_rel_dir"),
    [("dev", f"{ENVS_DIR}/prod"), ("prod", f"{ENVS_DIR}/dev"), ("dev", ""), ("dev", f"{ENVS_DIR}/dev/x")],
)
def test_padc_tofu_rejects_wrong_dir(padc_tofu_script: Path, env: str, repo_rel_dir: str) -> None:
    """A project directory of another environment exits 2 before any secrets read."""
    result = run_padc_tofu(padc_tofu_script, env, repo_rel_dir)
    assert result.returncode == 2
    assert "does not match" in result.stderr
    assert ENV_DIR not in result.stderr


@pytest.mark.xdist_group("tofu")
def test_padc_tofu_rejects_unknown_env(padc_tofu_script: Path) -> None:
    """An environment other than dev, stage or prod exits 2."""
    result = run_padc_tofu(padc_tofu_script, "qa", f"{ENVS_DIR}/qa")
    assert result.returncode == 2
    assert "environment must be" in result.stderr


@pytest.mark.xdist_group("tofu")
def test_padc_tofu_passes_guard_for_own_dir(padc_tofu_script: Path) -> None:
    """The own directory passes the guard and only then reads the secrets file."""
    result = run_padc_tofu(padc_tofu_script, "dev", f"{ENVS_DIR}/dev")
    assert "does not match" not in result.stderr
    assert f"{ENV_DIR}/dev.secrets" in result.stderr
