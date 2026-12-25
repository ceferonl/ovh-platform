# SPDX-License-Identifier: MPL-2.0
"""Check the pure parts of scripts/gravitee_setup.py, offline."""

import importlib.util
import itertools
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "gravitee_setup.py"
JWKS_URL = "https://auth.srdp.localhost/oauth/v2/keys"
GATEWAY_URL = "https://gateway.srdp.localhost/oeapi"
UPSTREAM = "http://api:8000"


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
    config = gs.jwt_plan(JWKS_URL, None)["security"]["configuration"]
    assert config["clientIdClaim"] == "client_id"
    assert config["resolverParameter"] == JWKS_URL
    assert config["propagateAuthHeader"] is True


def test_plan_limits_the_rate() -> None:
    """Each subscription gets 60 calls per minute."""
    rate = _policies(gs.jwt_plan(JWKS_URL, None))["rate-limit"]["rate"]
    assert (rate["limit"], rate["periodTime"], rate["periodTimeUnit"]) == (60, 1, "MINUTES")


def test_plan_passes_only_oeapi_paths() -> None:
    """The gateway refuses the platform paths of the app, which have no own authorization."""
    whitelist = _policies(gs.jwt_plan(JWKS_URL, None))["resource-filtering"]["whitelist"]
    patterns = {rule["pattern"] for rule in whitelist}
    assert patterns == {"/persons", "/persons/**", "/organisations", "/organisations/**"}


def test_path_filter_runs_before_rate_limit() -> None:
    """A refused path does not count against the rate limit."""
    (flow,) = gs.jwt_plan(JWKS_URL, None)["flows"]
    assert [step["policy"] for step in flow["request"]] == ["resource-filtering", "rate-limit"]


def test_page_carries_the_spec_as_json() -> None:
    """The SWAGGER page holds the filtered spec and is public."""
    spec = gs.oeapi_spec(ROUTER_SPEC, GATEWAY_URL)
    page = gs.swagger_page(spec, "OEAPI")
    assert (page["type"], page["visibility"]) == ("SWAGGER", "PUBLIC")
    assert json.loads(page["content"]) == spec


def test_publish_body_drops_read_only_fields() -> None:
    """The update body has no read-only field and publishes the API."""
    api = {"id": "x", "name": "OEAPI", "state": "STOPPED", "deploymentState": "NEED_REDEPLOY", "visibility": "PRIVATE"}
    assert gs.publish_body(api, gs.V1) == {
        "name": "OEAPI",
        "visibility": "PUBLIC",
        "lifecycleState": "PUBLISHED",
        "apiVersion": "1",
        "description": gs.V1.description,
    }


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
    (group,) = gs.api_definition(gs.V1, UPSTREAM)["endpointGroups"]
    (endpoint,) = group["endpoints"]
    assert group["name"] != endpoint["name"]
    assert endpoint["configuration"]["target"] == "http://api:8000"


def test_v1_keeps_the_old_route() -> None:
    """Version 1 proxies /oeapi to the router with the old JWT and filter steps."""
    api = gs.api_definition(gs.V1, UPSTREAM)
    plan = gs.jwt_plan(JWKS_URL, gs.V1.retirement)
    assert api["listeners"] == V1_LISTENERS
    assert api["endpointGroups"] == V1_ENDPOINT_GROUPS
    assert plan["security"] == V1_SECURITY
    assert plan["flows"][0]["request"] == V1_REQUEST_STEPS


def test_versions_have_own_paths() -> None:
    """Each version listens on its own context path, both on the one router."""
    paths = [gs.api_definition(v, UPSTREAM)["listeners"][0]["paths"] for v in gs.VERSIONS]
    assert paths == [[{"path": "/oeapi"}], [{"path": "/v2/oeapi"}]]
    targets = {
        gs.api_definition(v, UPSTREAM)["endpointGroups"][0]["endpoints"][0]["configuration"]["target"]
        for v in gs.VERSIONS
    }
    assert targets == {"http://api:8000"}


def test_versions_share_jwt_and_limit() -> None:
    """Both versions have the same JWT check, path filter and rate limit."""
    v1, v2 = (gs.jwt_plan(JWKS_URL, v.retirement) for v in gs.VERSIONS)
    assert v1["security"] == v2["security"]
    assert v1["flows"][0]["request"] == v2["flows"][0]["request"]


def test_v1_sends_deprecation_and_sunset() -> None:
    """The old version announces its retirement with dated headers."""
    (flow,) = gs.jwt_plan(JWKS_URL, gs.V1.retirement)["flows"]
    (step,) = flow["response"]
    assert step["policy"] == "transform-headers"
    assert step["configuration"]["addHeaders"] == [
        {"name": "Deprecation", "value": "@1797897600"},
        {"name": "Sunset", "value": "Wed, 30 Jun 2027 23:59:59 GMT"},
    ]


def test_v2_plan_has_no_deprecation() -> None:
    """The new version adds no response header."""
    (flow,) = gs.jwt_plan(JWKS_URL, gs.V2.retirement)["flows"]
    assert flow["response"] == []


def test_version_spec_points_at_its_path() -> None:
    """Each portal page has its own server URL and version."""
    spec = gs.version_spec(ROUTER_SPEC, gs.V2, "srdp.localhost")
    assert spec["servers"] == [{"url": "https://gateway.srdp.localhost/v2/oeapi"}]
    assert spec["info"]["version"] == "2"


def test_v1_spec_marks_operations_deprecated() -> None:
    """Swagger UI shows every operation of version 1 as deprecated, none of version 2."""
    v1 = gs.version_spec(ROUTER_SPEC, gs.V1, "srdp.localhost")
    v2 = gs.version_spec(ROUTER_SPEC, gs.V2, "srdp.localhost")
    assert all(op["deprecated"] for item in v1["paths"].values() for op in item.values())
    assert not any("deprecated" in op for item in v2["paths"].values() for op in item.values())


def test_version_spec_keeps_its_input() -> None:
    """Building a spec leaves the router document unchanged."""
    before = json.dumps(ROUTER_SPEC)
    gs.version_spec(ROUTER_SPEC, gs.V1, "srdp.localhost")
    assert json.dumps(ROUTER_SPEC) == before


def test_versions_have_own_pages() -> None:
    """The portal holds one page per version, under a unique name."""
    names = [gs.swagger_page({}, v.page_name)["name"] for v in gs.VERSIONS]
    assert names == ["OEAPI", "OEAPI v2"]


def test_republish_sets_the_version() -> None:
    """A stack with the old apiVersion 6.0 gets the version of V1."""
    api = {"id": "x", "name": "OEAPI", "apiVersion": "6.0", "visibility": "PUBLIC"}
    body = gs.publish_body(api, gs.V1)
    assert (body["apiVersion"], body["description"]) == ("1", gs.V1.description)


def test_old_version_needs_publish() -> None:
    """A published API with apiVersion 6.0 still needs the PUT."""
    api = {"lifecycleState": "PUBLISHED", "visibility": "PUBLIC", "apiVersion": "6.0", "description": gs.V1.description}
    assert gs.needs_publish(api, gs.V1)
    assert not gs.needs_publish({**api, "apiVersion": "1"}, gs.V1)


def test_portal_access_url_is_the_gateway() -> None:
    """General information shows the gateway of the stack domain as Access URL."""
    portal = gs.portal_settings("stack.example")["portal"]
    assert portal["entrypoint"] == "https://gateway.stack.example"


def test_portal_catalog_opens_all_apis() -> None:
    """Without category mode the portal sends Explore APIs to the list of all APIs."""
    portal = gs.portal_settings("stack.example")["portal"]
    assert portal["apis"]["categoryMode"] == {"enabled": False}


def test_portal_keeps_registration_off() -> None:
    """Nobody can create an account in the portal."""
    portal = gs.portal_settings("stack.example")["portal"]
    assert portal["userCreation"] == {"enabled": False}


def test_rerun_posts_the_same_settings() -> None:
    """A second run of configure_portal sends the same body to the same path."""
    calls: list[tuple[str, str, dict | None]] = []

    class Recorder:
        def call(self, method: str, path: str, body: dict | None = None) -> dict:
            calls.append((method, path, body))
            return {}

    gs.configure_portal(Recorder(), "stack.example")
    gs.configure_portal(Recorder(), "stack.example")
    assert calls[0] == calls[1]
    assert calls[0][:2] == ("POST", f"{gs.MGMT_V1}/settings")


class FakeGravitee:
    """Records the calls of ensure_subscription and answers like the management API."""

    def __init__(self) -> None:
        """Start with no applications and no subscriptions."""
        self.apps: dict[str, str] = {}
        self.subscriptions: list[tuple[str, str, str]] = []
        self.calls: list[tuple[str, str]] = []
        self._ids = itertools.count(1)

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        """Answer an application or subscription call."""
        self.calls.append((method, path))
        if method == "GET" and path.endswith("/apis?perPage=1"):
            return {}
        if "/applications" in path:
            return self._applications(method, path, body)
        if method == "GET" and "/subscriptions" in path:
            app_id = path.split("applicationIds=")[1].split("&", maxsplit=1)[0]
            return {"data": [s for s in self.subscriptions if s[0] == app_id]}
        if method == "POST" and path.endswith("/subscriptions"):
            assert body is not None
            self.subscriptions.append((body["applicationId"], body["planId"], path))
            return {}
        raise AssertionError((method, path))

    def _applications(self, method: str, path: str, body: dict | None) -> dict:
        """Answer an application call."""
        if method == "GET" and "/applications/_paged" in path:
            if "query=" not in path:
                return {"data": [{"id": app_id, "name": name} for name, app_id in self.apps.items()]}
            name = path.split("query=")[1].split("&", maxsplit=1)[0]
            return {"data": [{"id": self.apps[name], "name": name}] if name in self.apps else []}
        if method == "POST" and path.endswith("/applications"):
            assert body is not None
            self.apps[body["name"]] = f"app-{next(self._ids)}"
            return {"id": self.apps[body["name"]]}
        if method == "DELETE" and "/applications/" in path:
            app_id = path.rsplit("/", maxsplit=1)[1]
            self.apps = {name: other for name, other in self.apps.items() if other != app_id}
            self.subscriptions = [s for s in self.subscriptions if s[0] != app_id]
            return {}
        raise AssertionError((method, path))


def test_every_consumer_is_subscribed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run subscribes demo-client and uc3-camel to every version and removes a renamed application."""
    fake = FakeGravitee()
    fake.apps = {"old-demo-client": "a1"}
    monkeypatch.setattr(gs, "Gravitee", lambda *_args: fake)
    monkeypatch.setattr(gs, "retry", lambda action, _what: action())
    monkeypatch.setattr(gs, "fetch_spec", lambda _url: ROUTER_SPEC)
    monkeypatch.setattr(gs, "ensure_api", lambda _client, version, _upstream: f"api-{version.name}")
    monkeypatch.setattr(gs, "ensure_plan", lambda _client, api_id, _plan: f"plan-{api_id}")
    monkeypatch.setattr(gs, "ensure_page", lambda *_args: None)
    monkeypatch.setattr(gs, "ensure_published", lambda *_args: None)
    monkeypatch.setattr(gs, "configure_portal", lambda *_args: None)
    settings = gs.Settings(
        management_url="http://m",
        admin_password="x",  # noqa: S106
        spec_url="http://s",
        domain="srdp.localhost",
        upstream=UPSTREAM,
    )

    gs.run(settings)

    assert set(gs.CONSUMER_CLIENT_IDS) == {"demo-client", "uc3-camel"}
    assert set(fake.apps) == {"demo-client", "uc3-camel"}
    assert len(fake.subscriptions) == 2 * len(gs.VERSIONS)
    delete = fake.calls.index(("DELETE", f"{gs.MGMT_V1}/applications/a1"))
    last_post = max(i for i, (m, path) in enumerate(fake.calls) if m == "POST" and path.endswith("/subscriptions"))
    assert delete > last_post


def test_renamed_applications_are_removed() -> None:
    """Only an application with a prefix before a consumer name goes away."""
    fake = FakeGravitee()
    fake.apps = {"old-demo-client": "a1", "old-uc3-camel": "a2", "demo-client": "a3", "Default application": "a4"}
    gs.remove_renamed_applications(fake, gs.CONSUMER_CLIENT_IDS)
    assert set(fake.apps) == {"demo-client", "Default application"}


def test_no_renamed_application_deletes_nothing() -> None:
    """A rerun after the rename sends no DELETE."""
    fake = FakeGravitee()
    fake.apps = {"demo-client": "a1", "uc3-camel": "a2"}
    gs.remove_renamed_applications(fake, gs.CONSUMER_CLIENT_IDS)
    assert set(fake.apps) == {"demo-client", "uc3-camel"}
    assert not [method for method, _ in fake.calls if method == "DELETE"]


def _settings_from_env(monkeypatch: pytest.MonkeyPatch, **env: str) -> "gs.Settings":
    """Return the settings that main reads from an environment with only these upstream variables."""
    for name in ("GRAVITEE_UPSTREAM", "OEAPI_SPEC_URL"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {"GRAVITEE_ADMIN_PASSWORD": "synthetic", "SRDP_DOMAIN": "srdp.localhost", **env}.items():
        monkeypatch.setenv(name, value)
    seen: list[gs.Settings] = []
    monkeypatch.setattr(gs, "run", seen.append)
    assert gs.main() == 0
    return seen[0]


def test_upstream_defaults_to_compose_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without GRAVITEE_UPSTREAM the target and the document come from the Compose API."""
    settings = _settings_from_env(monkeypatch)
    assert settings.upstream == "http://api:8000"
    assert settings.spec_url == "http://api:8000/openapi.json"


def test_upstream_from_env_sets_target_and_spec(monkeypatch: pytest.MonkeyPatch) -> None:
    """GRAVITEE_UPSTREAM sets the endpoint of a new API and the default document URL."""
    settings = _settings_from_env(monkeypatch, GRAVITEE_UPSTREAM="https://api.dev.example")
    assert settings.spec_url == "https://api.dev.example/openapi.json"
    created: list[dict] = []

    class Recorder:
        def call(self, method: str, _path: str, body: dict | None = None) -> dict:
            if method == "GET":
                return {"data": []}
            assert body is not None
            created.append(body)
            return {"id": "api-1"}

    gs.ensure_api(Recorder(), gs.V1, settings.upstream)
    (endpoint,) = created[0]["endpointGroups"][0]["endpoints"]
    assert endpoint["configuration"]["target"] == "https://api.dev.example"


def test_spec_url_overrides_upstream(monkeypatch: pytest.MonkeyPatch) -> None:
    """OEAPI_SPEC_URL wins over the URL that follows from GRAVITEE_UPSTREAM."""
    settings = _settings_from_env(monkeypatch, GRAVITEE_UPSTREAM="https://api.dev.example", OEAPI_SPEC_URL="file:///x")
    assert settings.spec_url == "file:///x"
    assert settings.upstream == "https://api.dev.example"


def test_fetch_spec_reads_file_url(tmp_path: Path) -> None:
    """A file URL, such as the document baked into the image, returns the document."""
    document = tmp_path / "openapi.json"
    document.write_text(json.dumps(ROUTER_SPEC))
    assert gs.fetch_spec(document.as_uri()) == ROUTER_SPEC
