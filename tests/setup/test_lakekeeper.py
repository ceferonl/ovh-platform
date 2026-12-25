"""Tests for the Lakekeeper part of setup: the config checks and the step ``lakekeeper-init``."""

import http.client
import io
import json
import logging
import ssl
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from urllib.parse import parse_qs

import pytest
from pydantic_settings import SettingsConfigDict

from srdp.io.iceberg import IcebergSettings
from srdp.io.lake import LakeSettings
from srdp.io.storage import IcebergS3Settings
from srdp.setup import lakekeeper
from srdp.setup.garage import GarageTarget
from srdp.setup.lakekeeper import (
    LakekeeperInitSettings,
    LakekeeperSetup,
    LakekeeperSetupError,
    check_authz_backend,
    check_garage_step,
    check_lake_format,
    check_lakekeeper_keys,
    profile_active,
    run_lakekeeper_init,
    warehouse_request,
)

REPO_TOML = Path(__file__).resolve().parents[2] / "srdp.toml"
URL = "http://lakekeeper.test:8181"
TOKEN_URL = "https://auth.example.test/oauth/v2/token"  # noqa: S105  # an address
WRITER = "oidc~100"
READER = "oidc~200"
S3_SECRET = "s3-secret-9f2c"  # noqa: S105  # synthetic
NEW_S3_SECRET = "s3-secret-new-9f2c"  # noqa: S105  # synthetic
HALF_ANSWER = http.client.IncompleteRead(b"par", 10)
CLIENT_SECRET = "client-secret-9f2c"  # noqa: S105  # synthetic
ACCESS_TOKEN = "access-token-9f2c"  # noqa: S105  # synthetic
CREDENTIAL_PATH = "/management/v1/warehouse/w1/storage-credential"
GRANTED = {(WRITER, "create"), (WRITER, "modify"), (READER, "select")}

ICEBERG = LakeSettings.model_validate({"format": "iceberg"})
DUCKLAKE = LakeSettings.model_validate({"format": "ducklake"})


def lakekeeper_setup(*, enabled: bool = True, authorization: bool = True) -> LakekeeperSetup:
    """The [setup.lakekeeper] table of the tests."""
    return LakekeeperSetup(enabled=enabled, authorization=authorization, url=URL, warehouse="lake")


def s3_settings(**changes: object) -> IcebergS3Settings:
    """The location of the warehouse, with the key of Lakekeeper."""
    values: dict[str, object] = {
        "bucket": "iceberg",
        "prefix": "compose",
        "endpoint": "garage:3900",
        "url_style": "path",
        "region": "garage",
        "use_ssl": False,
        "key_id": "GK-lakekeeper",
        "secret": S3_SECRET,
    }
    return IcebergS3Settings.model_validate({**values, **changes})


def iceberg_settings(**changes: object) -> IcebergSettings:
    """The login of lakekeeper-admin."""
    values: dict[str, object] = {
        "catalog_url": f"{URL}/catalog",
        "warehouse": "lake",
        "client_id": "lakekeeper-admin",
        "client_secret": CLIENT_SECRET,
        "oauth2_token_url": TOKEN_URL,
        "oauth2_scope": "openid urn:zitadel:iam:org:project:id:p1:aud",
    }
    return IcebergSettings.model_validate({**values, **changes})


# ---------------------------------------------------------------------------
# Config checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("profiles", "active"),
    [
        (None, False),
        ("", False),
        ("s3", False),
        ("iceberg", True),
        ("s3, iceberg", True),
        ("*", True),
        ("iceberg-x", False),
    ],
)
def test_profile_active_reads_like_compose(profiles: str | None, active: bool) -> None:  # noqa: FBT001
    """Compose trims each name, and ``*`` turns on every profile."""
    assert profile_active(profiles, "iceberg") is active


@pytest.mark.parametrize(
    ("enabled", "profiles"), [(False, "s3"), (True, "iceberg"), (True, "s3"), (True, ""), (False, None)]
)
def test_setup_rejects_iceberg_without_profile(enabled: bool, profiles: str | None) -> None:  # noqa: FBT001
    """LAKE_FORMAT=iceberg without Lakekeeper or without both profiles names both settings."""
    with pytest.raises(ValueError, match=r"LAKE_FORMAT.*COMPOSE_PROFILES=iceberg,s3"):
        check_lake_format(ICEBERG, lakekeeper_setup(enabled=enabled), profiles)


@pytest.mark.parametrize("profiles", ["iceberg,s3", "monitoring,s3,iceberg", None])
def test_setup_allows_iceberg_with_lakekeeper(profiles: str | None) -> None:
    """Both profiles in Compose pass, and the chart has no profiles."""
    check_lake_format(ICEBERG, lakekeeper_setup(), profiles)


def test_setup_allows_lakekeeper_next_to_ducklake() -> None:
    """LAKE_FORMAT=ducklake passes with and without Lakekeeper."""
    check_lake_format(DUCKLAKE, lakekeeper_setup(), "iceberg,s3")
    check_lake_format(DUCKLAKE, lakekeeper_setup(enabled=False), "")


def test_iceberg_profile_needs_garage_step() -> None:
    """The profile iceberg with the Garage step off names SETUP_GARAGE_ENABLED=true."""
    with pytest.raises(ValueError, match="SETUP_GARAGE_ENABLED=true"):
        check_garage_step(GarageTarget(), "iceberg,s3")


def test_iceberg_profile_needs_s3_profile() -> None:
    """Without the profile s3 there is no Garage, so setup does not wait for it."""
    with pytest.raises(ValueError, match="COMPOSE_PROFILES=iceberg,s3"):
        check_garage_step(GarageTarget(), "iceberg")


@pytest.mark.parametrize("profiles", [None, "", "s3"])
def test_no_iceberg_profile_needs_no_garage(profiles: str | None) -> None:
    """The default deploy and the chart, which can use another S3 server, pass."""
    check_garage_step(GarageTarget(), profiles)


@pytest.mark.parametrize("backend", ["allowall", "allow-all", "AllowAll", "OpenFGA", " openfga", "cedar", ""])
def test_allowall_needs_toml_switch(backend: str) -> None:
    """With authorization on, only the exact name openfga passes."""
    with pytest.raises(ValueError, match=r"\[setup.lakekeeper\] authorization.*srdp.toml"):
        check_authz_backend(lakekeeper_setup(), backend)


@pytest.mark.parametrize("backend", ["openfga", "allowall"])
def test_toml_switch_allows_both_backends(backend: str) -> None:
    """With authorization = false in srdp.toml, allowall is allowed and openfga still works."""
    check_authz_backend(lakekeeper_setup(authorization=False), backend)


@pytest.mark.parametrize("backend", ["AllowAll", "cedar", ""])
def test_unknown_backend_always_fails(backend: str) -> None:
    """Also with authorization off, a name that setup does not know stops it."""
    with pytest.raises(ValueError, match="LAKEKEEPER_AUTHZ_BACKEND"):
        check_authz_backend(lakekeeper_setup(authorization=False), backend)


def test_backend_openfga_passes() -> None:
    """The default passes."""
    check_authz_backend(lakekeeper_setup(), "openfga")


KEY_FLAGS = {"LAKEKEEPER_ENCRYPTION_KEY": "true", "OPENFGA_PRESHARED_KEY": "true"}


@pytest.mark.parametrize("name", KEY_FLAGS)
def test_lakekeeper_needs_its_keys(name: str) -> None:
    """In Compose, an empty key names its variable and the recipe that fills it."""
    with pytest.raises(ValueError, match=rf"^{name} is empty.*just docker-secrets"):
        check_lakekeeper_keys(lakekeeper_setup(), "iceberg,s3", {**KEY_FLAGS, name: ""})


def test_all_empty_keys_are_named() -> None:
    """One run reports both keys."""
    with pytest.raises(ValueError, match="LAKEKEEPER_ENCRYPTION_KEY, OPENFGA_PRESHARED_KEY"):
        check_lakekeeper_keys(lakekeeper_setup(), "iceberg,s3", dict.fromkeys(KEY_FLAGS, ""))


@pytest.mark.parametrize(("enabled", "profiles"), [(False, ""), (True, None)])
def test_no_key_check_outside_iceberg_compose(enabled: bool, profiles: str | None) -> None:  # noqa: FBT001
    """Without Lakekeeper the keys may be empty, and the chart checks them in the pod of Lakekeeper."""
    check_lakekeeper_keys(lakekeeper_setup(enabled=enabled), profiles, dict.fromkeys(KEY_FLAGS, ""))


def test_set_keys_pass() -> None:
    """Both keys have a value."""
    check_lakekeeper_keys(lakekeeper_setup(), "iceberg,s3", KEY_FLAGS)


# ---------------------------------------------------------------------------
# Settings of lakekeeper-init
# ---------------------------------------------------------------------------


def init_class(config: Path) -> type[LakekeeperInitSettings]:
    """A LakekeeperInitSettings that reads this TOML file."""

    class TomlSettings(LakekeeperInitSettings):
        model_config = SettingsConfigDict(toml_file=config, toml_table_header=("setup",))

    return TomlSettings


def test_init_reads_repo_toml() -> None:
    """lakekeeper-init needs no password of Postgres, and finds its table next to the others."""
    settings = init_class(REPO_TOML)()

    assert settings.lakekeeper == LakekeeperSetup(
        enabled=False, authorization=True, url="http://lakekeeper:8181", warehouse="lake"
    )
    assert settings.authz_backend == "openfga"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SETUP_LAKEKEEPER__AUTHORIZATION", "false"),
        ("SETUP_LAKEKEEPER__AUTHORIZATION", "0"),
        ("setup_lakekeeper__authorization", "off"),
        ("SETUP_LAKEKEEPER", '{"authorization": false}'),
    ],
)
def test_init_refuses_authorization_from_env(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    """lakekeeper-init has the same rule as srdp-setup."""
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=r"srdp\.toml"):
        init_class(REPO_TOML)()


# ---------------------------------------------------------------------------
# The warehouse request
# ---------------------------------------------------------------------------


def test_warehouse_request_uses_garage_path_style() -> None:
    """The body has the bucket and prefix of the settings, path-style access and the key of Lakekeeper."""
    body = warehouse_request(lakekeeper_setup(), s3_settings())

    assert body == {
        "warehouse-name": "lake",
        "storage-profile": {
            "type": "s3",
            "bucket": "iceberg",
            "key-prefix": "compose",
            "endpoint": "http://garage:3900",
            "region": "garage",
            "path-style-access": True,
            "flavor": "s3-compat",
            "sts-enabled": False,
            "remote-signing-enabled": False,
        },
        "storage-credential": {
            "type": "s3",
            "credential-type": "access-key",
            "aws-access-key-id": "GK-lakekeeper",
            "aws-secret-access-key": S3_SECRET,
        },
        "delete-profile": {"type": "hard"},
    }


def test_warehouse_request_for_public_s3() -> None:
    """TLS and virtual-hosted URLs come from the settings, and an empty prefix is left out."""
    profile = warehouse_request(lakekeeper_setup(), s3_settings(use_ssl=True, url_style="vhost", prefix="/"))[
        "storage-profile"
    ]

    assert isinstance(profile, dict)
    assert profile["endpoint"] == "https://garage:3900"
    assert profile["path-style-access"] is False
    assert "key-prefix" not in profile


# ---------------------------------------------------------------------------
# lakekeeper-init against a fake Lakekeeper
# ---------------------------------------------------------------------------


class FakeLakekeeper:
    """Answers urlopen for the token endpoint and the management API from in-memory state."""

    def __init__(self, backend: str = "openfga") -> None:  # noqa: D107
        self.backend = backend
        self.bootstrapped = False
        self.admin = False
        self.warehouses: list[dict] = []
        self.grants: set[tuple[str, str]] = set()
        self.role_grants = [{"type": "ownership", "role": "r1"}]
        self.writes: list[str] = []
        self.tokens: list[dict[str, list[str]]] = []
        self.authorizations: set[str | None] = set()
        self.contexts: list[ssl.SSLContext | None] = []
        self.starting: list[Exception] = []
        self.fail_on = ""
        self.warehouse_body: dict = {}
        self.credential: dict = {}
        self.broken: dict[str, bytes] = {}

    def urlopen(
        self, request: urllib.request.Request, timeout: float, context: ssl.SSLContext | None = None
    ) -> io.BytesIO:
        """Answer one request."""
        assert timeout > 0
        self.contexts.append(context)
        data = request.data if isinstance(request.data, bytes) else b""
        path = request.full_url.removeprefix(URL)
        if path in self.broken:
            return io.BytesIO(self.broken[path])
        if request.full_url == TOKEN_URL:
            self.tokens.append(parse_qs(data.decode()))
            return io.BytesIO(json.dumps({"access_token": ACCESS_TOKEN}).encode())
        if path == "/health":
            if self.starting:
                raise self.starting.pop(0)
            return io.BytesIO(b"{}")
        self.authorizations.add(request.get_header("Authorization"))
        if path == self.fail_on:
            self.fail_on = ""
            raise urllib.error.HTTPError(request.full_url, 400, "Bad Request", Message(), io.BytesIO(data))
        answer = self._answer(request.get_method(), path, json.loads(data) if data else {})
        return io.BytesIO(b"" if answer is None else json.dumps(answer).encode())

    def _answer(self, method: str, path: str, body: dict) -> dict | None:  # noqa: PLR0911
        if method == "POST":
            self.writes.append(path)
        match method, path:
            case "GET", "/management/v1/info":
                return {"bootstrapped": self.bootstrapped, "authz-backend": self.backend}
            case "POST", "/management/v1/bootstrap":
                assert body["accept-terms-of-use"] is True
                self.bootstrapped = self.admin = True
                return None
            case "GET", "/management/v1/permissions/server/access":
                return {"allowed-actions": ["list_users", "grant_admin"] if self.admin else []}
            case "GET", "/management/v1/warehouse":
                return {"warehouses": self.warehouses}
            case "POST", "/management/v1/warehouse":
                self.warehouse_body = body
                self.credential = body["storage-credential"]
                # Lakekeeper answers with the endpoint as a URL with a path.
                profile = {**body["storage-profile"], "endpoint": f"{body['storage-profile']['endpoint']}/"}
                self.warehouses.append({"id": "w1", "name": body["warehouse-name"], "storage-profile": profile})
                return {"warehouse-id": "w1"}
            case "POST", "/management/v1/warehouse/w1/storage-credential":
                self.credential = body["new-storage-credential"]
                return self.warehouses[0]
            case "GET", "/management/v1/permissions/warehouse/w1/assignments":
                users = [{"type": relation, "user": user} for user, relation in sorted(self.grants)]
                return {"assignments": [*users, *self.role_grants]}
            case "POST", "/management/v1/permissions/warehouse/w1/assignments":
                self.grants -= {(entry["user"], entry["type"]) for entry in body["deletes"]}
                self.grants |= {(entry["user"], entry["type"]) for entry in body["writes"]}
                return None
        raise AssertionError((method, path))


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeLakekeeper:
    """An empty Lakekeeper with OpenFGA."""
    fake = FakeLakekeeper()
    monkeypatch.setattr("urllib.request.urlopen", fake.urlopen)
    monkeypatch.setattr("srdp.setup.lakekeeper.time.sleep", lambda _: None)
    return fake


def init_settings(**changes: object) -> LakekeeperInitSettings:
    """The settings of lakekeeper-init with OpenFGA."""
    values: dict[str, object] = {
        "lakekeeper": lakekeeper_setup(),
        "LAKEKEEPER_AUTHZ_BACKEND": "openfga",
        "LAKEKEEPER_WRITER_USER_ID": "100",
        "LAKEKEEPER_READER_USER_ID": "200",
    }
    return LakekeeperInitSettings.model_validate({**values, **changes})


def allowall_settings(**changes: object) -> LakekeeperInitSettings:
    """The settings of lakekeeper-init without authorization, as srdp.toml allows it."""
    values: dict[str, object] = {
        "lakekeeper": lakekeeper_setup(authorization=False),
        "LAKEKEEPER_AUTHZ_BACKEND": "allowall",
        "LAKEKEEPER_WRITER_USER_ID": "",
        "LAKEKEEPER_READER_USER_ID": "",
    }
    return init_settings(**{**values, **changes})


def test_lakekeeper_init_prepares_empty_server(server: FakeLakekeeper) -> None:
    """The first run logs in, bootstraps, makes the warehouse and gives each user its privileges."""
    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    assert server.bootstrapped
    assert server.warehouse_body == warehouse_request(lakekeeper_setup(), s3_settings())
    assert server.grants == GRANTED
    assert server.authorizations == {f"Bearer {ACCESS_TOKEN}"}
    assert server.tokens == [
        {
            "grant_type": ["client_credentials"],
            "client_id": ["lakekeeper-admin"],
            "client_secret": [CLIENT_SECRET],
            "scope": ["openid urn:zitadel:iam:org:project:id:p1:aud"],
        }
    ]


def test_lakekeeper_init_rerun_only_sends_the_key(server: FakeLakekeeper) -> None:
    """A second run sends the S3 key again, because Lakekeeper does not tell which one it has."""
    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())
    server.writes.clear()

    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    assert server.writes == [CREDENTIAL_PATH]


def test_lakekeeper_init_rotates_the_s3_key(server: FakeLakekeeper) -> None:
    """A new key of Lakekeeper replaces the one of the existing warehouse."""
    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings(key_id="GK-new", secret=NEW_S3_SECRET))

    assert server.credential == {
        "type": "s3",
        "credential-type": "access-key",
        "aws-access-key-id": "GK-new",
        "aws-secret-access-key": NEW_S3_SECRET,
    }


def test_lakekeeper_init_fails_on_refused_key(server: FakeLakekeeper, caplog: pytest.LogCaptureFixture) -> None:
    """A key that Lakekeeper refuses stops the step, and the answer that repeats it shows no secret."""
    caplog.set_level(logging.DEBUG)
    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())
    caplog.clear()
    server.fail_on = CREDENTIAL_PATH

    with pytest.raises(LakekeeperSetupError, match="storage-credential: HTTP 400") as err:
        run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    assert S3_SECRET not in str(err.value) + caplog.text
    assert "is ready" not in caplog.text


@pytest.mark.parametrize("path", ["/management/v1/warehouse", "/management/v1/permissions/warehouse/w1/assignments"])
def test_lakekeeper_init_finishes_partial_run(server: FakeLakekeeper, path: str) -> None:
    """A run that stops halfway leaves work that the next run finishes."""
    server.fail_on = path
    with pytest.raises(LakekeeperSetupError):
        run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    assert server.grants == GRANTED
    assert len(server.warehouses) == 1


def test_lakekeeper_init_removes_surplus_grants(server: FakeLakekeeper) -> None:
    """The reader loses modify, and the grants of others stay."""
    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())
    server.grants |= {(READER, "modify"), (WRITER, "ownership"), ("oidc~300", "modify")}

    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    assert server.grants == GRANTED | {("oidc~300", "modify")}


@pytest.mark.parametrize(
    ("changes", "difference"),
    [
        ({"bucket": "other"}, "ICEBERG_S3_BUCKET is 'other', the warehouse has 'iceberg'"),
        ({"prefix": "other"}, "ICEBERG_S3_PREFIX is 'other', the warehouse has 'compose'"),
        ({"prefix": ""}, "ICEBERG_S3_PREFIX is '', the warehouse has 'compose'"),
        (
            {"endpoint": "s3.test"},
            "(with ICEBERG_S3_USE_SSL) is 'http://s3.test', the warehouse has 'http://garage:3900'",
        ),
        (
            {"use_ssl": True},
            "(with ICEBERG_S3_USE_SSL) is 'https://garage:3900', the warehouse has 'http://garage:3900'",
        ),
        ({"region": "nl-ams"}, "ICEBERG_S3_REGION is 'nl-ams', the warehouse has 'garage'"),
        ({"url_style": "vhost"}, "ICEBERG_S3_URL_STYLE is 'vhost', the warehouse has 'path'"),
    ],
)
def test_lakekeeper_init_refuses_moved_warehouse(
    server: FakeLakekeeper, changes: dict[str, object], difference: str
) -> None:
    """A warehouse at another place stays as it is and keeps its key, and the error names both places."""
    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())
    server.writes.clear()

    with pytest.raises(LakekeeperSetupError) as err:
        run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings(**changes))

    assert difference in str(err.value)
    assert server.writes == []


@pytest.mark.parametrize(
    ("endpoint", "stored"),
    [("GARAGE:3900", "http://garage:3900/"), ("garage:80", "http://garage/"), ("garage", "http://garage/")],
)
def test_lakekeeper_init_reads_endpoint_as_url(server: FakeLakekeeper, endpoint: str, stored: str) -> None:
    """Upper case, the default port and the slash at the end make no other endpoint."""
    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings(endpoint=endpoint))
    server.warehouses[0]["storage-profile"]["endpoint"] = stored

    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings(endpoint=endpoint))


def test_lakekeeper_init_accepts_slashes_in_prefix(server: FakeLakekeeper) -> None:
    """The prefixes compose and /compose/ are the same place."""
    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings(prefix="/compose/"))


def test_lakekeeper_init_refuses_foreign_bootstrap(server: FakeLakekeeper) -> None:
    """A server that another identity bootstrapped stops the step before any change."""
    server.bootstrapped = True

    with pytest.raises(LakekeeperSetupError, match="bootstrapped by another identity"):
        run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    assert server.writes == []


def test_lakekeeper_init_skips_grants_under_allowall(server: FakeLakekeeper) -> None:
    """With allowall and no token, lakekeeper-init only bootstraps and makes the warehouse."""
    server.backend = "allow-all"

    run_lakekeeper_init(allowall_settings(), iceberg_settings(authorization=False, client_id=None), s3_settings())

    assert server.writes == ["/management/v1/bootstrap", "/management/v1/warehouse"]
    assert server.tokens == []
    assert server.authorizations == {None}


def test_lakekeeper_init_logs_in_under_allowall(server: FakeLakekeeper) -> None:
    """Authentication stays on when only authorization is off."""
    server.backend = "allow-all"

    run_lakekeeper_init(allowall_settings(), iceberg_settings(), s3_settings())

    assert server.authorizations == {f"Bearer {ACCESS_TOKEN}"}
    assert server.grants == set()


def test_lakekeeper_init_checks_running_backend(server: FakeLakekeeper) -> None:
    """A server that runs allowall while the settings say openfga is refused before any change."""
    server.backend = "allow-all"

    with pytest.raises(LakekeeperSetupError, match="runs with 'allowall'"):
        run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    assert server.writes == []


def test_lakekeeper_init_refuses_other_running_backend(server: FakeLakekeeper) -> None:
    """With authorization off, the running server must still have the backend of the settings."""
    server.backend = "openfga"

    with pytest.raises(LakekeeperSetupError, match="openfga"):
        run_lakekeeper_init(allowall_settings(), iceberg_settings(), s3_settings())

    assert server.writes == []


def test_lakekeeper_init_checks_backend_setting(server: FakeLakekeeper) -> None:
    """LAKEKEEPER_AUTHZ_BACKEND=allowall without the switch in srdp.toml stops before any call."""
    with pytest.raises(ValueError, match=r"\[setup.lakekeeper\] authorization"):
        run_lakekeeper_init(init_settings(LAKEKEEPER_AUTHZ_BACKEND="allowall"), iceberg_settings(), s3_settings())

    assert server.contexts == []


def test_lakekeeper_init_needs_login_with_openfga(server: FakeLakekeeper) -> None:
    """ICEBERG_AUTHORIZATION=false passes only with allowall."""
    with pytest.raises(ValueError, match="ICEBERG_AUTHORIZATION"):
        run_lakekeeper_init(init_settings(), iceberg_settings(authorization=False), s3_settings())

    assert server.contexts == []


def test_lakekeeper_init_refuses_placeholder_client(server: FakeLakekeeper) -> None:
    """A CHANGE_ME_ client ID stops lakekeeper-init and names just docker-lakekeeper."""
    with pytest.raises(ValueError, match="just docker-lakekeeper"):
        run_lakekeeper_init(
            init_settings(), iceberg_settings(client_id="CHANGE_ME_LAKEKEEPER_ADMIN_CLIENT_ID"), s3_settings()
        )

    assert server.contexts == []


@pytest.mark.parametrize("user_id", ["", "CHANGE_ME_LAKEKEEPER_READER_USER_ID"])
def test_lakekeeper_init_needs_user_ids(server: FakeLakekeeper, user_id: str) -> None:
    """A missing user ID stops the step before any call, and the error names the variable."""
    with pytest.raises(ValueError, match=r"LAKEKEEPER_READER_USER_ID.*just docker-lakekeeper"):
        run_lakekeeper_init(init_settings(LAKEKEEPER_READER_USER_ID=user_id), iceberg_settings(), s3_settings())

    assert server.contexts == []


def test_lakekeeper_init_refuses_one_user_for_both(server: FakeLakekeeper) -> None:
    """The reader and the writer need their own user, because the reader must not write."""
    with pytest.raises(ValueError, match="LAKEKEEPER_READER_USER_ID"):
        run_lakekeeper_init(init_settings(LAKEKEEPER_READER_USER_ID="100"), iceberg_settings(), s3_settings())

    assert server.contexts == []


def test_lakekeeper_init_needs_one_warehouse_name(server: FakeLakekeeper) -> None:
    """The clients must open the warehouse that the step makes."""
    with pytest.raises(ValueError, match="ICEBERG_WAREHOUSE"):
        run_lakekeeper_init(init_settings(), iceberg_settings(warehouse="other"), s3_settings())

    assert server.contexts == []


def test_lakekeeper_init_needs_url(server: FakeLakekeeper) -> None:
    """Without url in srdp.toml the error names the table."""
    setup = LakekeeperSetup(enabled=True, warehouse="lake")

    with pytest.raises(ValueError, match=r"url in \[setup.lakekeeper\]"):
        run_lakekeeper_init(init_settings(lakekeeper=setup), iceberg_settings(), s3_settings())

    assert server.contexts == []


def test_lakekeeper_init_waits_for_start(server: FakeLakekeeper) -> None:
    """A server that still starts is asked again."""
    unhealthy = urllib.error.HTTPError(f"{URL}/health", 503, "Unavailable", Message(), None)
    server.starting = [
        urllib.error.URLError(ConnectionRefusedError("refused")),
        unhealthy,
        TimeoutError(),
        http.client.RemoteDisconnected("closed"),
        HALF_ANSWER,
    ]

    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    assert server.grants == GRANTED


def test_lakekeeper_init_gives_up_waiting(server: FakeLakekeeper) -> None:
    """A server that never starts fails the step with its address."""
    server.starting = [urllib.error.URLError(ConnectionRefusedError("refused")) for _ in range(1000)]

    with pytest.raises(LakekeeperSetupError, match=r"lakekeeper\.test"):
        run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    assert server.writes == []


class HalfBody(io.BytesIO):
    """An error answer whose connection breaks halfway."""

    def read(self, *_args: object) -> bytes:  # noqa: D102
        raise HALF_ANSWER


def test_lakekeeper_init_survives_half_error(server: FakeLakekeeper) -> None:
    """An error status with a body that breaks off is a failed attempt too."""
    server.starting = [urllib.error.HTTPError(f"{URL}/health", 503, "Unavailable", Message(), HalfBody())]

    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    assert server.grants == GRANTED


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (TOKEN_URL, b'{"token": "' + ACCESS_TOKEN.encode() + b'"}'),
        (TOKEN_URL, b'{"access_token": ["' + ACCESS_TOKEN.encode() + b'"]}'),
        ("/management/v1/info", b"<html>proxy</html>"),
        ("/management/v1/warehouse", b"{}"),
        ("/management/v1/permissions/warehouse/w1/assignments", b"[]"),
    ],
)
def test_malformed_answer_is_no_config_error(server: FakeLakekeeper, path: str, body: bytes) -> None:
    """An answer in another form fails the step with its address, and does not show the answer."""
    run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())
    server.broken[path] = body

    with pytest.raises(LakekeeperSetupError, match="unexpected answer") as err:
        run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    assert path in str(err.value)
    assert ACCESS_TOKEN not in str(err.value) + str(err.value.__cause__)


def test_calls_trust_the_ca_file(server: FakeLakekeeper, monkeypatch: pytest.MonkeyPatch) -> None:
    """The token call and the management calls verify with ICEBERG_CA_CERT_FILE."""
    context = ssl.create_default_context()
    files: list[str] = []

    def create(*, cafile: str) -> ssl.SSLContext:
        files.append(cafile)
        return context

    monkeypatch.setattr("srdp.setup.lakekeeper.ssl.create_default_context", create)

    run_lakekeeper_init(init_settings(), iceberg_settings(ca_cert_file="/etc/certs/ca.pem"), s3_settings())

    assert files == ["/etc/certs/ca.pem"]
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname
    assert server.tokens
    assert all(used is context for used in server.contexts)


def test_missing_ca_file_is_named(server: FakeLakekeeper) -> None:
    """A CA file that is not there stops the step with the name of its variable."""
    with pytest.raises(ValueError, match="ICEBERG_CA_CERT_FILE"):
        run_lakekeeper_init(init_settings(), iceberg_settings(ca_cert_file="/no/such/ca.pem"), s3_settings())

    assert server.contexts == []


def test_errors_and_logs_hold_no_secret(server: FakeLakekeeper, caplog: pytest.LogCaptureFixture) -> None:
    """An answer that repeats the request shows neither the S3 secret nor the token."""
    caplog.set_level(logging.DEBUG)
    answer = server._answer

    def fail_on_create(method: str, path: str, body: dict) -> dict | None:
        if (method, path) == ("POST", "/management/v1/warehouse"):
            text = json.dumps([body, ACCESS_TOKEN]).encode()
            raise urllib.error.HTTPError(URL, 422, "Unprocessable", Message(), io.BytesIO(text))
        return answer(method, path, body)

    server._answer = fail_on_create

    with pytest.raises(LakekeeperSetupError) as err:
        run_lakekeeper_init(init_settings(), iceberg_settings(), s3_settings())

    assert "HTTP 422" in str(err.value)
    assert "GK-lakekeeper" in str(err.value)
    for secret in (S3_SECRET, ACCESS_TOKEN, CLIENT_SECRET):
        assert secret not in str(err.value) + caplog.text


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("profiles", [None, "", "s3,monitoring"])
def test_main_ends_without_lakekeeper(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, profiles: str | None
) -> None:
    """Without Lakekeeper the step succeeds, with no other setting and with values that Iceberg refuses."""
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("LAKEKEEPER_AUTHZ_BACKEND", "cedar")
    monkeypatch.setenv("ICEBERG_S3_URL_STYLE", "nonsense")
    if profiles is not None:
        monkeypatch.setenv("COMPOSE_PROFILES", profiles)

    lakekeeper.main()

    assert "Lakekeeper is off" in caplog.text


@pytest.mark.parametrize(("name", "value"), [("COMPOSE_PROFILES", "s3,iceberg"), ("SETUP_LAKEKEEPER__ENABLED", "true")])
def test_main_runs_with_lakekeeper(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    """The profile in Compose and the switch of the chart each turn the step on, as in srdp-setup."""
    monkeypatch.setenv(name, value)

    with pytest.raises(SystemExit) as exc:
        lakekeeper.main()

    assert exc.value.code == 1


def test_main_reports_config_error(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """A missing setting gives exit code 1 and one line without a secret."""
    monkeypatch.setenv("COMPOSE_PROFILES", "iceberg,s3")
    monkeypatch.setenv("ICEBERG_CLIENT_SECRET", CLIENT_SECRET)

    with pytest.raises(SystemExit) as exc:
        lakekeeper.main()

    assert exc.value.code == 1
    assert "ICEBERG_CATALOG_URL" in caplog.text
    assert CLIENT_SECRET not in caplog.text


def test_main_reports_failed_step(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """A step that fails gives exit code 1 and its message."""
    settings = (init_settings(), iceberg_settings(), s3_settings())
    for name, value in zip(("LakekeeperInitSettings", "IcebergSettings", "IcebergS3Settings"), settings, strict=True):
        monkeypatch.setattr(lakekeeper, name, lambda value=value: value)

    def fail(*_args: object) -> None:
        msg = "bootstrapped by another identity"
        raise LakekeeperSetupError(msg)

    monkeypatch.setattr(lakekeeper, "run_lakekeeper_init", fail)

    with pytest.raises(SystemExit) as exc:
        lakekeeper.main()

    assert exc.value.code == 1
    assert "bootstrapped by another identity" in caplog.text
