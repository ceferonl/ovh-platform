# SPDX-License-Identifier: MPL-2.0
"""Static checks of the Lakekeeper authorization spike (#389): the Compose file and the just recipes."""

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE = REPO_ROOT / "spikes" / "lakekeeper-authz" / "compose.yml"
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
    assert compose()["name"] == "srdp-lakekeeper-authz-spike"


def test_compose_publishes_no_ports() -> None:
    """No spike service publishes a host port."""
    assert [n for n, s in compose()["services"].items() if "ports" in s] == []


def test_services_set_no_new_privileges() -> None:
    """Every spike service runs with no-new-privileges."""
    assert all("no-new-privileges:true" in s.get("security_opt", []) for s in compose()["services"].values())


def test_lakekeeper_uses_openfga_and_zitadel() -> None:
    """Lakekeeper checks tokens of Zitadel and keeps privileges in OpenFGA."""
    env = compose()["services"]["lakekeeper"]["environment"]
    assert env["LAKEKEEPER__AUTHZ_BACKEND"] == "openfga"
    assert env["LAKEKEEPER__OPENID_PROVIDER_URI"] == "http://zitadel:8080"
    assert "ZITADEL_PROJECT_ID" in env["LAKEKEEPER__OPENID_AUDIENCE"]
    assert "ZITADEL_PROJECT_ID" in env["LAKEKEEPER__OPENID_ROLES_CLAIM"]


def test_lakekeeper_waits_for_its_providers() -> None:
    """Lakekeeper reads Zitadel and OpenFGA once at its start, so both must be healthy."""
    depends_on = compose()["services"]["lakekeeper"]["depends_on"]
    assert {depends_on[name]["condition"] for name in ("zitadel", "openfga")} == {"service_healthy"}


def test_openfga_keeps_grants_in_postgres() -> None:
    """The privileges survive a restart of OpenFGA."""
    assert compose()["services"]["openfga"]["environment"]["OPENFGA_DATASTORE_ENGINE"] == "postgres"


def test_run_starts_from_fresh_install() -> None:
    """The run recipe removes containers and volumes before it starts the stack."""
    body = recipe("spike-lakekeeper-authz-run")
    assert body.index("down -v --remove-orphans") < body.index("up -d --wait")


def test_run_knows_project_before_lakekeeper() -> None:
    """Lakekeeper never starts with the placeholder audience."""
    body = recipe("spike-lakekeeper-authz-run")
    assert body.index("export LAKEKEEPER_AUTHZ_SPIKE_ZITADEL_PROJECT_ID") < body.index("up -d --wait lakekeeper")


def test_run_restarts_openfga_before_lakekeeper() -> None:
    """Lakekeeper restarts only when OpenFGA is ready again."""
    body = recipe("spike-lakekeeper-authz-run")
    assert body.index("restart openfga") < body.index("up -d --wait openfga\n") < body.index("restart lakekeeper")
