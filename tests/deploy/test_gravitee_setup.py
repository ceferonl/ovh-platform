# SPDX-License-Identifier: MPL-2.0
"""Check the pure parts of scripts/gravitee_setup.py, offline."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "gravitee_setup.py"
JWKS_URL = "https://auth.srdp.localhost/oauth/v2/keys"
GATEWAY_URL = "https://gateway.srdp.localhost/oeapi"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gravitee_setup", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["gravitee_setup"] = module
    spec.loader.exec_module(module)
    return module


gs = _load()

ROUTER_SPEC = {
    "openapi": "3.1.0",
    "info": {"title": "SRDP API", "version": "0.1.0"},
    "paths": {
        "/health": {"get": {}},
        "/catalog/tables": {"get": {}},
        "/persons": {"get": {}},
        "/persons/{person_id}": {"get": {}},
        "/organisations": {"get": {}},
        "/organisations/{organisation_id}": {"get": {}},
    },
    "components": {"schemas": {"Person": {"type": "object"}}},
}

V1_LISTENERS = [{"type": "HTTP", "paths": [{"path": "/oeapi"}], "entrypoints": [{"type": "http-proxy"}]}]
V1_ENDPOINT_GROUPS = [
    {
        "name": "default",
        "type": "http-proxy",
        "endpoints": [{"name": "router", "type": "http-proxy", "configuration": {"target": "http://api:8000"}}],
    }
]
V1_SECURITY = {
    "type": "JWT",
    "configuration": {
        "signature": "RSA_RS256",
        "publicKeyResolver": "JWKS_URL",
        "resolverParameter": JWKS_URL,
        "clientIdClaim": "client_id",
        "propagateAuthHeader": True,
    },
}
V1_REQUEST_STEPS = [
    {
        "name": "OEAPI paths only",
        "enabled": True,
        "policy": "resource-filtering",
        "configuration": {
            "whitelist": [
                {"pattern": "/persons", "methods": ["GET"]},
                {"pattern": "/persons/**", "methods": ["GET"]},
                {"pattern": "/organisations", "methods": ["GET"]},
                {"pattern": "/organisations/**", "methods": ["GET"]},
            ],
            "blacklist": [],
        },
    },
    {
        "name": "Rate limit",
        "enabled": True,
        "policy": "rate-limit",
        "configuration": {"rate": {"limit": 60, "periodTime": 1, "periodTimeUnit": "MINUTES"}},
    },
]


def _policies(plan: dict) -> dict[str, dict]:
    return {step["policy"]: step["configuration"] for flow in plan["flows"] for step in flow["request"]}


def test_spec_keeps_only_oeapi_paths() -> None:
    """The portal shows the OEAPI paths and none of the platform paths."""
    spec = gs.oeapi_spec(ROUTER_SPEC, GATEWAY_URL)
    assert set(spec["paths"]) == {
        "/persons",
        "/persons/{person_id}",
        "/organisations",
        "/organisations/{organisation_id}",
    }
    assert spec["components"] == ROUTER_SPEC["components"]


def test_spec_points_at_the_gateway() -> None:
    """Try-it calls in the portal go through the gateway."""
    assert gs.oeapi_spec(ROUTER_SPEC, GATEWAY_URL)["servers"] == [{"url": GATEWAY_URL}]


def test_spec_without_oeapi_paths_fails() -> None:
    """A router without OEAPI paths stops the setup with the prefixes in the message."""
    with pytest.raises(ValueError, match="/persons"):
        gs.oeapi_spec({"paths": {"/health": {}}}, GATEWAY_URL)


def test_plan_reads_client_id_claim() -> None:
    """A Zitadel token has no azp and its aud is the project ID."""
    config = gs.jwt_plan(JWKS_URL)["security"]["configuration"]
    assert config["clientIdClaim"] == "client_id"
    assert config["resolverParameter"] == JWKS_URL
    assert config["propagateAuthHeader"] is True


def test_plan_limits_the_rate() -> None:
    """Each subscription gets 60 calls per minute."""
    rate = _policies(gs.jwt_plan(JWKS_URL))["rate-limit"]["rate"]
    assert (rate["limit"], rate["periodTime"], rate["periodTimeUnit"]) == (60, 1, "MINUTES")


def test_plan_passes_only_oeapi_paths() -> None:
    """The gateway refuses the platform paths of the app, which have no own authorization."""
    whitelist = _policies(gs.jwt_plan(JWKS_URL))["resource-filtering"]["whitelist"]
    patterns = {rule["pattern"] for rule in whitelist}
    assert patterns == {"/persons", "/persons/**", "/organisations", "/organisations/**"}


def test_path_filter_runs_before_rate_limit() -> None:
    """A refused path does not count against the rate limit."""
    (flow,) = gs.jwt_plan(JWKS_URL)["flows"]
    assert [step["policy"] for step in flow["request"]] == ["resource-filtering", "rate-limit"]


def test_page_carries_the_spec_as_json() -> None:
    """The SWAGGER page holds the filtered spec and is public."""
    spec = gs.oeapi_spec(ROUTER_SPEC, GATEWAY_URL)
    page = gs.swagger_page(spec)
    assert (page["type"], page["visibility"]) == ("SWAGGER", "PUBLIC")
    assert json.loads(page["content"]) == spec


def test_publish_body_drops_read_only_fields() -> None:
    """The update body has no read-only field and publishes the API."""
    api = {"id": "x", "name": "OEAPI", "state": "STOPPED", "deploymentState": "NEED_REDEPLOY", "visibility": "PRIVATE"}
    assert gs.publish_body(api) == {"name": "OEAPI", "visibility": "PUBLIC", "lifecycleState": "PUBLISHED"}


def test_retry_returns_after_failures() -> None:
    """The setup waits for a service that answers late."""
    answers = iter([OSError("refused"), OSError("refused"), "ready"])
    sleeps: list[float] = []

    def probe() -> str:
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert gs.retry(probe, "test", sleep=sleeps.append) == "ready"
    assert len(sleeps) == 2


def test_retry_gives_up_after_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """A service that never answers stops the setup with a TimeoutError."""
    monkeypatch.setattr(gs, "READY_TIMEOUT_SECONDS", -1)

    def probe() -> str:
        msg = "refused"
        raise OSError(msg)

    with pytest.raises(TimeoutError, match="router"):
        gs.retry(probe, "The OEAPI router", sleep=lambda _: None)


def test_endpoint_names_are_unique() -> None:
    """Gravitee refuses an endpoint with the name of its group."""
    (group,) = gs.api_definition()["endpointGroups"]
    (endpoint,) = group["endpoints"]
    assert group["name"] != endpoint["name"]
    assert endpoint["configuration"]["target"] == "http://api:8000"


def test_v1_keeps_the_old_route() -> None:
    """Version 1 proxies /oeapi to the router with the old JWT and filter steps."""
    api = gs.api_definition()
    plan = gs.jwt_plan(JWKS_URL)
    assert api["listeners"] == V1_LISTENERS
    assert api["endpointGroups"] == V1_ENDPOINT_GROUPS
    assert plan["security"] == V1_SECURITY
    assert plan["flows"][0]["request"] == V1_REQUEST_STEPS
