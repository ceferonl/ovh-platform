"""Check which name, domain and components Compose passes to the start page."""

from pathlib import Path

import pytest
import yaml
from tests.deploy.hub_env import hub_active, serves
from tests.deploy.test_compose import COMPOSE_FILE, DOCKER, DOMAIN, REPO_ROOT, render_project
from tests.deploy.test_compose_beelink import PLATFORM_REQUIRED_ENV, beelink_files

from srdp.hub.catalog import ENTRIES

pytestmark = pytest.mark.skipif(DOCKER is None, reason="needs docker compose")

BASE = {"dagster", "marimo", "streamlit", "api", "duckdb", "marquez", "zitadel"}
PLATFORM_FILES = (COMPOSE_FILE, COMPOSE_FILE.parent / "docker-compose.platform.yml")
TRAEFIK_DYNAMIC = REPO_ROOT / "config" / "traefik" / "dynamic"


@pytest.fixture(autouse=True)
def clean_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep variables of the shell out of the rendered project, because they override the .env file."""
    for name in ("COMPOSE_PROFILES", "PLATFORM_NAME", "SRDP_DOMAIN", *PLATFORM_REQUIRED_ENV):
        monkeypatch.delenv(name, raising=False)


def hub_environment(tmp_path: Path, env: dict[str, str], files: tuple[Path, ...] = (COMPOSE_FILE,)) -> dict[str, str]:
    """Return the environment of the hub service in the rendered project."""
    return render_project(tmp_path, env, files=files)["services"]["hub"]["environment"]


def test_base_stack_shows_its_apps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The base file passes the domain, the default name and its own apps."""
    environment = hub_environment(tmp_path, {})

    assert hub_active(environment, monkeypatch) == BASE
    assert environment["HUB_DOMAIN"] == DOMAIN
    assert environment["HUB_NAME"] == "Dataplatform"


def test_platform_name_comes_from_env(tmp_path: Path) -> None:
    """PLATFORM_NAME sets the name on the page."""
    assert hub_environment(tmp_path, {"PLATFORM_NAME": "Proef"})["HUB_NAME"] == "Proef"


def test_monitoring_profile_adds_grafana(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The profile monitoring in COMPOSE_PROFILES turns grafana on, next to other profiles."""
    environment = hub_environment(tmp_path, {"COMPOSE_PROFILES": "iceberg,s3,monitoring"})

    assert hub_active(environment, monkeypatch) == BASE | {"grafana"}


def test_openmetadata_profile_adds_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The profile openmetadata in COMPOSE_PROFILES turns the catalog on."""
    env = {**PLATFORM_REQUIRED_ENV, "COMPOSE_PROFILES": "openmetadata"}

    environment = hub_environment(tmp_path, env, PLATFORM_FILES)

    assert hub_active(environment, monkeypatch) == BASE | {"openmetadata"}


def test_integration_layer_adds_the_portal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The Beelink stack with the integration layer shows grafana and the portal."""
    environment = hub_environment(tmp_path, PLATFORM_REQUIRED_ENV, tuple(beelink_files("integratie")))

    assert hub_active(environment, monkeypatch) == BASE | {"grafana", "portal"}


def test_lakehouse_has_no_portal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The Beelink lakehouse stack shows grafana and no portal."""
    environment = hub_environment(tmp_path, PLATFORM_REQUIRED_ENV, tuple(beelink_files("lakehouse")))

    assert hub_active(environment, monkeypatch) == BASE | {"grafana"}


def router_rules() -> list[str]:
    """Return the rule of each Traefik router in the dynamic files, with the domain filled in."""
    rules: list[str] = []
    for path in TRAEFIK_DYNAMIC.glob("*.yml"):
        # Template lines such as {{- if }} are not YAML.
        text = "\n".join(line for line in path.read_text().splitlines() if not line.lstrip().startswith("{{"))
        routers = yaml.safe_load(text).get("http", {}).get("routers") or {}
        rules += [router["rule"].replace('{{ env "SRDP_DOMAIN" }}', DOMAIN) for router in routers.values()]
    return rules


def test_every_link_has_a_route(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each link that Compose can turn on has a router for its host and path."""
    env = {**PLATFORM_REQUIRED_ENV, "COMPOSE_PROFILES": "openmetadata"}
    environment = hub_environment(tmp_path, env, tuple(beelink_files("integratie")))
    active = hub_active(environment, monkeypatch)
    rules = router_rules()
    links = {
        (f"{entry.host}.{DOMAIN}" if entry.host else DOMAIN, entry.path)
        for entry in ENTRIES
        if entry.component in active
    }

    assert active == BASE | {"grafana", "openmetadata", "portal"}
    assert {
        (host, path) for host, path in links if not any(serves(rule, host, path, DOMAIN) for rule in rules)
    } == set()
