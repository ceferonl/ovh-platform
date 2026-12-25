"""Tests for filling OVHcloud Secret Manager with the platform secrets, the OpenTofu paths and the DNS key."""

import io
import json
import logging
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from email.message import Message
from pathlib import Path

import pytest
from tests.setup.conftest import ENDPOINT, OKMS_ID, TOKEN, FakeUrlopen, client, secret_url

from srdp.setup import okms_secrets
from srdp.setup.local_secrets import load_secrets
from srdp.setup.okms_secrets import (
    DHI_PATH,
    DNS_PATH,
    ENTRA_PATH,
    LAKE_SERVICES,
    LAKEKEEPER_SECRETS,
    OPTIONAL_TOFU_PATHS,
    REQUIRED_TOFU_PATHS,
    SKIPPED_KEYS,
    SKIPPED_SECRETS,
    TOKEN_URL,
    fetch_token,
    platform_secrets,
    put_data,
    read_dhi_file,
    read_dns_key,
    read_entra_files,
    read_tofu_secrets,
    run,
    sync_platform_secrets,
)

SKIPPED_PATHS = {f"srdp/{secret}" for secret in SKIPPED_SECRETS}
DNS_KEY = {"client-id": "dns-id-x", "client-secret": "dns-secret-x"}
ENTRA = {"tenant-id": "t1", "client-id": "e1", "client-secret": "s3cr3t", "hr-demo-user": "hr-demo@tenant.test"}
FILES = {DNS_PATH: DNS_KEY, ENTRA_PATH: ENTRA}
WRITES = {"create", "update"}
JWT_PATH = "srdp/srdp-openmetadata-jwt"
SHARED_S3_PATHS = {"srdp/srdp-ducklake-s3-writer", "srdp/srdp-ducklake-s3-reader"}
TOFU: dict[str, dict[str, object]] = {
    "srdp/srdp-postgres": {"password": "tofu-pw", "username": "avnadmin", "host": "pg.example.test"},
    "srdp/postgres-ca": {"ca.crt": "tofu-ca"},
    "srdp/srdp-ducklake-s3-writer": {"key-id": "w-id", "secret": "w-secret"},
    "srdp/srdp-ducklake-s3-reader": {"key-id": "r-id", "secret": "r-secret"},
    "srdp/srdp-chart-values": {"postgres-host": "pg.example.test", "postgres-port": 20184},
    **{f"srdp/srdp-ducklake-s3-{name}": {"key-id": f"{name}-id", "secret": f"{name}-secret"} for name in LAKE_SERVICES},
    "mesh/routes": {"routes": ["10.10.0.0/20"], "ops_lb_ip": "10.10.15.254"},
}


@dataclass
class FakeStore:
    """A Secret Manager in memory that records every call."""

    data: dict[str, dict[str, object]]
    fail_on: str | None = None
    calls: list[tuple[str, str, Mapping[str, object] | None]] = field(default_factory=list)

    def read(self, path: str) -> dict[str, object] | None:
        """Return a copy of the data on a path, or raise 403 on the failing path."""
        self.calls.append(("read", path, None))
        if path == self.fail_on:
            raise urllib.error.HTTPError(path, 403, "Forbidden", Message(), None)
        return dict(self.data[path]) if path in self.data else None

    def create(self, path: str, data: Mapping[str, object]) -> None:
        """Store the data on a new path."""
        self.calls.append(("create", path, data))
        self.data[path] = dict(data)

    def update(self, path: str, data: Mapping[str, object]) -> None:
        """Replace the data on a path."""
        self.calls.append(("update", path, data))
        self.data[path] = dict(data)

    def writes(self) -> list[tuple[str, str, Mapping[str, object] | None]]:
        """Return the create and update calls."""
        return [call for call in self.calls if call[0] in WRITES]


def test_skips_tofu_garage_and_oidc() -> None:
    """platform_secrets drops the OpenTofu, Garage and OIDC client keys and keeps cookie-secret."""
    kept = {(s.secret, s.key) for s in platform_secrets(load_secrets())}
    assert not {s for s, _ in kept} & SKIPPED_SECRETS
    assert not kept & SKIPPED_KEYS
    assert ("srdp-oauth2-proxy", "cookie-secret") in kept


def test_skips_lakekeeper() -> None:
    """Pad C runs DuckLake, so Secret Manager gets no Secret of Lakekeeper, OpenFGA or the Iceberg bucket."""
    declared = {s.secret for s in load_secrets()}
    kept = {s.secret for s in platform_secrets(load_secrets())}
    assert declared >= LAKEKEEPER_SECRETS
    assert not kept & LAKEKEEPER_SECRETS
    assert not [name for name in kept if re.search("lakekeeper|openfga|iceberg", name)]


def test_keeps_existing_value() -> None:
    """An existing key keeps its value and only the missing keys are added."""
    store = FakeStore({"srdp/srdp-zitadel": {"masterkey": "kept"}})
    sync_platform_secrets(store, load_secrets())
    assert store.data["srdp/srdp-zitadel"]["masterkey"] == "kept"
    assert {"db-password", "admin-password"} <= set(store.data["srdp/srdp-zitadel"])
    assert ("update", "srdp/srdp-zitadel") in {(call, path) for call, path, _ in store.writes()}


def test_complete_secret_is_not_written() -> None:
    """A second run writes nothing."""
    store = FakeStore({})
    first = sync_platform_secrets(store, load_secrets())
    writes = len(store.writes())
    assert first
    assert sync_platform_secrets(store, load_secrets()) == []
    assert len(store.writes()) == writes


def test_skipped_paths_are_never_touched() -> None:
    """No call reads or writes srdp-postgres, srdp-ducklake-s3-*, srdp-garage or the OIDC keys."""
    store = FakeStore({})
    sync_platform_secrets(store, load_secrets())
    assert not {path for _, path, _ in store.calls} & SKIPPED_PATHS
    assert {"client-id", "client-secret"}.isdisjoint(store.data["srdp/srdp-oauth2-proxy"])


def test_backup_key_is_no_platform_secret() -> None:
    """The key of the backup bucket comes from OpenTofu, so Secret Manager gets no value for it."""
    assert "srdp-backup-s3-writer" not in {s.secret for s in platform_secrets(load_secrets())}


@pytest.mark.parametrize("fail_on", ["srdp/srdp-oauth2-proxy", DNS_PATH, ENTRA_PATH, "srdp/postgres-ca"])
def test_read_error_writes_nothing(fail_on: str) -> None:
    """A failing read on a platform, OpenTofu or DNS path stops run before any write."""
    store = FakeStore({}, fail_on=fail_on)
    with pytest.raises(urllib.error.HTTPError):
        run(store, load_secrets(), FILES, TOFU)
    assert not store.writes()


def test_dns_key_of_own_env_only(tmp_path: Path) -> None:
    """With dev and stage lines in the file, only the dev values reach the store."""
    dns_file = tmp_path / "dns.secrets"
    dns_file.write_text(
        "DNS_DEV_CLIENT_ID=dev-id\nDNS_DEV_CLIENT_SECRET=dev-secret\n"
        "DNS_STAGE_CLIENT_ID=stage-id\nDNS_STAGE_CLIENT_SECRET=stage-secret\n"
    )
    store = FakeStore({})
    put_data(store, DNS_PATH, read_dns_key(dns_file, "dev"))
    assert store.data == {DNS_PATH: {"client-id": "dev-id", "client-secret": "dev-secret"}}
    assert "stage" not in repr(store.calls)


def test_dns_key_overwrites() -> None:
    """An older DNS key in the store is replaced by the value from the hub file."""
    store = FakeStore({DNS_PATH: {"client-id": "old-id", "client-secret": "old-secret"}})
    put_data(store, DNS_PATH, DNS_KEY)
    assert store.data[DNS_PATH] == DNS_KEY
    assert [call for call, _, _ in store.writes()] == ["update"]


def test_same_dns_key_is_not_written() -> None:
    """A DNS key that equals the stored one gives no write."""
    store = FakeStore({DNS_PATH: dict(DNS_KEY)})
    put_data(store, DNS_PATH, DNS_KEY)
    assert not store.writes()


def test_missing_dns_key_fails(tmp_path: Path) -> None:
    """A file without the env lines raises with the key name and no value."""
    dns_file = tmp_path / "dns.secrets"
    dns_file.write_text("DNS_DEV_CLIENT_ID=dev-id\nDNS_STAGE_CLIENT_SECRET=stage-secret\n")
    with pytest.raises(ValueError, match="DNS_DEV_CLIENT_SECRET") as raised:
        read_dns_key(dns_file, "dev")
    assert "dev-id" not in str(raised.value)
    assert "stage-secret" not in str(raised.value)


def test_read_returns_none_on_404(fake_urlopen: FakeUrlopen) -> None:
    """OkmsClient.read gives None for 404 and sends the Bearer token to the v2 path."""
    url = secret_url("srdp/srdp-zitadel", "?includeData=true")
    fake_urlopen.routes[url] = (404, b"{}")
    assert client(fake_urlopen).read("srdp/srdp-zitadel") is None
    (request,) = fake_urlopen.requests
    assert request.get_method() == "GET"
    assert request.get_header("Authorization") == f"Bearer {TOKEN}"


def test_read_encodes_slash_in_path(fake_urlopen: FakeUrlopen) -> None:
    """OkmsClient.read sends a slash in the path as %2F, because the API router 404s on a raw slash."""
    url = f"{ENDPOINT}/api/{OKMS_ID}/v2/secret/srdp%2Fsrdp-zitadel?includeData=true"
    fake_urlopen.routes[url] = (200, json.dumps({"version": {"data": {"masterkey": "kept"}}}).encode())
    assert client(fake_urlopen).read("srdp/srdp-zitadel") == {"masterkey": "kept"}


def test_read_returns_version_data(fake_urlopen: FakeUrlopen) -> None:
    """OkmsClient.read gives the data of the current version for 200."""
    body = {"path": "srdp/srdp-zitadel", "version": {"id": 1, "data": {"masterkey": "kept"}}}
    fake_urlopen.routes[secret_url("srdp/srdp-zitadel", "?includeData=true")] = (200, json.dumps(body).encode())
    assert client(fake_urlopen).read("srdp/srdp-zitadel") == {"masterkey": "kept"}


@pytest.mark.parametrize("status", [403, 500])
def test_read_raises_on_403(fake_urlopen: FakeUrlopen, status: int) -> None:
    """Any status other than 200 and 404 raises urllib.error.HTTPError."""
    fake_urlopen.routes[secret_url("srdp/srdp-zitadel", "?includeData=true")] = (status, b"{}")
    with pytest.raises(urllib.error.HTTPError):
        client(fake_urlopen).read("srdp/srdp-zitadel")


def test_create_posts_path_and_data(fake_urlopen: FakeUrlopen) -> None:
    """OkmsClient.create POSTs the path and the data as the first version."""
    fake_urlopen.routes[f"{ENDPOINT}/api/{OKMS_ID}/v2/secret"] = (201, b"{}")
    client(fake_urlopen).create("srdp/srdp-zitadel", {"masterkey": "x"})
    (request,) = fake_urlopen.requests
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == f"Bearer {TOKEN}"
    assert isinstance(request.data, bytes)
    assert json.loads(request.data) == {"path": "srdp/srdp-zitadel", "version": {"data": {"masterkey": "x"}}}


def test_update_creates_new_version(fake_urlopen: FakeUrlopen) -> None:
    """OkmsClient.update sends the full data to the version endpoint of the path."""
    fake_urlopen.routes[secret_url("srdp/srdp-zitadel", "/version")] = (200, b"{}")
    client(fake_urlopen).update("srdp/srdp-zitadel", {"masterkey": "x", "db-password": "y"})
    (request,) = fake_urlopen.requests
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == f"Bearer {TOKEN}"
    assert isinstance(request.data, bytes)
    assert json.loads(request.data) == {"data": {"masterkey": "x", "db-password": "y"}}


def test_fetch_token_uses_client_credentials(fake_urlopen: FakeUrlopen) -> None:
    """fetch_token POSTs the client credentials with scope all and gives the access token."""
    fake_urlopen.routes[TOKEN_URL] = (200, b'{"access_token": "at-x", "token_type": "Bearer"}')
    assert fetch_token("cid", "csecret", fake_urlopen) == "at-x"
    (request,) = fake_urlopen.requests
    assert request.get_method() == "POST"
    assert isinstance(request.data, bytes)
    form = urllib.parse.parse_qs(request.data.decode())
    assert form == {
        "grant_type": ["client_credentials"],
        "client_id": ["cid"],
        "client_secret": ["csecret"],
        "scope": ["all"],
    }


def test_run_returns_written_paths() -> None:
    """Run writes every platform, OpenTofu and DNS path, and returns them."""
    store = FakeStore({})
    written = run(store, load_secrets(), FILES, TOFU)
    assert set(written) == {path for _, path, _ in store.writes()}
    assert DNS_PATH in written


def test_log_names_no_value(caplog: pytest.LogCaptureFixture) -> None:
    """Run logs paths and key names, never a generated or DNS value."""
    store = FakeStore({})
    with caplog.at_level(logging.INFO):
        run(store, load_secrets(), FILES, TOFU)
    assert "srdp/srdp-zitadel" in caplog.text
    assert "masterkey" in caplog.text
    assert "s3cr3t" not in caplog.text
    values = {str(value) for data in store.data.values() for value in data.values()}
    assert values
    assert not [value for value in values if value in caplog.text]


def test_run_creates_tofu_paths() -> None:
    """With an empty store, run creates every OpenTofu path with its exact data."""
    store = FakeStore({})
    written = run(store, load_secrets(), FILES, TOFU)
    assert {path: store.data[path] for path in TOFU} == TOFU
    assert set(TOFU) <= set(written)


def test_run_replaces_stale_tofu_path() -> None:
    """A path with other data and an old field gets the full new data."""
    store = FakeStore({"srdp/postgres-ca": {"ca.crt": "old", "old-field": "x"}})
    run(store, load_secrets(), FILES, TOFU)
    assert store.data["srdp/postgres-ca"] == {"ca.crt": "tofu-ca"}
    assert ("update", "srdp/postgres-ca") in {(call, path) for call, path, _ in store.writes()}


def test_second_run_writes_nothing() -> None:
    """A run with unchanged values, also a number and a list, writes no new version."""
    store = FakeStore({})
    run(store, load_secrets(), FILES, TOFU)
    writes = len(store.writes())
    assert run(store, load_secrets(), FILES, TOFU) == []
    assert len(store.writes()) == writes


def test_read_tofu_secrets_accepts_no_mesh() -> None:
    """The JSON without mesh/routes is valid, because the router is optional."""
    data = {path: value for path, value in TOFU.items() if path != "mesh/routes"}
    assert read_tofu_secrets(json.dumps(data)) == data


def test_hr_cdc_path_is_optional() -> None:
    """srdp/srdp-hr-cdc is written when present and its absence is no error."""
    data = {**TOFU, "srdp/srdp-hr-cdc": {"password": "synthetic"}}
    assert read_tofu_secrets(json.dumps(data)) == data
    assert "srdp/srdp-hr-cdc" not in read_tofu_secrets(json.dumps(TOFU))


def test_shared_s3_paths_are_optional() -> None:
    """The JSON of stage and prod has no shared writer or reader key, and that is valid."""
    data = {path: value for path, value in TOFU.items() if path not in SHARED_S3_PATHS}
    assert read_tofu_secrets(json.dumps(data)) == data


@pytest.mark.parametrize(
    ("text", "match"),
    [
        (json.dumps({p: d for p, d in TOFU.items() if p != "srdp/postgres-ca"}), "srdp/postgres-ca"),
        (json.dumps({p: d for p, d in TOFU.items() if p != "srdp/srdp-ducklake-s3-hr"}), "srdp/srdp-ducklake-s3-hr"),
        (json.dumps({**TOFU, "srdp/srdp-zitadel": {"masterkey": "leak"}}), "srdp/srdp-zitadel"),
        (json.dumps({**TOFU, "srdp/postgres-ca": {}}), "srdp/postgres-ca"),
        (json.dumps({**TOFU, "srdp/postgres-ca": {"ca.crt": None}}), "srdp/postgres-ca"),
        (json.dumps({**TOFU, "srdp/postgres-ca": "x"}), "srdp/postgres-ca"),
        ("[]", "okms_secrets"),
        ("", "okms_secrets"),
        ('{"leak', "okms_secrets"),
    ],
)
def test_read_tofu_secrets_rejects(text: str, match: str) -> None:
    """A missing, unknown or empty path, a null value or broken JSON raises without a value."""
    with pytest.raises(ValueError, match=match) as raised:
        read_tofu_secrets(text)
    assert "leak" not in str(raised.value)
    assert "tofu-pw" not in str(raised.value)


def test_tofu_paths_miss_platform_paths() -> None:
    """No OpenTofu or DNS path is also a platform path."""
    tofu_paths = REQUIRED_TOFU_PATHS | OPTIONAL_TOFU_PATHS | {DNS_PATH}
    assert tofu_paths.isdisjoint(okms_secrets._platform_paths(load_secrets()))


def test_read_returns_number_and_list(fake_urlopen: FakeUrlopen) -> None:
    """OkmsClient.read gives a number and a list as stored."""
    data = {"postgres-port": 20184, "routes": ["10.10.0.0/20"]}
    fake_urlopen.routes[secret_url("mesh/routes", "?includeData=true")] = (
        200,
        json.dumps({"version": {"data": data}}).encode(),
    )
    assert client(fake_urlopen).read("mesh/routes") == data


def test_main_rejects_stdin_before_token(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Broken JSON on stdin raises before main asks for a token."""
    dns_file = tmp_path / "dns.secrets"
    dns_file.write_text("DNS_DEV_CLIENT_ID=dev-id\nDNS_DEV_CLIENT_SECRET=dev-secret\n")
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"leak'))

    def no_token(*_: object) -> str:
        msg = "fetch_token was called"
        raise AssertionError(msg)

    monkeypatch.setattr(okms_secrets, "fetch_token", no_token)
    with pytest.raises(ValueError, match="okms_secrets"):
        okms_secrets.main(
            [
                "dev",
                str(dns_file),
                *(str(tmp_path / name) for name in ("entra.secrets", "entra-user.secrets", "dhi.secrets")),
            ]
        )


def _entra_files(tmp_path: Path, user_line: str = "ENTRA_USER_HR_DEMO=hr-demo@tenant.test\n") -> tuple[Path, Path]:
    entra = tmp_path / "entra.secrets"
    entra.write_text("ENTRA_TENANT_ID=t1\nENTRA_CLIENT_ID_ZITADEL=e1\nENTRA_CLIENT_SECRET_ZITADEL=s3cr3t\n")
    user = tmp_path / "entra-user.secrets"
    user.write_text(user_line)
    return entra, user


def test_entra_files_give_all_fields(tmp_path: Path) -> None:
    """Both files give the four fields of srdp-entra."""
    assert read_entra_files(*_entra_files(tmp_path)) == ENTRA


def test_entra_quoted_value_loses_quotes(tmp_path: Path) -> None:
    """A quoted ENTRA_USER_HR_DEMO is stored without its quotes."""
    values = read_entra_files(*_entra_files(tmp_path, 'ENTRA_USER_HR_DEMO="hr-demo@tenant.test"\n'))
    assert values["hr-demo-user"] == "hr-demo@tenant.test"


def test_main_rejects_missing_entra_file_before_token(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A missing entra.secrets raises with its name before main asks for a token."""
    dns_file = tmp_path / "dns.secrets"
    dns_file.write_text("DNS_DEV_CLIENT_ID=dev-id\nDNS_DEV_CLIENT_SECRET=dev-secret\n")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(TOFU)))
    calls: list[object] = []
    monkeypatch.setattr(okms_secrets, "fetch_token", lambda *args: calls.append(args) or "token")
    user_file = tmp_path / "entra-user.secrets"
    user_file.write_text("ENTRA_USER_HR_DEMO=hr-demo@tenant.test\n")
    with pytest.raises(ValueError, match=r"entra\.secrets missing"):
        okms_secrets.main(
            ["dev", str(dns_file), str(tmp_path / "entra.secrets"), str(user_file), str(tmp_path / "dhi.secrets")]
        )
    assert calls == []


def test_entra_empty_key_names_key(tmp_path: Path) -> None:
    """An empty ENTRA_USER_HR_DEMO raises with the key and no secret value."""
    with pytest.raises(ValueError, match="ENTRA_USER_HR_DEMO") as err:
        read_entra_files(*_entra_files(tmp_path, "ENTRA_USER_HR_DEMO=\n"))
    assert "s3cr3t" not in str(err.value)


@pytest.mark.parametrize("name", ["entra.secrets", "entra-user.secrets"])
def test_entra_missing_file_names_file(tmp_path: Path, name: str) -> None:
    """A missing Entra file raises with its name."""
    files = _entra_files(tmp_path)
    (tmp_path / name).unlink()
    with pytest.raises(ValueError, match=name):
        read_entra_files(*files)


def test_run_writes_entra_path() -> None:
    """Run writes srdp-entra with its four fields."""
    store = FakeStore({})
    written = run(store, load_secrets(), FILES, TOFU)
    assert ENTRA_PATH in written
    assert store.data[ENTRA_PATH] == ENTRA


def test_read_dhi_file_maps_fields(tmp_path: Path) -> None:
    """The local file gives the user name and the token under their OKMS field names."""
    file = tmp_path / "dhi.secrets"
    file.write_text("DHI_USERNAME=robot\nDHI_TOKEN=synthetic-token\n")
    assert read_dhi_file(file) == {"username": "robot", "token": "synthetic-token"}


@pytest.mark.parametrize("text", ["DHI_USERNAME=robot\n", "DHI_USERNAME=robot\nDHI_TOKEN=\n"])
def test_read_dhi_file_names_missing_key(tmp_path: Path, text: str) -> None:
    """A missing or empty token fails with the key and the file, without a value."""
    file = tmp_path / "dhi.secrets"
    file.write_text(text)
    with pytest.raises(ValueError, match="DHI_TOKEN missing in") as error:
        read_dhi_file(file)
    assert "robot" not in str(error.value)


def test_read_dhi_file_names_missing_file(tmp_path: Path) -> None:
    """A missing dhi.secrets raises with its name."""
    with pytest.raises(ValueError, match=r"dhi\.secrets missing"):
        read_dhi_file(tmp_path / "dhi.secrets")


def test_main_writes_dhi_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Main reads the fifth argument and writes its values to srdp-dhi-pull."""
    dns_file = tmp_path / "dns.secrets"
    dns_file.write_text("DNS_DEV_CLIENT_ID=dev-id\nDNS_DEV_CLIENT_SECRET=dev-secret\n")
    dhi_file = tmp_path / "dhi.secrets"
    dhi_file.write_text("DHI_USERNAME=robot\nDHI_TOKEN=synthetic-token\n")
    store = FakeStore({})
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(TOFU)))
    monkeypatch.setattr(okms_secrets, "fetch_token", lambda *_: "token")
    monkeypatch.setattr(okms_secrets, "OkmsClient", lambda *_: store)
    for name in ("OVH_CLIENT_ID", "OVH_CLIENT_SECRET", "OKMS_REST_ENDPOINT", "OKMS_ID"):
        monkeypatch.setenv(name, "x")
    okms_secrets.main(["dev", str(dns_file), *map(str, _entra_files(tmp_path)), str(dhi_file)])
    assert store.data[DHI_PATH] == {"username": "robot", "token": "synthetic-token"}


def test_pair_is_kept() -> None:
    """A stored key pair stays as it is."""
    pair: dict[str, object] = {"private_key.der": "a", "public_key.der": "b"}
    store = FakeStore({JWT_PATH: dict(pair)})
    sync_platform_secrets(store, load_secrets())
    assert store.data[JWT_PATH] == pair


@pytest.mark.parametrize("half", ["private_key.der", "public_key.der"])
def test_half_pair_writes_nothing(half: str) -> None:
    """One half of the key pair stops the run before any write and names the path."""
    store = FakeStore({JWT_PATH: {half: "a"}})
    with pytest.raises(ValueError, match="srdp-openmetadata-jwt"):
        sync_platform_secrets(store, load_secrets())
    assert not store.writes()
