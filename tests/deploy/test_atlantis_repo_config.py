# SPDX-License-Identifier: MPL-2.0
"""Tests for the per-server Atlantis repo files of pad C."""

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
