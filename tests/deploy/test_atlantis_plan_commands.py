# SPDX-License-Identifier: MPL-2.0
"""Tests for scripts/atlantis-plan-commands.sh."""

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "atlantis-plan-commands.sh"
PAD_C = "deploy/opentofu/ovhcloud/lakehouse"


def plan_commands(*names: str) -> list[str]:
    """Run the script with the file names on stdin and return its output lines."""
    # Fixed argv, no shell: the script path is a constant of this module.
    result = subprocess.run(  # noqa: S603
        ["sh", str(SCRIPT)],  # noqa: S607
        input="".join(f"{name}\n" for name in names),
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.splitlines()


def test_dev_change_plans_nonprod() -> None:
    """A dev file gives the nonprod plan only."""
    assert plan_commands(f"{PAD_C}/envs/dev/main.tf") == ["atlantis plan"]


def test_prod_change_plans_prod() -> None:
    """A prod file gives the prod plan only."""
    assert plan_commands(f"{PAD_C}/envs/prod/variables.tf") == ["atlantis-prod plan"]


def test_module_change_plans_both() -> None:
    """A module file gives both plans, nonprod first."""
    assert plan_commands(f"{PAD_C}/modules/mks/main.tf") == [
        "atlantis plan",
        "atlantis-prod plan",
    ]


def test_hub_change_plans_nothing() -> None:
    """The hub and the docs give no plan."""
    assert plan_commands(f"{PAD_C}/hub/atlantis.tf", "docs/06-deployment.md") == []


def test_nested_env_file_plans_nothing() -> None:
    """A nested .tf file or a non-.tf file in an env gives no plan."""
    assert plan_commands(f"{PAD_C}/envs/dev/sub/x.tf", f"{PAD_C}/envs/dev/README.md") == []


def test_dev_and_prod_plans_both_once() -> None:
    """Dev, stage and prod files give each plan once."""
    assert plan_commands(
        f"{PAD_C}/envs/dev/main.tf",
        f"{PAD_C}/envs/stage/main.tf",
        f"{PAD_C}/envs/prod/main.tf",
    ) == ["atlantis plan", "atlantis-prod plan"]


def test_empty_input_plans_nothing() -> None:
    """Empty stdin gives no output and exit 0."""
    assert plan_commands() == []


def test_destroy_marker_plans_its_server() -> None:
    """A DESTROY marker gives the plan of the server of its env."""
    assert plan_commands(f"{PAD_C}/envs/stage/DESTROY") == ["atlantis plan"]
    assert plan_commands(f"{PAD_C}/envs/prod/DESTROY") == ["atlantis-prod plan"]


def test_nested_destroy_plans_nothing() -> None:
    """A DESTROY file outside an env root gives no plan."""
    assert plan_commands(f"{PAD_C}/envs/dev/sub/DESTROY", f"{PAD_C}/DESTROY") == []
