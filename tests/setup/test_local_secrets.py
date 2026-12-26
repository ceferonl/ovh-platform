"""Tests for the generated credentials of the local stacks."""

import base64
import itertools
import json
import logging
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from srdp.setup import local_secrets
from srdp.setup.local_secrets import (
    LocalSecret,
    fill_env,
    load_secrets,
    make_values,
    secret_manifest,
    without_scope,
    write_env,
)

SECRETS = without_scope(load_secrets())
JWT_SPECS = tuple(s for s in load_secrets() if s.secret == "srdp-openmetadata-jwt")  # noqa: S105  # a Secret name, not a password

DOCKER = Path(__file__).resolve().parents[2] / "deploy" / "docker"
EXAMPLE = DOCKER / ".env.example"


def _env(text: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line and not line.startswith("#"))


def test_compose_reads_only_listed_credentials() -> None:
    """Every password, secret, token or key that Compose reads is in deploy/secrets.toml."""
    text = (DOCKER / "docker-compose.yml").read_text()
    names = set(re.findall(r"\$\{([A-Z0-9_]*(?:PASSWORD|SECRET|TOKEN|MASTERKEY|KEY_ID))\b", text))
    assert names <= {s.env for s in SECRETS}, names - {s.env for s in SECRETS}


@pytest.mark.parametrize("fmt", ["alnum", "alnum:0", "hex:x", "base64:32", "placeholder:3"])
def test_unknown_format_is_refused(tmp_path: Path, fmt: str) -> None:
    """A typo in a format stops the run before anything is generated."""
    path = tmp_path / "secrets.toml"
    path.write_text(f'[[secret]]\nsecret = "s"\nkey = "k"\nformat = "{fmt}"\n')

    with pytest.raises(ValueError, match="Unknown format"):
        load_secrets(path)


def test_duplicate_variable_is_refused(tmp_path: Path) -> None:
    """Two entries for one variable would overwrite each other."""
    entry = '[[secret]]\nsecret = "{name}"\nkey = "{key}"\nformat = "hex:8"\n'
    path = tmp_path / "secrets.toml"
    path.write_text(entry.format(name="srdp-a-b", key="c") + entry.format(name="srdp-a", key="b-c"))

    with pytest.raises(ValueError, match="twice"):
        load_secrets(path)


def test_variable_follows_secret_and_key() -> None:
    """The .env name is the Secret without srdp- plus the key, so both targets use one name."""
    assert LocalSecret("srdp-ducklake-s3-writer", "key-id", "hex:8").env == "DUCKLAKE_S3_WRITER_KEY_ID"


def test_placeholder_names_its_variable() -> None:
    """A placeholder says which value the user still has to set."""
    spec = LocalSecret("srdp-oauth2-proxy", "client-id", "placeholder")
    assert spec.make() == "CHANGE_ME_OAUTH2_PROXY_CLIENT_ID"


def test_example_lists_every_credential() -> None:
    """Every generated variable has its line in .env.example, so Compose and the docs know it."""
    names = set(_env(EXAMPLE.read_text()))
    assert {s.env for s in SECRETS} <= names


def test_empty_values_are_filled() -> None:
    """A new .env from the example gets a value for every credential."""
    env = _env(fill_env(EXAMPLE.read_text(), SECRETS)[0])
    for spec in SECRETS:
        assert env[spec.env].split("#")[0].strip(), spec.env


def test_set_values_stay() -> None:
    """A value the user set, or a placeholder, is never replaced."""
    text = "POSTGRES_PASSWORD=mine\nOAUTH2_PROXY_CLIENT_ID=CHANGE_ME_OAUTH2_PROXY_CLIENT_ID # comment\n"
    env = _env(fill_env(text, SECRETS)[0])
    assert env["POSTGRES_PASSWORD"] == "mine"  # noqa: S105  # throwaway test value
    assert env["OAUTH2_PROXY_CLIENT_ID"].startswith("CHANGE_ME_OAUTH2_PROXY_CLIENT_ID")


def test_other_empty_values_stay_empty() -> None:
    """Only credentials are generated, so ACME_EMAIL stays for the user to fill."""
    env = _env(fill_env("ACME_EMAIL=\n", SECRETS)[0])
    assert env["ACME_EMAIL"] == ""


def test_missing_credentials_are_appended() -> None:
    """An older .env without the catalog roles gets them added."""
    new, filled = fill_env("POSTGRES_PASSWORD=mine\n", SECRETS)
    assert "DUCKLAKE_PG_READER_PASSWORD" in filled
    assert _env(new)["DUCKLAKE_PG_READER_PASSWORD"]


def test_values_have_the_formats_the_services_need() -> None:
    """Zitadel, Garage and Gravitee need values in a fixed format."""
    values = {s.env: s.make() for s in SECRETS}
    assert len(values["ZITADEL_MASTERKEY"]) == 32
    assert len(values["OAUTH2_PROXY_COOKIE_SECRET"]) == 32
    assert len(values["GRAVITEE_PROPERTIES_ENCRYPTION_SECRET"].encode()) == 32
    assert re.fullmatch(r"GK[0-9a-f]{24}", values["DUCKLAKE_S3_WRITER_KEY_ID"])
    assert re.fullmatch(r"[0-9a-f]{64}", values["GARAGE_RPC_SECRET"])
    admin = values["ZITADEL_ADMIN_PASSWORD"]
    for pattern in ("[A-Z]", "[a-z]", "[0-9]", "[^A-Za-z0-9]"):
        assert re.search(pattern, admin), pattern


def test_values_differ_per_run() -> None:
    """Two stacks never share a generated password."""
    assert SECRETS[0].make() != SECRETS[0].make()


def test_new_env_file_is_private(tmp_path: Path) -> None:
    """The new .env is readable by its owner only."""
    env = tmp_path / ".env"

    write_env(env, EXAMPLE, SECRETS)

    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert _env(env.read_text())["POSTGRES_PASSWORD"]


def test_complete_env_file_is_made_private(tmp_path: Path) -> None:
    """A complete .env that was copied by hand is readable by its owner only after a run."""
    env = tmp_path / ".env"
    write_env(env, EXAMPLE, SECRETS)
    env.chmod(0o644)

    write_env(env, EXAMPLE, SECRETS)

    assert stat.S_IMODE(env.stat().st_mode) == 0o600


def test_complete_env_file_is_left_alone(tmp_path: Path) -> None:
    """A second run changes nothing."""
    env = tmp_path / ".env"
    write_env(env, EXAMPLE, SECRETS)
    before = env.read_text()

    write_env(env, EXAMPLE, SECRETS)

    assert env.read_text() == before


def _b64(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


def test_new_secret_is_marked_keep() -> None:
    """Helm must not delete a Secret that an older chart rendered."""
    manifest = secret_manifest("srdp-marquez", "srdp", None, {"db-password": "pw"})

    assert manifest is not None
    assert manifest["metadata"]["annotations"] == {"helm.sh/resource-policy": "keep"}
    assert manifest["data"] == {"db-password": _b64("pw")}


def test_existing_values_are_kept() -> None:
    """An older Secret keeps its values and only gets the keys it lacks."""
    existing = {"metadata": {"annotations": {}}, "data": {"masterkey": _b64("old")}}

    manifest = secret_manifest("srdp-zitadel", "srdp", existing, {"db-password": "new"})

    assert manifest is not None
    assert manifest["data"] == {"masterkey": _b64("old"), "db-password": _b64("new")}


def test_complete_kept_secret_is_skipped() -> None:
    """Nothing is applied when every key is there and the Secret is marked keep."""
    existing = {"metadata": {"annotations": {"helm.sh/resource-policy": "keep"}}, "data": {"x": _b64("y")}}

    assert secret_manifest("srdp-marquez", "srdp", existing, {}) is None


def test_kind_run_generates_only_missing_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """A second deploy reads every Secret back and applies nothing."""
    store: dict[str, dict] = {}
    monkeypatch.setattr(local_secrets, "_read_secret", lambda _ns, name: store.get(name))
    monkeypatch.setattr(local_secrets, "_apply", lambda m: store.__setitem__(m["metadata"]["name"], m))

    local_secrets.ensure_kind_secrets("srdp", SECRETS)
    first = {name: dict(m["data"]) for name, m in store.items()}
    monkeypatch.setattr(local_secrets, "_apply", lambda _m: pytest.fail("applied again"))
    local_secrets.ensure_kind_secrets("srdp", SECRETS)

    assert {(name, key) for name, data in first.items() for key in data} == {(s.secret, s.key) for s in SECRETS}


def test_secrets_are_applied_server_side(monkeypatch: pytest.MonkeyPatch) -> None:
    """A client-side apply would copy every value into the last-applied annotation."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(local_secrets, "_kubectl", lambda *a, **_k: calls.append(a) or _Done())

    local_secrets._apply({"kind": "Secret"})

    assert "--server-side" in calls[0]


class _Done:
    returncode = 0
    stderr = ""


def test_export_prefix_keeps_the_value() -> None:
    """Compose reads "export NAME=value", so that value stays and is not added twice."""
    new, filled = fill_env("export POSTGRES_PASSWORD=mine\nexport MARQUEZ_DB_PASSWORD=\n", SECRETS)
    assert "POSTGRES_PASSWORD" not in filled
    assert "\nPOSTGRES_PASSWORD=" not in new
    assert re.search(r"^export MARQUEZ_DB_PASSWORD=\S+$", new, re.MULTILINE)


def test_export_with_more_spaces_keeps_the_value() -> None:
    """Compose accepts any whitespace after "export", so that value stays."""
    new, filled = fill_env("export  POSTGRES_PASSWORD=mine\n", SECRETS)
    assert "POSTGRES_PASSWORD" not in filled
    assert new.count("POSTGRES_PASSWORD") == 1


def test_only_the_last_duplicate_counts() -> None:
    """Compose uses the last line of a name, so an empty earlier line stays and a set last line wins."""
    new, filled = fill_env(
        "POSTGRES_PASSWORD=\nPOSTGRES_PASSWORD=mine\nMARQUEZ_DB_PASSWORD=x\nMARQUEZ_DB_PASSWORD=\n", SECRETS
    )
    assert "POSTGRES_PASSWORD" not in filled
    assert new.startswith("POSTGRES_PASSWORD=\nPOSTGRES_PASSWORD=mine\nMARQUEZ_DB_PASSWORD=x\nMARQUEZ_DB_PASSWORD=")
    assert filled.count("MARQUEZ_DB_PASSWORD") == 1
    assert _env(new)["MARQUEZ_DB_PASSWORD"]


@pytest.mark.parametrize("empty", ['""', "''"])
def test_quoted_empty_value_is_filled(empty: str) -> None:
    """Compose reads a quoted empty value as empty, so it gets a generated value."""
    env = _env(fill_env(f"POSTGRES_PASSWORD={empty}\n", SECRETS)[0])
    assert env["POSTGRES_PASSWORD"] not in {"", '""', "''"}


def test_hash_inside_a_value_counts_as_set() -> None:
    """Compose keeps a "#" that follows no space, so such a value is not empty."""
    env = _env(fill_env("POSTGRES_PASSWORD=#abc\nMARQUEZ_DB_PASSWORD= # empty\n", SECRETS)[0])
    assert env["POSTGRES_PASSWORD"] == "#abc"  # noqa: S105  # throwaway test value
    assert env["MARQUEZ_DB_PASSWORD"]


class FakeZitadel:
    """Answers the management API calls of ``provision_oidc`` from an in-memory project and app."""

    def __init__(  # noqa: D107
        self, *, app: bool, redirect_uris: tuple[str, ...] = (), access_format: str = "OIDC_TOKEN_TYPE_JWT"
    ) -> None:
        self.app = app
        self.redirect_uris = list(redirect_uris)
        self.access_format = access_format
        self.calls: list[tuple[str, str]] = []

    def __call__(self, method: str, path: str, body: dict | None) -> dict:
        """Record the call and answer it."""
        self.calls.append((method, path))
        if path == "projects/_search":
            return {"result": [{"id": "p1"}]}
        if path == "projects/p1/apps/_search":
            return {"result": [{"id": "a1"}]} if self.app else {}
        if path == "projects/p1/apps/oidc":
            self.app = True
            self.access_format = (body or {})["accessTokenType"]
            return {"appId": "a1", "clientId": "c1", "clientSecret": "new-app-secret"}
        if method == "GET":
            config = {
                "clientId": "c1",
                "redirectUris": self.redirect_uris,
                "accessTokenType": self.access_format,
                "complianceProblems": [],
            }
            return {"app": {"oidcConfig": config}}
        if path.endswith("/oidc_config"):
            self.put = body or {}
            self.redirect_uris = self.put["redirectUris"]
            self.access_format = self.put["accessTokenType"]
            return {}
        if path.endswith("/_generate_client_secret"):
            return {"clientSecret": "regenerated"}
        raise AssertionError(path)


HOSTS = ["srdp.localhost", "api.srdp.localhost"]
CALLBACKS = ["https://api.srdp.localhost/oauth2/callback", "https://srdp.localhost/oauth2/callback"]


def test_new_app_gets_every_callback() -> None:
    """A fresh Zitadel gets the app with a callback per gated host, and oauth2-proxy its first secret."""
    zitadel = FakeZitadel(app=False)

    assert local_secrets.provision_oidc(zitadel, HOSTS, "CHANGE_ME_OAUTH2_PROXY_CLIENT_ID") == ("c1", "new-app-secret")
    assert zitadel.redirect_uris == CALLBACKS
    assert zitadel.access_format == "OIDC_TOKEN_TYPE_JWT"


def test_opaque_tokens_become_jwts() -> None:
    """An app with opaque access tokens and every callback gets JWT access tokens."""
    zitadel = FakeZitadel(app=True, redirect_uris=tuple(CALLBACKS), access_format="OIDC_TOKEN_TYPE_BEARER")

    assert local_secrets.provision_oidc(zitadel, HOSTS, "c1") is None
    assert zitadel.access_format == "OIDC_TOKEN_TYPE_JWT"
    assert zitadel.redirect_uris == CALLBACKS


def test_rerun_changes_nothing() -> None:
    """A second run finds the app and the stored client, and changes neither."""
    zitadel = FakeZitadel(app=True, redirect_uris=tuple(CALLBACKS))

    assert local_secrets.provision_oidc(zitadel, HOSTS, "c1") is None
    assert all(method == "GET" or path.endswith("_search") for method, path in zitadel.calls)


def test_other_client_gets_a_new_secret() -> None:
    """oauth2-proxy with another client ID gets this app's ID and a new secret, and extra URIs stay."""
    zitadel = FakeZitadel(app=True, redirect_uris=("https://own.example/oauth2/callback",))

    assert local_secrets.provision_oidc(zitadel, HOSTS, "CHANGE_ME_OAUTH2_PROXY_CLIENT_ID") == ("c1", "regenerated")
    assert zitadel.redirect_uris == sorted([*CALLBACKS, "https://own.example/oauth2/callback"])


def test_sync_keeps_the_app_settings() -> None:
    """Adding a callback sends the other settings back, so the PUT resets none of them."""
    zitadel = FakeZitadel(app=True)

    local_secrets.provision_oidc(zitadel, HOSTS, "c1")

    assert zitadel.put["accessTokenType"] == "OIDC_TOKEN_TYPE_JWT"
    assert "complianceProblems" not in zitadel.put
    assert "clientId" not in zitadel.put


@pytest.mark.parametrize("secret", [None, "", "CHANGE_ME_OAUTH2_PROXY_CLIENT_SECRET"])
def test_unusable_secret_counts_as_no_client(secret: str | None) -> None:
    """A client ID whose secret is missing or a placeholder gets a new secret from provisioning."""
    assert local_secrets.usable_client_id("c1", secret) is None
    assert local_secrets.usable_client_id("c1", "s3cret") == "c1"


def test_proxy_restart_is_keyed_to_the_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """The same client gives the same pod annotation, so only a new client rolls oauth2-proxy."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(local_secrets, "_kubectl", lambda *a, **_k: calls.append(a) or _Done())

    local_secrets.roll_oauth2_proxy("srdp", "c1", "s1")
    local_secrets.roll_oauth2_proxy("srdp", "c1", "s1")
    local_secrets.roll_oauth2_proxy("srdp", "c1", "s2")

    patches = [json.loads(call[-1]) for call in calls]
    assert patches[0] == patches[1] != patches[2]
    assert all(call[:2] == ("patch", "deployment") for call in calls)


def test_kind_checks_the_secret_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the srdp-oauth2-proxy Secret, kind stops before Zitadel makes a new client secret."""
    monkeypatch.setattr(local_secrets, "_read_secret", lambda _ns, _name: None)
    monkeypatch.setattr(local_secrets, "zitadel_admin", lambda *_a: pytest.fail("Zitadel was called"))

    with pytest.raises(RuntimeError, match="srdp-oauth2-proxy not found"):
        local_secrets.ensure_kind_oidc("srdp", "srdp.localhost")


def test_kind_rerun_retries_the_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    """A rerun with the client already stored still rolls oauth2-proxy, so a failed restart recovers."""
    stored = {"client-id": "c1", "client-secret": "s1"}
    rolled: list[tuple[str, ...]] = []
    monkeypatch.setattr(local_secrets, "_read_secret", lambda _ns, _name: {"data": {}})
    monkeypatch.setattr(local_secrets, "zitadel_admin", lambda *_a: None)
    monkeypatch.setattr(local_secrets, "gated_hosts", lambda _ns: HOSTS)
    monkeypatch.setattr(local_secrets, "secret_value", lambda _ns, _name, key: stored.get(key))
    monkeypatch.setattr(local_secrets, "provision_oidc", lambda *_a: None)
    monkeypatch.setattr(local_secrets, "store_oidc_client", lambda *_a: pytest.fail("stored again"))
    monkeypatch.setattr(local_secrets, "roll_oauth2_proxy", lambda *a: rolled.append(a))

    local_secrets.ensure_kind_oidc("srdp", "srdp.localhost")

    assert rolled == [("srdp", "c1", "s1")]


def test_quoted_client_id_counts_as_set() -> None:
    """Compose strips quotes, so a quoted client ID matches the app and gets no new secret."""
    text = "OAUTH2_PROXY_CLIENT_ID=\"c1\" # from Zitadel\nOAUTH2_PROXY_CLIENT_SECRET=''\n"

    assert local_secrets.env_value(text, "OAUTH2_PROXY_CLIENT_ID") == "c1"
    assert local_secrets.env_value(text, "OAUTH2_PROXY_CLIENT_SECRET") == ""


def test_new_token_on_disk_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stale token is read again on the next try, so the new token of a reset Zitadel is used."""
    tokens = iter(["stale", "fresh"])
    seen: list[str] = []

    def api_for(_url: str, token: str) -> local_secrets.ZitadelApi:
        def call(_method: str, _path: str, _body: dict | None) -> dict:
            seen.append(token)
            if token == "stale":  # noqa: S105  # test value
                msg = "HTTP 401"
                raise RuntimeError(msg)
            return {}

        return call

    monkeypatch.setattr(local_secrets, "_zitadel_api", api_for)
    monkeypatch.setattr(local_secrets.time, "sleep", lambda _s: None)

    local_secrets.zitadel_admin(lambda: next(tokens), "missing", "example.test")

    assert seen == ["stale", "fresh"]


def test_running_zitadel_without_token_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zitadel writes the token during setup, so a healthy Zitadel without it stops the step at once."""
    monkeypatch.setattr(local_secrets, "_zitadel_ready", lambda _url: True)
    monkeypatch.setattr(local_secrets.time, "sleep", lambda _s: pytest.fail("waited"))

    with pytest.raises(RuntimeError, match="start a new stack"):
        local_secrets.zitadel_admin(lambda: None, "admin.pat not found, start a new stack", "example.test")


def test_compose_hosts_come_from_the_routes() -> None:
    """The Compose login gate lists the same hosts as the chart's auth Ingress, without Zitadel's."""
    routes = local_secrets.TRAEFIK_ROUTES.read_text()

    hosts = local_secrets.compose_gated_hosts(routes, "example.test")

    assert "api.example.test" in hosts
    assert "example.test" in hosts
    assert "auth.example.test" not in hosts


def test_set_env_keeps_the_rest() -> None:
    """The client replaces the last line of its name, and every other line stays."""
    text = "A=1\nOAUTH2_PROXY_CLIENT_ID=old\n# note\nOAUTH2_PROXY_CLIENT_ID=older # x\n"

    new = local_secrets.set_env(text, {"OAUTH2_PROXY_CLIENT_ID": "c1", "OAUTH2_PROXY_CLIENT_SECRET": "s1"})

    assert local_secrets.env_value(text, "OAUTH2_PROXY_CLIENT_ID") == "older"
    assert new == "A=1\nOAUTH2_PROXY_CLIENT_ID=old\n# note\nOAUTH2_PROXY_CLIENT_ID=c1\nOAUTH2_PROXY_CLIENT_SECRET=s1\n"


# The searches that always find the one project and app of the fake.
SEARCHES = {"projects/_search": {"result": [{"id": "p1"}]}, "projects/p1/apps/_search": {"result": [{"id": "a1"}]}}


class FakeDemoZitadel:
    """Answers the management and admin API calls of the platform setup from in-memory state."""

    def __init__(self) -> None:  # noqa: D107
        self.project: dict = {"id": "p1", "name": "srdp", "projectRoleCheck": True}
        self.roles: list[str] = []
        self.app: dict = {"clientId": "c1", "redirectUris": ["https://api.example.test/oauth2/callback"]}
        self.users: dict[str, dict] = {}
        self.grants: dict[str, list[str]] = {}
        self.idps: list[str] = []
        self.login_idps: list[str] = []
        self.writes: list[tuple[str, str]] = []
        self.secrets = 0

    def management(self, method: str, path: str, body: dict | None) -> dict:
        """Answer a management API call."""
        if method != "GET" and not path.endswith("_search"):
            self.writes.append((method, path))
        if path in SEARCHES:
            return SEARCHES[path]
        parts = path.split("/")
        answer = (
            self._project(method, parts, body or {})
            if parts[0] == "projects"
            else self._user(method, parts, body or {})
        )
        if answer is None:
            raise AssertionError((method, path))
        return answer

    def _project(self, method: str, parts: list[str], body: dict) -> dict | None:
        """Answer a call on the project, its roles or its app."""
        match method, parts:
            case "GET", ["projects", "p1"]:
                return {"project": self.project}
            case "PUT", ["projects", "p1"]:
                self.project = {"id": "p1", **body}
            case "POST", ["projects", "p1", "roles", "_search"]:
                return {"result": [{"key": key} for key in self.roles]}
            case "POST", ["projects", "p1", "roles"]:
                self.roles.append(body["roleKey"])
            case "GET", ["projects", "p1", "apps", "a1"]:
                return {"app": {"oidcConfig": self.app}}
            case "PUT", ["projects", "p1", "apps", "a1", "oidc_config"]:
                self.app = {"clientId": "c1", **body}
            case _:
                return None
        return {}

    def _user(self, method: str, parts: list[str], body: dict) -> dict | None:
        """Answer a call on the users, their secrets or their grants."""
        match method, parts:
            case "POST", ["users", "_search"]:
                query = body["queries"][0]
                name = query.get("userNameQuery", {}).get("userName") or query["emailQuery"]["emailAddress"]
                return {"result": [{"id": uid} for uid, user in self.users.items() if name in user.values()]}
            case "POST", ["users", "machine"]:
                uid = next(f"u{n}" for n in itertools.count(1) if f"u{n}" not in self.users)
                self.users[uid] = {"userName": body["userName"], "accessTokenType": body["accessTokenType"]}
                return {"userId": uid}
            case "DELETE", ["users", uid]:
                del self.users[uid]
                self.grants.pop(uid, None)
            case "PUT", ["users", uid, "secret"]:
                self.secrets += 1
                return {"clientId": self.users[uid]["userName"], "clientSecret": f"secret{self.secrets}"}
            case "POST", ["users", "grants", "_search"]:
                uid = body["queries"][0]["userIdQuery"]["userId"]
                return {"result": [{"id": f"g-{uid}", "roleKeys": self.grants[uid]}] if uid in self.grants else []}
            case ("POST", ["users", uid, "grants"]) | ("PUT", ["users", uid, "grants", _]):
                self.grants[uid] = body["roleKeys"]
            case _:
                return None
        return {}

    def admin(self, method: str, path: str, body: dict | None) -> dict:
        """Answer an admin API call."""
        body = body or {}
        if not path.endswith("_search"):
            self.writes.append((method, path))
        match method, path:
            case "POST", "idps/templates/_search":
                return {"result": [{"id": idp} for idp in self.idps]}
            case "POST", "idps/azure":
                self.idp_body = body
                self.idps.append("idp1")
                return {"id": "idp1"}
            case "POST", "policies/login/idps/_search":
                return {"result": [{"idpId": idp} for idp in self.login_idps]}
            case "POST", "policies/login/idps":
                self.login_idps.append(body["idpId"])
                return {}
        raise AssertionError((method, path))


ENTRA = "ENTRA_TENANT_ID=t1\nENTRA_CLIENT_ID_ZITADEL=e1\nENTRA_CLIENT_SECRET_ZITADEL=es1\n"


def test_demo_setup_gives_roles_to_the_token() -> None:
    """A fresh project gets role assertion, the role and roles in the access token of oauth2-proxy."""
    zitadel = FakeDemoZitadel()

    setup = local_secrets.provision_demo_accounts(zitadel.management, "", None)

    assert setup.project_id == "p1"
    assert zitadel.project["projectRoleAssertion"] is True
    assert zitadel.project["projectRoleCheck"] is True
    assert zitadel.roles == ["hr-reader"]
    assert zitadel.app["accessTokenRoleAssertion"] is True
    assert zitadel.app["redirectUris"] == ["https://api.example.test/oauth2/callback"]


def test_demo_accounts_get_jwts_and_one_role() -> None:
    """Both service accounts get JWTs and a stored secret, and only the client gets hr-reader."""
    zitadel = FakeDemoZitadel()

    setup = local_secrets.provision_demo_accounts(zitadel.management, "", None)

    assert {u["userName"]: u["accessTokenType"] for u in zitadel.users.values()} == {
        "demo-client": "ACCESS_TOKEN_TYPE_JWT",
        "demo-norole": "ACCESS_TOKEN_TYPE_JWT",
        "uc3-camel": "ACCESS_TOKEN_TYPE_JWT",
    }
    assert zitadel.grants == {"u1": ["hr-reader"], "u3": ["hr-reader"]}
    assert setup.accounts == (
        "CLIENT_ID_WITH_ROLE=demo-client\nCLIENT_SECRET_WITH_ROLE=secret1\n"
        "CLIENT_ID_NO_ROLE=demo-norole\nCLIENT_SECRET_NO_ROLE=secret2\n"
        "CLIENT_ID_UC3=uc3-camel\nCLIENT_SECRET_UC3=secret3\n"
    )


def test_demo_rerun_writes_nothing() -> None:
    """A second run with the stored secrets finds every setting and makes no second role, account or grant."""
    zitadel = FakeDemoZitadel()
    first = local_secrets.provision_demo_accounts(zitadel.management, "", None)
    zitadel.writes.clear()

    second = local_secrets.provision_demo_accounts(zitadel.management, first.accounts, None)

    assert zitadel.writes == []
    assert second.accounts == first.accounts


def test_demo_missing_secret_is_regenerated() -> None:
    """An existing account whose secret is not stored gets a new one, and the other keeps its secret."""
    zitadel = FakeDemoZitadel()
    first = local_secrets.provision_demo_accounts(zitadel.management, "", None)
    stored = local_secrets.set_env(first.accounts, {"CLIENT_SECRET_NO_ROLE": ""})

    second = local_secrets.provision_demo_accounts(zitadel.management, stored, None)

    assert local_secrets.env_value(second.accounts, "CLIENT_SECRET_WITH_ROLE") == "secret1"
    assert local_secrets.env_value(second.accounts, "CLIENT_SECRET_NO_ROLE") == "secret4"


def test_demo_new_account_replaces_stored_secret() -> None:
    """A Zitadel without the accounts, such as after a new database, replaces the stored secrets."""
    zitadel = FakeDemoZitadel()
    stored = "CLIENT_ID_WITH_ROLE=demo-client\nCLIENT_SECRET_WITH_ROLE=old\n"

    setup = local_secrets.provision_demo_accounts(zitadel.management, stored, None)

    assert local_secrets.env_value(setup.accounts, "CLIENT_SECRET_WITH_ROLE") == "secret1"


OLD_ACCOUNTS = (
    "CLIENT_ID_WITH_ROLE=old-demo-client\nCLIENT_SECRET_WITH_ROLE=s-old1\n"
    "CLIENT_ID_NO_ROLE=old-demo-norole\nCLIENT_SECRET_NO_ROLE=s-old2\n"
    "CLIENT_ID_UC3=old-uc3-camel\nCLIENT_SECRET_UC3=s-old3\n"
)


def _zitadel_with_old_accounts() -> FakeDemoZitadel:
    """Return a Zitadel that holds the three accounts under their old names."""
    zitadel = FakeDemoZitadel()
    for number, name in enumerate(("old-demo-client", "old-demo-norole", "old-uc3-camel"), start=1):
        zitadel.users[f"o{number}"] = {"userName": name, "accessTokenType": "ACCESS_TOKEN_TYPE_JWT"}
    return zitadel


def test_renamed_accounts_replace_old_ones() -> None:
    """An upgrade leaves only the new accounts, with new secrets under the same keys."""
    zitadel = _zitadel_with_old_accounts()

    setup = local_secrets.provision_demo_accounts(zitadel.management, OLD_ACCOUNTS, None)

    assert {u["userName"] for u in zitadel.users.values()} == {"demo-client", "demo-norole", "uc3-camel"}
    assert local_secrets.env_value(setup.accounts, "CLIENT_ID_UC3") == "uc3-camel"
    assert "old" not in setup.accounts


def test_rerun_after_rename_writes_nothing() -> None:
    """The run after an upgrade changes nothing."""
    zitadel = _zitadel_with_old_accounts()
    first = local_secrets.provision_demo_accounts(zitadel.management, OLD_ACCOUNTS, None)
    zitadel.writes.clear()

    second = local_secrets.provision_demo_accounts(zitadel.management, first.accounts, None)

    assert zitadel.writes == []
    assert second.accounts == first.accounts


def test_aborted_rename_gets_a_new_secret() -> None:
    """A new account next to a file with the old client gets its own secret."""
    zitadel = FakeDemoZitadel()
    local_secrets.provision_demo_accounts(zitadel.management, "", None)

    setup = local_secrets.provision_demo_accounts(zitadel.management, OLD_ACCOUNTS, None)

    assert local_secrets.env_value(setup.accounts, "CLIENT_ID_WITH_ROLE") == "demo-client"
    assert local_secrets.env_value(setup.accounts, "CLIENT_SECRET_WITH_ROLE") == "secret4"


def test_foreign_account_is_never_removed() -> None:
    """A stored client ID without the name of the account stays in Zitadel."""
    zitadel = FakeDemoZitadel()
    zitadel.users["a1"] = {"userName": "zitadel-admin", "accessTokenType": "x"}
    stored = "CLIENT_ID_WITH_ROLE=zitadel-admin\nCLIENT_SECRET_WITH_ROLE=s\n"

    local_secrets.provision_demo_accounts(zitadel.management, stored, None)

    assert "a1" in zitadel.users


def test_missing_old_account_is_no_error() -> None:
    """A new Zitadel database with an old file gives the new accounts and no DELETE."""
    zitadel = FakeDemoZitadel()

    local_secrets.provision_demo_accounts(zitadel.management, OLD_ACCOUNTS, None)

    assert not [w for w in zitadel.writes if w[0] == "DELETE"]


def test_compose_upgrade_renames_uc3_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A Compose upgrade puts the new UC3 client and its secret in .env."""
    zitadel = _zitadel_with_old_accounts()
    env = tmp_path / "docker" / ".env"
    env.parent.mkdir()
    env.write_text("UC3_CLIENT_ID=old-uc3-camel\nUC3_CLIENT_SECRET=s-old3\n")
    secrets_dir = tmp_path / "config"
    secrets_dir.mkdir()
    accounts = secrets_dir / local_secrets.DEMO_ACCOUNTS_FILE
    accounts.write_text(OLD_ACCOUNTS)
    monkeypatch.setattr(local_secrets, "zitadel_admin", lambda *_args: zitadel.management)

    local_secrets.ensure_compose_demo_accounts(env, "example.test", secrets_dir)

    stored = local_secrets.env_value(accounts.read_text(), "CLIENT_SECRET_UC3")
    assert stored == "secret3"
    assert local_secrets.env_value(env.read_text(), "UC3_CLIENT_ID") == "uc3-camel"
    assert local_secrets.env_value(env.read_text(), "UC3_CLIENT_SECRET") == stored


def test_failed_delete_keeps_accounts_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A refused DELETE of an old account leaves the accounts file for the next run."""
    zitadel = _zitadel_with_old_accounts()

    def refuse_delete(method: str, path: str, body: dict | None) -> dict:
        if method == "DELETE":
            msg = "DELETE refused"
            raise RuntimeError(msg)
        return zitadel.management(method, path, body)

    env = tmp_path / "docker" / ".env"
    env.parent.mkdir()
    env.write_text("")
    accounts = tmp_path / local_secrets.DEMO_ACCOUNTS_FILE
    accounts.write_text(OLD_ACCOUNTS)
    monkeypatch.setattr(local_secrets, "zitadel_admin", lambda *_args: refuse_delete)

    with pytest.raises(RuntimeError, match="DELETE refused"):
        local_secrets.ensure_compose_demo_accounts(env, "example.test", tmp_path)

    assert accounts.read_text() == OLD_ACCOUNTS


def test_demo_entra_user_gets_role_once_known() -> None:
    """The Entra user gets hr-reader once Zitadel knows it, and a user that never signed in is skipped."""
    zitadel = FakeDemoZitadel()
    local_secrets.provision_demo_accounts(zitadel.management, "", "demo-user@tenant.test")
    assert set(zitadel.grants) == {"u1", "u3"}

    zitadel.users["e1"] = {"userName": "demo-user@tenant.test"}
    local_secrets.provision_demo_accounts(zitadel.management, "", "demo-user@tenant.test")

    assert zitadel.grants["e1"] == ["hr-reader"]


def test_demo_grant_without_role_gets_it() -> None:
    """An account with a grant on the project but without hr-reader gets the role added."""
    zitadel = FakeDemoZitadel()
    zitadel.users["u1"] = {"userName": "demo-client", "accessTokenType": "ACCESS_TOKEN_TYPE_JWT"}
    zitadel.grants["u1"] = ["other"]

    local_secrets.provision_demo_accounts(zitadel.management, "", None)

    assert zitadel.grants["u1"] == ["other", "hr-reader"]


def test_entra_idp_is_made_without_auto_creation() -> None:
    """The Microsoft IdP gets the tenant and verified email, no automatic creation, and a place on the login."""
    zitadel = FakeDemoZitadel()

    local_secrets.ensure_entra_idp(zitadel.admin, ENTRA)

    assert zitadel.idp_body["tenant"] == {"tenantId": "t1"}
    assert zitadel.idp_body["clientId"] == "e1"
    assert zitadel.idp_body["emailVerified"] is True
    assert zitadel.idp_body["providerOptions"]["isAutoCreation"] is False
    assert zitadel.login_idps == ["idp1"]


def test_entra_idp_rerun_writes_nothing() -> None:
    """A second run finds the IdP on the login screen and changes nothing."""
    zitadel = FakeDemoZitadel()
    local_secrets.ensure_entra_idp(zitadel.admin, ENTRA)
    zitadel.writes.clear()

    local_secrets.ensure_entra_idp(zitadel.admin, ENTRA)

    assert zitadel.writes == []


class _KindOidc:
    """Fake cluster side of ensure_kind_oidc, with the OIDC client already stored."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.zitadel = FakeDemoZitadel()
        self.admin_calls: list[tuple[str, str]] = []
        self.rolled: list[tuple[str, ...]] = []
        stored = {"client-id": "c1", "client-secret": "s1", "pat": "pat1\n"}
        monkeypatch.setattr(local_secrets, "_read_secret", lambda _ns, _name: {"data": {}})
        monkeypatch.setattr(local_secrets, "zitadel_admin", lambda *_a: self.zitadel.management)
        monkeypatch.setattr(local_secrets, "gated_hosts", lambda _ns: HOSTS)
        monkeypatch.setattr(local_secrets, "secret_value", lambda _ns, _name, key: stored.get(key))
        monkeypatch.setattr(local_secrets, "provision_oidc", lambda *_a: None)
        monkeypatch.setattr(local_secrets, "roll_oauth2_proxy", lambda *a: self.rolled.append(a))
        monkeypatch.setattr(local_secrets, "zitadel_admin_api", self._admin_api)

    def _admin_api(self, domain: str, token: str) -> local_secrets.ZitadelApi:
        self.admin_calls.append((domain, token))
        return self.zitadel.admin


def test_kind_oidc_sets_entra_idp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With entra.secrets in the folder, oidc-kind adds Microsoft once, also when the client already exists."""
    kind = _KindOidc(monkeypatch)
    (tmp_path / "entra.secrets").write_text(ENTRA)

    local_secrets.main(["oidc-kind", "srdp", "example.test", str(tmp_path)])

    assert kind.rolled == [("srdp", "c1", "s1")]
    assert kind.admin_calls == [("example.test", "pat1")]
    assert kind.zitadel.idp_body["name"] == "Microsoft"
    assert kind.zitadel.idp_body["clientSecret"] == "es1"
    assert kind.zitadel.login_idps == ["idp1"]

    kind.zitadel.writes.clear()
    local_secrets.main(["oidc-kind", "srdp", "example.test", str(tmp_path)])
    assert kind.zitadel.writes == []


def test_kind_oidc_reports_missing_entra_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Without entra.secrets, oidc-kind succeeds and says that Zitadel gets no Entra IdP."""
    kind = _KindOidc(monkeypatch)
    caplog.set_level(logging.INFO)

    local_secrets.main(["oidc-kind", "srdp", "example.test", str(tmp_path)])

    assert f"No entra.secrets in {tmp_path}, so Zitadel gets no Entra IdP." in caplog.messages
    assert kind.admin_calls == []
    assert kind.rolled == [("srdp", "c1", "s1")]


def test_kind_oidc_without_folder_skips_entra(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a secrets folder, oidc-kind never calls the admin API."""
    kind = _KindOidc(monkeypatch)

    local_secrets.main(["oidc-kind", "srdp", "example.test"])

    assert kind.admin_calls == []
    assert kind.rolled == [("srdp", "c1", "s1")]


def test_kind_oidc_expands_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A folder that starts with ~ is read from the home folder."""
    kind = _KindOidc(monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "entra.secrets").write_text(ENTRA)

    local_secrets.main(["oidc-kind", "srdp", "example.test", "~"])

    assert kind.zitadel.login_idps == ["idp1"]


@pytest.mark.parametrize("key", ["ENTRA_TENANT_ID", "ENTRA_CLIENT_ID_ZITADEL", "ENTRA_CLIENT_SECRET_ZITADEL"])
@pytest.mark.parametrize("replacement", ["", "{key}=\n"])
def test_entra_idp_names_a_missing_key(key: str, replacement: str) -> None:
    """A missing or empty key stops before any call to Zitadel, and the error holds no value."""
    changed = replacement.format(key=key)
    lines = [changed if line.startswith(f"{key}=") else line for line in ENTRA.splitlines(keepends=True)]
    calls: list[tuple[str, str]] = []

    def admin(method: str, path: str, _body: dict | None = None) -> dict:
        calls.append((method, path))
        return {}

    with pytest.raises(RuntimeError, match=key) as error:
        local_secrets.ensure_entra_idp(admin, "".join(lines))

    assert "es1" not in str(error.value)
    assert calls == []


def test_compose_sets_entra_idp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The Compose step still adds Microsoft, with the token from admin.pat."""
    kind = _KindOidc(monkeypatch)
    env = tmp_path / "deploy" / "docker" / ".env"
    env.parent.mkdir(parents=True)
    env.write_text("A=1\n")
    pat = tmp_path / "deploy" / "zitadel-admin" / "admin.pat"
    pat.parent.mkdir()
    pat.write_text("pat2\n")
    (tmp_path / "entra.secrets").write_text(ENTRA)

    local_secrets.ensure_compose_demo_accounts(env, "example.test", tmp_path)

    assert kind.admin_calls == [("example.test", "pat2")]
    assert kind.zitadel.login_idps == ["idp1"]


def test_compose_demo_accounts_saves_project_and_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The project ID replaces the placeholder in .env, and the secrets file is private."""
    zitadel = FakeDemoZitadel()
    env = tmp_path / "docker" / ".env"
    env.parent.mkdir()
    env.write_text("A=1\nSRDP_PROJECT_ID=placeholder\n")
    secrets_dir = tmp_path / "config"
    secrets_dir.mkdir()
    monkeypatch.setattr(local_secrets, "zitadel_admin", lambda *_args: zitadel.management)

    local_secrets.ensure_compose_demo_accounts(env, "example.test", secrets_dir)

    assert local_secrets.env_value(env.read_text(), "SRDP_PROJECT_ID") == "p1"
    accounts = secrets_dir / "zitadel-service-accounts.secrets"
    assert stat.S_IMODE(accounts.stat().st_mode) == 0o600
    assert local_secrets.env_value(accounts.read_text(), "CLIENT_ID_NO_ROLE") == "demo-norole"


def test_compose_env_gets_uc3_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ensure_compose_demo_accounts writes UC3_CLIENT_ID and UC3_CLIENT_SECRET into .env, and only once."""
    zitadel = FakeDemoZitadel()
    env = tmp_path / "docker" / ".env"
    env.parent.mkdir()
    env.write_text("A=1\n")
    secrets_dir = tmp_path / "config"
    secrets_dir.mkdir()
    monkeypatch.setattr(local_secrets, "zitadel_admin", lambda *_args: zitadel.management)

    local_secrets.ensure_compose_demo_accounts(env, "example.test", secrets_dir)
    first = env.read_text()
    local_secrets.ensure_compose_demo_accounts(env, "example.test", secrets_dir)

    assert local_secrets.env_value(first, "UC3_CLIENT_ID") == "uc3-camel"
    assert local_secrets.env_value(first, "UC3_CLIENT_SECRET") == "secret3"
    assert env.read_text() == first


def test_uc3_env_needs_both_values() -> None:
    """uc3_env raises RuntimeError that names the missing key and not the other value."""
    accounts = "CLIENT_ID_UC3=uc3-camel\n"

    with pytest.raises(RuntimeError, match="CLIENT_SECRET_UC3") as err:
        local_secrets.uc3_env(accounts)

    assert "uc3-camel" not in str(err.value)


def test_uc3_env_maps_accounts() -> None:
    """uc3_env maps the stored UC3 account to UC3_CLIENT_ID and UC3_CLIENT_SECRET."""
    accounts = "CLIENT_ID_UC3=uc3-camel\nCLIENT_SECRET_UC3=secret3\n"

    assert local_secrets.uc3_env(accounts) == {
        "UC3_CLIENT_ID": "uc3-camel",
        "UC3_CLIENT_SECRET": "secret3",
    }


def test_ssh_key_is_one_base64_line(tmp_path: Path) -> None:
    """ssh-ed25519 gives one base64 line that decodes to a key ssh-keygen can read."""
    value = local_secrets._generator("ssh-ed25519", "UC3_SFTP_HOST_PRIVATE_KEY")()
    key_file = tmp_path / "key"
    key_file.write_bytes(base64.b64decode(value))
    key_file.chmod(0o600)

    keygen = shutil.which("ssh-keygen")
    assert keygen, "ssh-keygen not found"

    public = subprocess.run([keygen, "-y", "-f", str(key_file)], capture_output=True, text=True, check=True)  # noqa: S603

    assert "\n" not in value
    assert public.stdout.startswith("ssh-ed25519 ")


def test_ssh_keys_differ_per_call() -> None:
    """Two calls give two keys."""
    generate = local_secrets._generator("ssh-ed25519", "UC3_SFTP_CLIENT_PRIVATE_KEY")

    assert generate() != generate()


def test_ssh_format_needs_keygen(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without ssh-keygen the format raises RuntimeError that names ssh-keygen."""
    monkeypatch.setattr(local_secrets.shutil, "which", lambda _name: None)

    with pytest.raises(RuntimeError, match="ssh-keygen"):
        local_secrets._generator("ssh-ed25519", "UC3_SFTP_HOST_PRIVATE_KEY")()


def test_uc3_account_has_role() -> None:
    """DEMO_ACCOUNTS holds uc3-camel with suffix UC3 and the role."""
    assert ("uc3-camel", "UC3", True) in local_secrets.DEMO_ACCOUNTS


def test_hr_source_password_is_generated() -> None:
    """The HR source role has a generated password under the Compose name."""
    spec = next(s for s in SECRETS if (s.secret, s.key) == ("srdp-hr-source", "password"))
    assert spec.env == "HR_SOURCE_PASSWORD"
    assert spec.format == "alnum:24"


class _KindDemoAccounts:
    """Fake kubectl side of ensure_kind_demo_accounts: the live project ID, the applied manifests and the kubectl calls."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, current: str | None) -> None:
        self.applied: list[dict] = []
        self.calls: list[tuple[str, ...]] = []
        self.zitadel = FakeDemoZitadel()
        monkeypatch.setattr(local_secrets, "zitadel_admin", lambda *_args: self.zitadel.management)
        monkeypatch.setattr(local_secrets, "_configmap_value", lambda _ns, _name, _key: current)
        monkeypatch.setattr(local_secrets, "_apply", self.applied.append)
        monkeypatch.setattr(local_secrets, "_kubectl", self._kubectl)

    def _kubectl(self, *args: str, **_kwargs: str) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")


def test_kind_demo_accounts_saves_project_and_accounts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The kind accounts file is private and the ConfigMap carries the project ID."""
    kind = _KindDemoAccounts(monkeypatch, None)

    local_secrets.ensure_kind_demo_accounts("srdp", "example.test", tmp_path)

    accounts = tmp_path / local_secrets.KIND_DEMO_ACCOUNTS_FILE
    assert stat.S_IMODE(accounts.stat().st_mode) == 0o600
    assert local_secrets.env_value(accounts.read_text(), "CLIENT_ID_WITH_ROLE") == "demo-client"
    assert len(kind.applied) == 1
    assert kind.applied[0]["kind"] == "ConfigMap"
    assert kind.applied[0]["metadata"]["name"] == "srdp-oeapi"
    assert kind.applied[0]["data"] == {"project-id": "p1"}


def test_kind_demo_accounts_creates_missing_secrets_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A secrets folder that does not exist yet is created with mode 0700."""
    _KindDemoAccounts(monkeypatch, None)
    secrets_dir = tmp_path / "config" / "platform"

    local_secrets.ensure_kind_demo_accounts("srdp", "example.test", secrets_dir)

    assert stat.S_IMODE(secrets_dir.stat().st_mode) == 0o700
    assert (secrets_dir / local_secrets.KIND_DEMO_ACCOUNTS_FILE).exists()


def test_kind_demo_accounts_keeps_compose_accounts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The Compose accounts file stays byte-equal."""
    compose = tmp_path / local_secrets.DEMO_ACCOUNTS_FILE
    compose.write_bytes(b"CLIENT_ID_WITH_ROLE=compose\n")
    _KindDemoAccounts(monkeypatch, None)

    local_secrets.ensure_kind_demo_accounts("srdp", "example.test", tmp_path)

    assert compose.read_bytes() == b"CLIENT_ID_WITH_ROLE=compose\n"


def test_kind_demo_accounts_restarts_api_on_new_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A changed project ID restarts the API, the same ID does not."""
    changed = _KindDemoAccounts(monkeypatch, "old")
    local_secrets.ensure_kind_demo_accounts("srdp", "example.test", tmp_path)
    assert any(c[:3] == ("rollout", "restart", "deployment") and "api" in c for c in changed.calls)

    same = _KindDemoAccounts(monkeypatch, "p1")
    local_secrets.ensure_kind_demo_accounts("srdp", "example.test", tmp_path)
    assert not any(c[:1] == ("rollout",) for c in same.calls)


def test_kind_upgrade_removes_old_accounts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A kind upgrade leaves only the new accounts and keeps the accounts file private."""
    kind = _KindDemoAccounts(monkeypatch, "p1")
    kind.zitadel = _zitadel_with_old_accounts()
    accounts = tmp_path / local_secrets.KIND_DEMO_ACCOUNTS_FILE
    accounts.write_text(OLD_ACCOUNTS)

    local_secrets.ensure_kind_demo_accounts("srdp", "example.test", tmp_path)

    assert {u["userName"] for u in kind.zitadel.users.values()} == {"demo-client", "demo-norole", "uc3-camel"}
    assert "old-" not in accounts.read_text()
    assert stat.S_IMODE(accounts.stat().st_mode) == 0o600


def test_demo_project_keeps_only_id_in_configmap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The shared step writes accounts to the given file and only the project ID to the ConfigMap."""
    kind = _KindDemoAccounts(monkeypatch, None)
    accounts = tmp_path / "padc-dev-accounts"

    local_secrets.ensure_demo_project(kind.zitadel.management, "srdp", accounts, None)

    assert stat.S_IMODE(accounts.stat().st_mode) == 0o600
    assert kind.applied[0]["data"] == {"project-id": "p1"}
    assert "secret" not in str(kind.applied[0]).lower().replace("srdp-oeapi", "")


def test_demo_project_grants_entra_user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A known Entra user gets hr-reader through the shared step, and a rerun writes nothing."""
    kind = _KindDemoAccounts(monkeypatch, None)
    kind.zitadel.users["e1"] = {"userName": "demo-user@tenant.test"}
    accounts = tmp_path / "padc-dev-accounts"

    local_secrets.ensure_demo_project(kind.zitadel.management, "srdp", accounts, "demo-user@tenant.test")
    assert kind.zitadel.grants["e1"] == ["hr-reader"]

    kind.zitadel.writes.clear()
    local_secrets.ensure_demo_project(kind.zitadel.management, "srdp", accounts, "demo-user@tenant.test")
    assert kind.zitadel.writes == []


@pytest.mark.parametrize("stored_project", [None, "p1"])
def test_demo_project_returns_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stored_project: str | None
) -> None:
    """The caller gets the project ID and the saved accounts, also when the ConfigMap is up to date."""
    kind = _KindDemoAccounts(monkeypatch, stored_project)
    accounts = tmp_path / "accounts"

    setup = local_secrets.ensure_demo_project(kind.zitadel.management, "srdp", accounts, None)

    assert setup == local_secrets.DemoSetup(project_id="p1", accounts=accounts.read_text())
    assert "CLIENT_SECRET_UC3=" in setup.accounts


OM_ROUTES = (
    'http:\n  routers:\n    oauth2-proxy-openmetadata:\n      service: "oauth2-proxy"\n'
    "      rule: 'Host(`openmetadata.{{ env \"SRDP_DOMAIN\" }}`) && PathPrefix(`/oauth2/`)'\n"
    "    openmetadata:\n      rule: 'Host(`openmetadata.{{ env \"SRDP_DOMAIN\" }}`)'\n"
)
OM_SECRET_NAMES = ("OPENMETADATA_DB_PASSWORD", "OPENMETADATA_ADMIN_PASSWORD", "OPENMETADATA_FERNET_KEY")


def test_extra_router_hosts_are_found() -> None:
    """Only a router named oauth2-proxy-* gives a callback host."""
    assert local_secrets.extra_gated_hosts(OM_ROUTES, "example.test") == ["openmetadata.example.test"]


def test_oidc_gets_the_extra_hosts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ensure_compose_oidc hands provision_oidc the srdp.yml hosts plus openmetadata.<domain>."""
    env_path = tmp_path / ".env"
    env_path.write_text("A=1\n")
    dynamic = tmp_path / "dynamic"
    dynamic.mkdir()
    (dynamic / "openmetadata.yml").write_text(OM_ROUTES)
    seen: list[list[str]] = []

    def provision(_api: object, hosts: list[str], _stored: str | None) -> None:
        seen.append(hosts)

    monkeypatch.setattr(local_secrets, "TRAEFIK_DYNAMIC_DIR", dynamic)
    monkeypatch.setattr(local_secrets, "zitadel_admin", lambda *_a: object())
    monkeypatch.setattr(local_secrets, "provision_oidc", provision)

    local_secrets.ensure_compose_oidc(env_path, "example.test")

    hosts = seen[0]
    srdp_hosts = local_secrets.compose_gated_hosts(local_secrets.TRAEFIK_ROUTES.read_text(), "example.test")
    assert hosts[: len(srdp_hosts)] == srdp_hosts
    assert "openmetadata.example.test" in hosts
    assert len(hosts) == len(set(hosts))


def test_om_on_adds_profile_and_secrets() -> None:
    """A new .env gets the profile, the sensor off and three fresh secrets of the right shape."""
    values = local_secrets.openmetadata_env("COMPOSE_PROFILES=s3\n", "", "on")

    assert values["COMPOSE_PROFILES"] == "s3,openmetadata"
    assert values["OPENMETADATA_ENABLED"] == "false"
    assert len(values["OPENMETADATA_DB_PASSWORD"]) >= 24
    assert len(base64.urlsafe_b64decode(values["OPENMETADATA_FERNET_KEY"])) == 32
    pw = values["OPENMETADATA_ADMIN_PASSWORD"]
    assert 8 <= len(pw) <= 56
    assert any(c.isupper() for c in pw)
    assert any(c.islower() for c in pw)
    assert any(c.isdigit() for c in pw)
    assert any(c in "!@#" for c in pw)
    assert "$" not in pw


def test_om_rerun_keeps_profile_once() -> None:
    """A rerun keeps one openmetadata profile and the sensor setting."""
    text = "COMPOSE_PROFILES=s3,openmetadata\nOPENMETADATA_ENABLED=true\n"

    values = local_secrets.openmetadata_env(text, "", "on")

    assert values["COMPOSE_PROFILES"] == "s3,openmetadata"
    assert values["OPENMETADATA_ENABLED"] == "true"


def test_om_stored_secrets_win_over_new() -> None:
    """A fresh .env takes the secrets from openmetadata.secrets."""
    stored = (
        "OPENMETADATA_DB_PASSWORD=d\nOPENMETADATA_ADMIN_EMAIL=admin@open-metadata.org\n"
        "OPENMETADATA_ADMIN_PASSWORD=a\nOPENMETADATA_FERNET_KEY=f\n"
    )

    values = local_secrets.openmetadata_env("", stored, "on")

    assert tuple(values[name] for name in OM_SECRET_NAMES) == ("d", "a", "f")


def test_om_env_values_win_over_stored() -> None:
    """A value in .env wins over the secrets file."""
    values = local_secrets.openmetadata_env("OPENMETADATA_ADMIN_PASSWORD=e\n", "OPENMETADATA_ADMIN_PASSWORD=a\n", "on")

    assert values["OPENMETADATA_ADMIN_PASSWORD"] == "e"  # noqa: S105  # test value


def test_om_sensor_on_sets_enabled() -> None:
    """The mode sensor=on switches the sensor on."""
    assert local_secrets.openmetadata_env("", "", "sensor=on")["OPENMETADATA_ENABLED"] == "true"


def test_om_off_keeps_other_profiles() -> None:
    """The mode off removes only the openmetadata profile and leaves the secrets out."""
    values = local_secrets.openmetadata_env("COMPOSE_PROFILES=s3,openmetadata\n", "", "off")

    assert values == {"COMPOSE_PROFILES": "s3", "OPENMETADATA_ENABLED": "false"}


def test_om_unknown_mode_is_refused() -> None:
    """A mode outside the list stops with the bad value in the message."""
    with pytest.raises(ValueError, match="sensor=off"):
        local_secrets.openmetadata_env("", "", "sensor=off")


def test_om_env_writes_private_secrets(tmp_path: Path) -> None:
    """The secrets file is 0600, holds the e-mail next to the password and equals the .env values."""
    env_path = tmp_path / ".env"
    env_path.write_text("A=1\n")
    secrets_dir = tmp_path / "secrets"

    local_secrets.ensure_openmetadata_env(env_path, secrets_dir, "on")

    file = secrets_dir / "openmetadata.secrets"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert stat.S_IMODE(secrets_dir.stat().st_mode) == 0o700
    assert local_secrets.env_value(file.read_text(), "OPENMETADATA_ADMIN_EMAIL") == "admin@open-metadata.org"
    for name in OM_SECRET_NAMES:
        assert local_secrets.env_value(file.read_text(), name) == local_secrets.env_value(env_path.read_text(), name)
    assert local_secrets.env_value(env_path.read_text(), "A") == "1"


def test_om_secrets_failure_leaves_env_unchanged(tmp_path: Path) -> None:
    """A secrets dir that cannot be made leaves .env as it was."""
    env_path = tmp_path / ".env"
    env_path.write_text("A=1\n")
    blocker = tmp_path / "blocker"
    blocker.write_text("file")

    with pytest.raises(NotADirectoryError):
        local_secrets.ensure_openmetadata_env(env_path, blocker / "secrets", "on")

    assert env_path.read_text() == "A=1\n"


def test_om_off_leaves_the_secrets_file(tmp_path: Path) -> None:
    """The mode off writes no secrets file."""
    env_path = tmp_path / ".env"
    env_path.write_text("COMPOSE_PROFILES=openmetadata\n")

    local_secrets.ensure_openmetadata_env(env_path, tmp_path / "secrets", "off")

    assert not (tmp_path / "secrets" / "openmetadata.secrets").exists()
    assert local_secrets.env_value(env_path.read_text(), "COMPOSE_PROFILES") == ""


def test_om_cli_expands_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The CLI step expands ~ in the secrets dir, so no ./~ directory appears."""
    work = tmp_path / "work"
    work.mkdir()
    env_path = work / ".env"
    env_path.write_text("A=1\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(work)

    local_secrets.main(["openmetadata-env", str(env_path), "~/.config/platform", "on"])

    assert (tmp_path / ".config/platform/openmetadata.secrets").exists()
    assert not (work / "~").exists()


def test_zitadel_admin_api_uses_admin_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """The admin caller targets the admin/v1 service on auth.<domain>."""
    seen: list[tuple[str, str, str]] = []

    def fake_api(base: str, token: str, service: str) -> str:
        seen.append((base, token, service))
        return "caller"

    monkeypatch.setattr(local_secrets, "_zitadel_api", fake_api)
    assert local_secrets.zitadel_admin_api("dev.example", "pat") == "caller"
    assert seen == [("https://auth.dev.example", "pat", "admin/v1")]


def _ingress_json(*hosts: str) -> str:
    return json.dumps({"spec": {"rules": [{"host": host} for host in hosts]}})


def _fake_gated_kubectl(monkeypatch: pytest.MonkeyPatch, labelled: list[str]) -> list[tuple[str, ...]]:
    calls: list[tuple[str, ...]] = []

    def fake(*args: str, **_kwargs: str) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if "--selector" in args:
            items = [{"spec": {"rules": [{"host": host}]}} for host in labelled]
            out = json.dumps({"items": items})
        else:
            out = _ingress_json("auth.dev.example.test", "dagster.dev.example.test")
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(local_secrets, "_kubectl", fake)
    return calls


def test_gated_hosts_adds_labelled_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    """gated_hosts also returns the hosts of every Ingress with the label srdp-oauth2-callback."""
    calls = _fake_gated_kubectl(monkeypatch, ["dagster.ops.dev.example.test"])

    hosts = local_secrets.gated_hosts("srdp")

    assert hosts == ["auth.dev.example.test", "dagster.dev.example.test", "dagster.ops.dev.example.test"]
    assert any("srdp-oauth2-callback=true" in call for call in calls)


def test_gated_hosts_without_labelled_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a labelled Ingress gated_hosts returns only the hosts of auth-routes-ingress."""
    _fake_gated_kubectl(monkeypatch, [])

    assert local_secrets.gated_hosts("srdp") == ["auth.dev.example.test", "dagster.dev.example.test"]


def test_gated_hosts_skips_duplicate_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    """A labelled Ingress on a host that auth-routes-ingress already has adds no second entry."""
    _fake_gated_kubectl(monkeypatch, ["dagster.dev.example.test"])

    assert local_secrets.gated_hosts("srdp") == ["auth.dev.example.test", "dagster.dev.example.test"]


def test_gated_hosts_raises_on_selector_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failing kubectl call for the labelled Ingresses raises RuntimeError with its stderr."""

    def fake(*args: str, **_kwargs: str) -> subprocess.CompletedProcess[str]:
        if "--selector" in args:
            return subprocess.CompletedProcess(args, 1, "", "boom\n")
        return subprocess.CompletedProcess(args, 0, _ingress_json("a.example.test"), "")

    monkeypatch.setattr(local_secrets, "_kubectl", fake)

    with pytest.raises(RuntimeError, match="boom"):
        local_secrets.gated_hosts("srdp")


LAKEKEEPER_KEYS = {
    "LAKEKEEPER_PROJECT_ID",
    "LAKEKEEPER_ADMIN_CLIENT_ID",
    "LAKEKEEPER_ADMIN_CLIENT_SECRET",
    "LAKEKEEPER_WRITER_CLIENT_ID",
    "LAKEKEEPER_WRITER_CLIENT_SECRET",
    "LAKEKEEPER_WRITER_USER_ID",
    "LAKEKEEPER_READER_CLIENT_ID",
    "LAKEKEEPER_READER_CLIENT_SECRET",
    "LAKEKEEPER_READER_USER_ID",
}


class FakeLakekeeperZitadel(FakeDemoZitadel):
    """A Zitadel with only the project srdp, that can make other projects."""

    def __init__(self) -> None:  # noqa: D107
        super().__init__()
        self.projects = {"srdp": "p1"}

    def management(self, method: str, path: str, body: dict | None) -> dict:
        """Answer the calls on projects here, and the others as the platform setup gets them."""
        if (method, path) == ("POST", "projects/_search"):
            name = (body or {})["queries"][0]["nameQuery"]["name"]
            return {"result": [{"id": self.projects[name]}] if name in self.projects else []}
        if (method, path) == ("POST", "projects"):
            self.writes.append((method, path))
            self.projects[(body or {})["name"]] = f"p{len(self.projects) + 1}"
            return {"id": self.projects[(body or {})["name"]]}
        return super().management(method, path, body)


@pytest.fixture
def lakekeeper_zitadel(monkeypatch: pytest.MonkeyPatch) -> FakeLakekeeperZitadel:
    """A Zitadel without the accounts of Lakekeeper."""
    zitadel = FakeLakekeeperZitadel()
    monkeypatch.setattr(local_secrets, "zitadel_admin", lambda *_args: zitadel.management)
    return zitadel


@pytest.fixture
def compose_env(tmp_path: Path) -> Path:
    """A complete .env of a new install."""
    env = tmp_path / "docker" / ".env"
    env.parent.mkdir()
    write_env(env, EXAMPLE, SECRETS)
    return env


def test_lakekeeper_accounts_replace_placeholders(
    compose_env: Path, lakekeeper_zitadel: FakeLakekeeperZitadel, caplog: pytest.LogCaptureFixture
) -> None:
    """The three clients, two user IDs and the project ID land in .env, and no other line changes."""
    caplog.set_level("INFO")
    before = _env(compose_env.read_text())
    assert before["LAKEKEEPER_ADMIN_CLIENT_ID"] == "CHANGE_ME_LAKEKEEPER_ADMIN_CLIENT_ID"

    local_secrets.ensure_compose_lakekeeper(compose_env, "example.test")

    after = _env(compose_env.read_text())
    assert {name for name in after if after[name] != before.get(name)} == LAKEKEEPER_KEYS
    assert after["LAKEKEEPER_PROJECT_ID"] == lakekeeper_zitadel.projects["lakekeeper"] != "p1"
    users = {user["userName"]: uid for uid, user in lakekeeper_zitadel.users.items()}
    assert set(users) == {"lakekeeper-admin", "lakekeeper-writer", "lakekeeper-reader"}
    assert {user["accessTokenType"] for user in lakekeeper_zitadel.users.values()} == {"ACCESS_TOKEN_TYPE_JWT"}
    for name in ("writer", "reader"):
        assert after[f"LAKEKEEPER_{name.upper()}_CLIENT_ID"] == f"lakekeeper-{name}"
        assert after[f"LAKEKEEPER_{name.upper()}_USER_ID"] == users[f"lakekeeper-{name}"]
    assert stat.S_IMODE(compose_env.stat().st_mode) == 0o600
    for name in LAKEKEEPER_KEYS:
        if name.endswith("_SECRET"):
            assert after[name] not in caplog.text


def test_lakekeeper_accounts_rerun_changes_nothing(
    compose_env: Path, lakekeeper_zitadel: FakeLakekeeperZitadel
) -> None:
    """A second run keeps the secrets, because a new one invalidates the old one."""
    local_secrets.ensure_compose_lakekeeper(compose_env, "example.test")
    before = compose_env.read_text()
    lakekeeper_zitadel.writes.clear()

    local_secrets.ensure_compose_lakekeeper(compose_env, "example.test")

    assert compose_env.read_text() == before
    assert lakekeeper_zitadel.writes == []


def test_lakekeeper_lost_secret_is_replaced(compose_env: Path, lakekeeper_zitadel: FakeLakekeeperZitadel) -> None:
    """Only the account whose secret is gone gets a new one."""
    local_secrets.ensure_compose_lakekeeper(compose_env, "example.test")
    before = _env(compose_env.read_text())
    compose_env.write_text(
        local_secrets.set_env(compose_env.read_text(), {"LAKEKEEPER_WRITER_CLIENT_SECRET": "CHANGE_ME_X"})
    )
    lakekeeper_zitadel.writes.clear()

    local_secrets.ensure_compose_lakekeeper(compose_env, "example.test")

    after = _env(compose_env.read_text())
    assert {name for name in after if after[name] != before[name]} == {"LAKEKEEPER_WRITER_CLIENT_SECRET"}
    assert len(lakekeeper_zitadel.writes) == 1


def test_lakekeeper_new_zitadel_replaces_accounts(
    compose_env: Path, monkeypatch: pytest.MonkeyPatch, lakekeeper_zitadel: FakeLakekeeperZitadel
) -> None:
    """After a new Zitadel, .env gets the new clients and IDs."""
    local_secrets.ensure_compose_lakekeeper(compose_env, "example.test")
    fresh = FakeLakekeeperZitadel()
    fresh.secrets = 10
    fresh.projects["other"] = "p2"
    monkeypatch.setattr(local_secrets, "zitadel_admin", lambda *_args: fresh.management)

    local_secrets.ensure_compose_lakekeeper(compose_env, "example.test")

    after = _env(compose_env.read_text())
    assert after["LAKEKEEPER_PROJECT_ID"] == "p3"
    assert after["LAKEKEEPER_READER_CLIENT_SECRET"] == "secret13"  # noqa: S105  # synthetic
    assert len(lakekeeper_zitadel.users) == 3


def test_lakekeeper_works_on_older_env(tmp_path: Path, lakekeeper_zitadel: FakeLakekeeperZitadel) -> None:
    """An .env from before Lakekeeper gets the lines at the end."""
    env = tmp_path / ".env"
    env.write_text("POSTGRES_PASSWORD=mine\n")

    local_secrets.ensure_compose_lakekeeper(env, "example.test")

    assert set(_env(env.read_text())) == {"POSTGRES_PASSWORD", *LAKEKEEPER_KEYS}
    assert len(lakekeeper_zitadel.users) == 3


def test_older_env_gets_iceberg_credentials() -> None:
    """docker-secrets adds the passwords and keys of Lakekeeper in the formats that the services need."""
    env = _env(fill_env("POSTGRES_PASSWORD=mine\n", SECRETS)[0])

    assert env["POSTGRES_PASSWORD"] == "mine"  # noqa: S105  # throwaway test value
    for name in ("LAKEKEEPER_DB_PASSWORD", "OPENFGA_DB_PASSWORD"):
        assert re.fullmatch(r"[A-Za-z0-9]{24}", env[name])
    for name in ("LAKEKEEPER_ENCRYPTION_KEY", "OPENFGA_PRESHARED_KEY"):
        assert re.fullmatch(r"[0-9a-f]{64}", env[name])
    for name in ("ICEBERG_S3_WRITER", "ICEBERG_S3_READER", "LAKEKEEPER_S3"):
        assert re.fullmatch(r"GK[0-9a-f]{24}", env[f"{name}_KEY_ID"])
        assert re.fullmatch(r"[0-9a-f]{64}", env[f"{name}_SECRET"])
    assert env["LAKEKEEPER_READER_USER_ID"] == "CHANGE_ME_LAKEKEEPER_READER_USER_ID"


def test_lakekeeper_cli_step(monkeypatch: pytest.MonkeyPatch) -> None:
    """The recipe docker-lakekeeper calls this step with the .env and the domain."""
    calls: list[tuple[Path, str]] = []
    monkeypatch.setattr(local_secrets, "ensure_compose_lakekeeper", lambda env, domain: calls.append((env, domain)))

    local_secrets.main(["lakekeeper-compose", "deploy/docker/.env", "example.test"])

    assert calls == [(Path("deploy/docker/.env"), "example.test")]


def test_padc_rows_stay_out_of_local_stacks() -> None:
    """Compose and kind get no Secret with scope padc."""
    scoped = {s.secret for s in load_secrets() if s.scope == "padc"}
    assert scoped == {"srdp-openmetadata", "srdp-openmetadata-jwt", "srdp-monitoring-write"}
    assert not scoped & {s.secret for s in without_scope(load_secrets())}


@pytest.mark.parametrize(
    ("argv", "step"),
    [(["compose", "env", "example"], "write_env"), (["kind", "srdp"], "ensure_kind_secrets")],
)
def test_main_filters_scope(monkeypatch: pytest.MonkeyPatch, argv: list[str], step: str) -> None:
    """The compose and kind steps get no spec with a scope."""
    passed: list[tuple[LocalSecret, ...]] = []
    monkeypatch.setattr(local_secrets, step, lambda *args: passed.append(args[-1]))

    local_secrets.main(argv)

    (specs,) = passed
    assert specs
    assert not [s for s in specs if s.scope]


def test_unknown_scope_is_refused(tmp_path: Path) -> None:
    """A typo in a scope stops the run before anything is generated."""
    path = tmp_path / "secrets.toml"
    path.write_text('[[secret]]\nsecret = "s"\nkey = "k"\nformat = "hex:8"\nscope = "padx"\n')
    with pytest.raises(ValueError, match="scope 'padx'"):
        load_secrets(path)


def test_rsa_pair_is_pkcs8_and_spki() -> None:
    """The private key is PKCS#8 and the public key is the SPKI of the same key."""
    values = {k: base64.b64decode(v) for k, v in make_values(JWT_SPECS).items()}
    private, public = values["private_key.der"], values["public_key.der"]
    # PKCS#8 has the algorithm identifier after version 0. PKCS#1 has the modulus there.
    assert private[4:7] == b"\x02\x01\x00"
    assert private[7:22] == bytes.fromhex("300d06092a864886f70d0101010500")
    assert public[4:19] == bytes.fromhex("300d06092a864886f70d0101010500")
    openssl = shutil.which("openssl")
    assert openssl
    derived = subprocess.run(  # noqa: S603
        [openssl, "pkey", "-inform", "DER", "-pubout", "-outform", "DER"],
        input=private,
        capture_output=True,
        check=True,
    )
    assert derived.stdout == public


@pytest.mark.parametrize("half", [0, 1])
def test_half_pair_is_not_made(half: int) -> None:
    """One key of the pair alone is refused, with its Secret and key in the message."""
    spec = JWT_SPECS[half]
    with pytest.raises(ValueError, match=rf"srdp-openmetadata-jwt.*{re.escape(spec.key)}"):
        make_values((spec,))


def test_rsa_key_has_no_single_generator() -> None:
    """make() of one half points at make_values."""
    with pytest.raises(ValueError, match="make_values"):
        JWT_SPECS[0].make()


@pytest.mark.parametrize("failing", ["genpkey", "pkcs8", "pkey"])
def test_openssl_error_hides_key(monkeypatch: pytest.MonkeyPatch, failing: str) -> None:
    """A failing openssl step raises without its input or output."""

    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        code = 1 if args[1] == failing else 0
        return subprocess.CompletedProcess(args, code, b"KEYMATERIAL", b"KEYMATERIAL")

    monkeypatch.setattr(local_secrets.subprocess, "run", run)

    with pytest.raises(RuntimeError, match=f"openssl {failing}") as raised:
        make_values(JWT_SPECS)

    assert "KEYMATERIAL" not in str(raised.value)
    assert raised.value.__context__ is None


def test_fernet_key_is_32_bytes() -> None:
    """The fernet-key of srdp-openmetadata decodes to 32 bytes."""
    (spec,) = [s for s in load_secrets() if s.key == "fernet-key"]
    assert len(base64.urlsafe_b64decode(spec.make())) == 32


def test_openmetadata_password_has_each_class() -> None:
    """The admin password of pad C has 24 characters with each class that OpenMetadata wants."""
    (spec,) = [s for s in load_secrets() if (s.secret, s.key) == ("srdp-openmetadata", "admin-password")]
    password = spec.make()
    assert len(password) == 24
    for pattern in ("[A-Z]", "[a-z]", "[0-9]", "[!@#]"):
        assert re.search(pattern, password), pattern
