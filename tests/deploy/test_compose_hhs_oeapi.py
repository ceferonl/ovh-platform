# SPDX-License-Identifier: MPL-2.0
"""Check the own Traefik router, the JWT settings and the CA copy of the OEAPI paths."""

import re
from typing import Any

from tests.deploy.test_compose_hhs_login import DOMAIN, JUSTFILE, hhs_services, routing

ROUTING_MOUNT = "../../config/traefik/dynamic/hhs-oeapi.yml:/etc/traefik/dynamic/hhs-oeapi.yml:ro"
CA_MOUNT = "./certs/mkcert-root-ca.pem:/etc/certs/mkcert-root-ca.pem:ro"
JWT_KEYS = {"HHS_OEAPI_ISSUER", "HHS_OEAPI_PROJECT_ID", "HHS_OEAPI_JWKS_URL", "HHS_OEAPI_CA_BUNDLE"}


def oeapi_router() -> dict[str, Any]:
    """Return the hhs-oeapi router."""
    return routing("hhs-oeapi.yml")["routers"]["hhs-oeapi"]


def test_oeapi_router_has_no_middlewares() -> None:
    """The API validates the JWT itself, so no forwardAuth runs before it."""
    router = oeapi_router()
    assert "middlewares" not in router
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
    """The HHs overlay mounts the routing file into Traefik."""
    assert ROUTING_MOUNT in hhs_services()["traefik"]["volumes"]


def test_api_gets_jwt_settings() -> None:
    """The API gets the four JWT settings and the mkcert root CA."""
    api = hhs_services()["api"]
    assert set(api["environment"]) >= JWT_KEYS
    assert CA_MOUNT in api["volumes"]


def test_docker_tls_copies_the_ca() -> None:
    """The docker-tls recipe copies the mkcert root CA next to the certificates."""
    recipe = re.search(r"^docker-tls:\n((?:\t.*\n)+)", JUSTFILE.read_text(), re.MULTILINE)
    assert recipe is not None
    assert 'cp "$(mkcert -CAROOT)/rootCA.pem" deploy/docker/certs/mkcert-root-ca.pem' in recipe.group(1)
