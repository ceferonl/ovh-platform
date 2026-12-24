# SPDX-License-Identifier: MPL-2.0
"""Static checks of the Polaris spike (#163): the Compose file and the just recipes."""

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE = REPO_ROOT / "spikes" / "polaris" / "compose.yml"
JUSTFILE = REPO_ROOT / "Justfile"


def compose() -> dict:
    """Load the Compose file of the spike."""
    return yaml.safe_load(COMPOSE.read_text())


def recipe(name: str) -> str:
    """Return the text of a just recipe, from its header to the first empty line."""
    match = re.search(rf"^{re.escape(name)}[ :].*?(?=\n\s*\n|\Z)", JUSTFILE.read_text(), re.MULTILINE | re.DOTALL)
    assert match, f"recipe {name} not found"
    return match[0]


def test_compose_project_is_separate() -> None:
    """The spike runs as its own Compose project, apart from the demo stack."""
    assert compose()["name"] == "srdp-polaris-spike"


def test_compose_publishes_no_ports() -> None:
    """No spike service publishes a host port."""
    assert [n for n, s in compose()["services"].items() if "ports" in s] == []


def test_services_set_no_new_privileges() -> None:
    """Every spike service runs with no-new-privileges."""
    services = compose()["services"].values()
    assert all("no-new-privileges:true" in s.get("security_opt", []) for s in services)


def test_run_starts_from_fresh_install() -> None:
    """spike-polaris-run removes the volumes of an earlier run before it starts."""
    assert "down -v --remove-orphans" in recipe("spike-polaris-run")


def test_down_keeps_shared_bucket() -> None:
    """spike-polaris-down never destroys the shared bucket of #94."""
    body = recipe("spike-polaris-down")
    assert "iceberg-spike-destroy" not in body
    assert "tofu" not in body
