# SPDX-License-Identifier: MPL-2.0
"""Check the own Traefik router, the JWT settings and the CA copy of the OEAPI paths."""

import re
from typing import Any

from tests.deploy.test_compose_login import DOMAIN, JUSTFILE, platform_services, routing

ROUTING_MOUNT = "../../config/traefik/dynamic/oeapi.yml:/etc/traefik/dynamic/oeapi.yml:ro"
CA_MOUNT = "./certs/mkcert-root-ca.pem:/etc/certs/mkcert-root-ca.pem:ro"
JWT_KEYS = {"OEAPI_ISSUER", "OEAPI_PROJECT_ID", "OEAPI_JWKS_URL", "OEAPI_CA_BUNDLE"}


def oeapi_router() -> dict[str, Any]:
    """Return the oeapi router."""
    return routing("oeapi.yml")["routers"]["oeapi"]


def test_oeapi_router_runs_no_forward_auth() -> None:
    """The API validates the JWT itself, so no forwardAuth runs before it."""
    router = oeapi_router()
    assert router["middlewares"] == ["no-encoded-slash"]
    assert router["service"] == "api"


def test_oeapi_router_has_no_entrypoints() -> None:
    """The router shares the entrypoints of the api router, which sets none."""
    assert "entryPoints" not in oeapi_router()
    assert "entryPoints" not in routing("srdp.yml")["routers"]["api"]


def test_oeapi_router_wins_over_api_router() -> None:
    """Traefik ranks by rule length, so the priority beats the api router."""
    router = oeapi_router()
    srdp_router = routing("srdp.yml")["routers"]["api"]
    assert router["priority"] > len(srdp_router["rule"])
    for part in (f"Host(`api.{DOMAIN}`)", "PathPrefix(`/persons`)", "PathPrefix(`/organisations`)"):
        assert part in router["rule"]


def test_traefik_mounts_oeapi_routing() -> None:
    """The platform overlay mounts the routing file into Traefik."""
    assert ROUTING_MOUNT in platform_services()["traefik"]["volumes"]


def test_api_gets_jwt_settings() -> None:
    """The API gets the four JWT settings and the mkcert root CA."""
    api = platform_services()["api"]
    assert set(api["environment"]) >= JWT_KEYS
    assert CA_MOUNT in api["volumes"]


def test_docker_tls_copies_the_ca() -> None:
    """The docker-tls recipe copies the mkcert root CA next to the certificates."""
    recipe = re.search(r"^docker-tls:\n((?:\t.*\n)+)", JUSTFILE.read_text(), re.MULTILINE)
    assert recipe is not None
    assert 'cp "$(mkcert -CAROOT)/rootCA.pem" deploy/docker/certs/mkcert-root-ca.pem' in recipe.group(1)
