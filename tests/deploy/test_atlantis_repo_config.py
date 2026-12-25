# SPDX-License-Identifier: MPL-2.0
"""Tests for the per-server Atlantis repo files of pad C."""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
import yaml

PAD_C = Path(__file__).resolve().parents[2] / "deploy/opentofu/ovhcloud/lakehouse"
ENVS_DIR = "deploy/opentofu/ovhcloud/lakehouse/envs"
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
                "deploy/opentofu/ovhcloud/lakehouse/hub",
                "deploy/opentofu/ovhcloud/lakehouse/access",
            )
        )


AUTHZ_TEMPLATE = PAD_C / "hub/templates/atlantis-authz.sh.tftpl"
COMMAND_USERS = ["platform-deploy-agent[bot]", "CorneeldH"]
PLAN_USERS = ["github-actions[bot]"]


def render_authz() -> str:
    """Render the authz template with tofu console."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    expr = (
        f'jsonencode(templatefile("{AUTHZ_TEMPLATE}", '
        f'{{command = "atlantis-prod", users = {json.dumps(COMMAND_USERS)}, '
        f"plan_users = {json.dumps(PLAN_USERS)}}}))"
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


def run_authz(script: str, user: str, command: str = "plan") -> subprocess.CompletedProcess[str]:
    """Run the rendered script with sh for one user name and Atlantis command."""
    # Fixed argv, no shell string: the script text and user name are test constants.
    return subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script, "atlantis-authz", command, "ceferonl/srdp-hhs-demo"],
        env={"USER_NAME": user, "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.xdist_group("tofu")
def test_authz_passes_listed_user() -> None:
    """A listed user, bot suffix included, gets pass as the last line."""
    result = run_authz(render_authz(), "platform-deploy-agent[bot]")
    assert result.returncode == 0
    assert result.stdout.strip().splitlines()[-1] == "pass"


@pytest.mark.xdist_group("tofu")
@pytest.mark.parametrize("user", ["platform-deploy-agentb", "mallory"])
def test_authz_denies_other_user(user: str) -> None:
    """An unlisted user gets exit 0 and no pass line."""
    result = run_authz(render_authz(), user)
    assert result.returncode == 0
    assert result.stdout.strip().splitlines()[-1] != "pass"


@pytest.mark.xdist_group("tofu")
def test_authz_passes_plan_user_on_plan() -> None:
    """A plan user gets pass for the plan command."""
    result = run_authz(render_authz(), "github-actions[bot]", "plan")
    assert result.returncode == 0
    assert result.stdout.strip().splitlines()[-1] == "pass"


@pytest.mark.xdist_group("tofu")
@pytest.mark.parametrize("command", ["apply", "import", "state", "unlock", ""])
def test_authz_denies_plan_user_other(command: str) -> None:
    """A plan user gets no pass for any command other than plan."""
    result = run_authz(render_authz(), "github-actions[bot]", command)
    assert result.returncode == 0
    assert result.stdout.strip().splitlines()[-1] != "pass"


@pytest.mark.xdist_group("tofu")
def test_authz_command_user_may_apply() -> None:
    """A command user still gets pass for apply."""
    result = run_authz(render_authz(), "CorneeldH", "apply")
    assert result.stdout.strip().splitlines()[-1] == "pass"


@pytest.mark.parametrize("name", REPO_FILES)
def test_repo_configs_autoplan_off(name: str) -> None:
    """Every project keeps when_modified and turns autoplan off."""
    for project in load_projects(name):
        assert project["autoplan"] == {
            "enabled": False,
            "when_modified": ["*.tf", "../../modules/**/*.tf", "DESTROY"],
        }


@pytest.mark.parametrize("name", REPO_FILES)
def test_autoplan_watches_destroy_marker(name: str) -> None:
    """Every project plans on a change of *.tf and of DESTROY."""
    for project in load_projects(name):
        assert {"*.tf", "DESTROY"} <= set(project["autoplan"]["when_modified"])
