# SPDX-License-Identifier: MPL-2.0
"""Check the pad D overlay: Gravitee APIM in front of the OEAPI router."""

import re
from typing import Any

import yaml
from tests.deploy.test_compose_hhs_login import DOMAIN, JUSTFILE, REPO_ROOT, routing

PAD_D_COMPOSE = REPO_ROOT / "deploy" / "docker" / "docker-compose.pad-d.yml"
BASE_COMPOSE = REPO_ROOT / "deploy" / "docker" / "docker-compose.yml"
MANAGEMENT_CONFIG = REPO_ROOT / "config" / "gravitee" / "management-api.yml"
ROUTING_MOUNT = "../../config/traefik/dynamic/hhs-gateway.yml:/etc/traefik/dynamic/hhs-gateway.yml:ro"
GRAVITEE_SECRETS = {"GRAVITEE_DB_PASSWORD", "GRAVITEE_ADMIN_PASSWORD", "GRAVITEE_JWT_SECRET"}
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


def pad_d_services() -> dict[str, Any]:
    """Load the services of the pad D overlay without interpolating it."""
    return yaml.safe_load(PAD_D_COMPOSE.read_text())["services"]


def gateway_routing() -> dict[str, Any]:
    """Return the pad D routing file with SRDP_DOMAIN rendered."""
    return routing("hhs-gateway.yml")


def test_every_pad_d_image_is_pinned() -> None:
    """Every image of the overlay is pinned by digest."""
    images = {name: service["image"] for name, service in pad_d_services().items() if "image" in service}
    assert images
    assert {name: image for name, image in images.items() if not DIGEST.search(image)} == {}


def test_gravitee_routers_run_no_middleware() -> None:
    """The gateway validates the JWT itself and the portal is public."""
    routers = gateway_routing()["routers"]
    assert set(routers) == {"gravitee-gateway", "gravitee-portal", "gravitee-portal-api"}
    assert [name for name, router in routers.items() if "middlewares" in router or "entryPoints" in router] == []


def test_gravitee_hosts_are_gateway_and_portal() -> None:
    """The gateway and the portal get their own hosts and leave api.<domain> alone."""
    rules = {name: router["rule"] for name, router in gateway_routing()["routers"].items()}
    assert rules["gravitee-gateway"] == f"Host(`gateway.{DOMAIN}`)"
    assert rules["gravitee-portal"] == f"Host(`portal.{DOMAIN}`)"
    assert rules["gravitee-portal-api"] == f"Host(`portal.{DOMAIN}`) && PathPrefix(`/portal/`)"


def test_management_api_has_no_route() -> None:
    """Only the portal API of the management API is reachable from outside the Docker network."""
    rules = " ".join(router["rule"] for router in gateway_routing()["routers"].values())
    assert "/management" not in rules


def test_traefik_reaches_every_gravitee_service() -> None:
    """Traefik sits on the app network only, so every routed service joins it."""
    traefik_networks = set(yaml.safe_load(BASE_COMPOSE.read_text())["services"]["traefik"]["networks"])
    services = pad_d_services()
    for target in gateway_routing()["services"].values():
        (server,) = target["loadBalancer"]["servers"]
        host = server["url"].split("//", 1)[1].split(":", 1)[0]
        assert traefik_networks & set(services[host]["networks"]), host


def test_traefik_mounts_gateway_routing() -> None:
    """The overlay mounts the routing file into Traefik."""
    assert ROUTING_MOUNT in pad_d_services()["traefik"]["volumes"]


def test_gravitee_secrets_come_from_env() -> None:
    """Every Gravitee credential is a required variable of .env."""
    text = PAD_D_COMPOSE.read_text()
    assert {name for name in GRAVITEE_SECRETS if f"${{{name}:?" in text} == GRAVITEE_SECRETS


def test_management_config_has_admin_only() -> None:
    """The default users with known passwords are gone; admin gets its password from the environment."""
    providers = yaml.safe_load(MANAGEMENT_CONFIG.read_text())["security"]["providers"]
    memory = next(provider for provider in providers if provider["type"] == "memory")
    assert [entry["username"] for entry in memory["users"]] == ["admin"]
    env = pad_d_services()["gravitee-management-api"]["environment"]
    expected = {
        "gravitee_security_providers_0_users_0_password": "GRAVITEE_ADMIN_PASSWORD",
        "gravitee_jwt_secret": "GRAVITEE_JWT_SECRET",
    }
    assert {key: env[key].removeprefix("${").split(":?")[0] for key in expected} == expected


def test_gateway_trusts_the_mkcert_ca() -> None:
    """The gateway fetches the Zitadel keys over TLS with the mkcert root CA in its trust store."""
    gateway = pad_d_services()["gravitee-gateway"]
    assert "./certs/mkcert-root-ca.pem:/etc/certs/mkcert-root-ca.pem:ro" in gateway["volumes"]
    options = gateway["environment"]["JAVA_TOOL_OPTIONS"]
    assert "-Djavax.net.ssl.trustStore=/tmp/truststore.p12" in options
    assert "-Dvertx.disableDnsResolver=true" in options


def test_gateway_stores_rate_limits_in_postgres() -> None:
    """The rate-limit counters live in gravitee-db."""
    env = pad_d_services()["gravitee-gateway"]["environment"]
    assert (env["gravitee_management_type"], env["gravitee_ratelimit_type"]) == ("jdbc", "jdbc")


def test_gravitee_services_drop_capabilities() -> None:
    """Every Gravitee service except the database drops all capabilities."""
    services = pad_d_services()
    hardened = [name for name in services if name.startswith("gravitee-") and name != "gravitee-db"]
    assert len(hardened) == 4
    assert [name for name in hardened if services[name].get("cap_drop") != ["ALL"]] == []


def test_pad_d_recipes_load_the_overlay() -> None:
    """pad-d-up and pad-d-down load the HHs and the pad D overlay."""
    justfile = JUSTFILE.read_text()
    assert 'pad_d_compose := hhs_compose + " -f docker-compose.pad-d.yml"' in justfile
    for recipe in ("pad-d-up", "pad-d-down"):
        body = re.search(rf"^{recipe}.*\n((?:\t.*\n)+)", justfile, re.MULTILINE)
        assert body is not None, recipe
        assert "{{pad_d_compose}}" in body.group(1), recipe
