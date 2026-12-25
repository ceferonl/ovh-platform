# SPDX-License-Identifier: MPL-2.0
"""Check the platform setup that makes Zitadel Login V2 redirect over https after an IdP login."""

import re
import tomllib
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DYNAMIC_DIR = REPO_ROOT / "config" / "traefik" / "dynamic"
PLATFORM_COMPOSE = REPO_ROOT / "deploy" / "docker" / "docker-compose.platform.yml"
HR_COMPOSE = REPO_ROOT / "deploy" / "docker" / "docker-compose.hr.yml"
JUSTFILE = REPO_ROOT / "Justfile"
DOMAIN = tomllib.loads((REPO_ROOT / "srdp.toml").read_text())["deploy"]["domain"]
PUBLIC_HOST_VAR = "SRDP_LOGIN_PUBLIC_HOST"
LOGIN_PATH = "/ui/v2/login"
WEBAUTHN_PATHS = ("/ui/v2/login/passkey", "/ui/v2/login/u2f")


def routing(name: str) -> dict[str, Any]:
    """Load a routing file from config/traefik/dynamic with SRDP_DOMAIN rendered."""
    text = (DYNAMIC_DIR / name).read_text().replace('{{ env "SRDP_DOMAIN" }}', DOMAIN)
    return yaml.safe_load(text)["http"]


def platform_services() -> dict[str, Any]:
    """Load the services of the platform overlay without interpolating it."""
    return yaml.safe_load(PLATFORM_COMPOSE.read_text())["services"]


def hr_services() -> dict[str, Any]:
    """Load the services of the HR overlay without interpolating it."""
    return yaml.safe_load(HR_COMPOSE.read_text())["services"]


def test_public_host_has_no_lowercase_localhost() -> None:
    """Login V2 picks http for a public host that contains "localhost"."""
    justfile = JUSTFILE.read_text()
    assert 'login_public_host := "auth." + uppercase(domain)' in justfile
    public_host = f"auth.{DOMAIN.upper()}"
    assert public_host.lower() == f"auth.{DOMAIN}"
    assert "localhost" not in public_host


def test_platform_recipes_set_the_public_host() -> None:
    """Compose stops on the missing variable, so both recipes set it."""
    recipes = re.findall(r"^platform-(?:up|down).*\n\t(.*)$", JUSTFILE.read_text(), re.MULTILINE)
    assert len(recipes) == 2
    assert all(f"{PUBLIC_HOST_VAR}='{{{{login_public_host}}}}'" in line for line in recipes)


def test_middleware_sets_the_public_host_header() -> None:
    http = routing("login.yml")
    refusal, middleware = http["routers"]["zitadel-login-https"]["middlewares"]
    assert refusal == "no-encoded-slash"
    headers = http["middlewares"][middleware]["headers"]["customRequestHeaders"]
    assert headers == {"X-Zitadel-Public-Host": f'{{{{ env "{PUBLIC_HOST_VAR}" }}}}'}


def test_login_router_wins_over_the_srdp_router() -> None:
    """The srdp.yml router gets the rule length as its priority."""
    router = routing("login.yml")["routers"]["zitadel-login-https"]
    srdp_router = routing("srdp.yml")["routers"]["zitadel-login"]
    assert router["service"] == srdp_router["service"]
    assert router["entryPoints"] == srdp_router["entryPoints"]
    assert f"Host(`auth.{DOMAIN}`)" in router["rule"]
    assert f"PathPrefix(`{LOGIN_PATH}`)" in router["rule"]
    assert router["priority"] > len(srdp_router["rule"])


def test_webauthn_paths_keep_the_srdp_router() -> None:
    """Passkey and U2F registration use the public host as the WebAuthn domain."""
    rule = routing("login.yml")["routers"]["zitadel-login-https"]["rule"]
    for path in WEBAUTHN_PATHS:
        assert f"!PathPrefix(`{path}`)" in rule


def test_traefik_waits_for_the_trusted_domain() -> None:
    """Zitadel refuses every Login V2 request with an unknown public host."""
    traefik = platform_services()["traefik"]
    assert "../../config/traefik/dynamic/login.yml:/etc/traefik/dynamic/login.yml:ro" in traefik["volumes"]
    assert PUBLIC_HOST_VAR in traefik["environment"]
    condition = traefik["depends_on"]["zitadel-trusted-domain"]["condition"]
    assert condition == "service_completed_successfully"


def test_trusted_domain_rerun_succeeds() -> None:
    """The delete goes without --fail before the add, so an existing domain is no error."""
    command = platform_services()["zitadel-trusted-domain"]["command"]
    delete, add = command[: command.index("--next")], command[command.index("--next") :]
    assert "DELETE" in delete
    assert "--fail-with-body" not in delete
    assert "--fail-with-body" in add
    assert add[-1].endswith("/admin/v1/trusted_domains")
    assert f'{{"domain":"${{{PUBLIC_HOST_VAR}}}"}}' in add
