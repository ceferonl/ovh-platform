"""Tests for filling the integration OKMS domain."""

import logging
import urllib.error
from collections.abc import Mapping
from dataclasses import dataclass, field
from email.message import Message

import pytest

from srdp.setup import okms_integration
from srdp.setup.integration_keys import SftpPublicKeys, SoapKeystores
from srdp.setup.okms_integration import (
    COPIES,
    SFTP_PUBLIC_PATH,
    SOAP_KEYS_PATH,
    Copy,
    copy_secrets,
    fill_integration_domain,
)

READER = "srdp/srdp-ods-pg-reader"
UC3 = "srdp/srdp-uc3"
TARGET_READER = "integration/srdp-ods-pg-reader"
TARGET_UC3 = "integration/srdp-uc3"
SOURCE: dict[str, dict[str, object]] = {READER: {"password": "a"}, UC3: {"db-password": "b"}}
TWO_COPIES = (
    Copy(source=READER, keys=("password",), target=TARGET_READER),
    Copy(source=UC3, keys=("db-password",), target=TARGET_UC3),
)
GRAVITEE_KEYS = ("db-password", "admin-password", "jwt-secret", "node-password", "properties-encryption-secret")
FULL_SOURCE: dict[str, dict[str, object]] = {
    **SOURCE,
    "srdp/srdp-hr-cdc": {"password": "c"},
    "srdp/srdp-gravitee": {key: f"g-{key}" for key in GRAVITEE_KEYS},
    "srdp/srdp-uc3-sftp": {"client-private-key": "client-1", "host-private-key": "host-1"},
    "srdp/srdp-soap": {"sender-keystore-password": "sp", "truststore-password": "tp"},
    "srdp/srdp-dhi-pull": {"username": "robot", "token": "t"},
    "srdp/srdp-monitoring-write": {"password": "w"},
}


@dataclass
class FakeStore:
    """A secret store in memory that counts writes."""

    data: dict[str, dict[str, object]] = field(default_factory=dict)
    writes: list[tuple[str, str, dict[str, object]]] = field(default_factory=list)

    def read(self, path: str) -> dict[str, object] | None:
        """Return the data on a path, or None."""
        return self.data.get(path)

    def create(self, path: str, data: Mapping[str, object]) -> None:
        """Record a create."""
        self.writes.append(("create", path, dict(data)))
        self.data[path] = dict(data)

    def update(self, path: str, data: Mapping[str, object]) -> None:
        """Record an update."""
        self.writes.append(("update", path, dict(data)))
        self.data[path] = dict(data)


def test_copy_creates_missing_target() -> None:
    """Empty target gets both paths."""
    target = FakeStore()
    written = copy_secrets(FakeStore(dict(SOURCE)), target, TWO_COPIES)
    assert target.data == {TARGET_READER: {"password": "a"}, TARGET_UC3: {"db-password": "b"}}
    assert written == [TARGET_READER, TARGET_UC3]


def test_same_value_is_not_written() -> None:
    """Equal target gives no write."""
    target = FakeStore({TARGET_READER: {"password": "a"}, TARGET_UC3: {"db-password": "b"}})
    assert copy_secrets(FakeStore(dict(SOURCE)), target, TWO_COPIES) == []
    assert target.writes == []


def test_changed_source_updates_target() -> None:
    """Different target value gets an update."""
    target = FakeStore({TARGET_READER: {"password": "old"}, TARGET_UC3: {"db-password": "b"}})
    copy_secrets(FakeStore(dict(SOURCE)), target, TWO_COPIES)
    assert target.writes == [("update", TARGET_READER, {"password": "a"})]


def test_missing_source_writes_nothing() -> None:
    """Missing source path fails before any write."""
    target = FakeStore()
    with pytest.raises(ValueError, match=UC3):
        copy_secrets(FakeStore({READER: {"password": "a"}}), target, TWO_COPIES)
    assert target.writes == []


def test_missing_key_writes_nothing_and_hides_value() -> None:
    """Source without its key fails with path and key only."""
    target = FakeStore()
    with pytest.raises(ValueError, match="db-password") as err:
        copy_secrets(FakeStore({READER: {"password": "a"}, UC3: {"other": "secret-x"}}), target, TWO_COPIES)
    assert "secret-x" not in str(err.value)
    assert target.writes == []


def test_non_string_value_writes_nothing() -> None:
    """Source key with a non-string value fails with path and key only."""
    target = FakeStore()
    with pytest.raises(TypeError, match=f"{UC3}.*db-password") as err:
        copy_secrets(
            FakeStore({READER: {"password": "a"}, UC3: {"db-password": {"x": "secret-y"}}}), target, TWO_COPIES
        )
    assert "secret-y" not in str(err.value)
    assert target.writes == []


def test_copy_logs_no_value(caplog: pytest.LogCaptureFixture) -> None:
    """Log holds the target path of every copy, and no value."""
    source = {path: {key: f"value-of-{path}-{key}" for key in data} for path, data in FULL_SOURCE.items()}
    with caplog.at_level(logging.INFO):
        copy_secrets(FakeStore({path: dict(data) for path, data in source.items()}), FakeStore(), COPIES)
    assert [item.target for item in COPIES if item.target not in caplog.text] == []
    assert "value-of-" not in caplog.text


def test_copy_groups_keys_per_target() -> None:
    """Each target gets all its keys in one write, and no other key of the source."""
    source = FakeStore({**FULL_SOURCE, READER: {"password": "a", "extra": "x"}})
    target = FakeStore()
    copy_secrets(source, target, COPIES)
    assert target.writes == [
        ("create", TARGET_READER, {"password": "a"}),
        ("create", TARGET_UC3, {"db-password": "b"}),
        ("create", "integration/srdp-hr-cdc", {"password": "c"}),
        ("create", "integration/srdp-gravitee", {key: f"g-{key}" for key in GRAVITEE_KEYS}),
        ("create", "integration/srdp-uc3-sftp", {"client-private-key": "client-1", "host-private-key": "host-1"}),
        ("create", "integration/srdp-soap", {"sender-keystore-password": "sp", "truststore-password": "tp"}),
        ("create", "integration/dhi-pull", {"username": "robot", "token": "t"}),
        ("create", "integration/monitoring-write", {"password": "w"}),
    ]


def test_changed_key_replaces_target_path() -> None:
    """One changed key rewrites the target with every copied key and drops the others."""
    copies = (Copy(source="srdp/srdp-dhi-pull", keys=("username", "token"), target="integration/dhi-pull"),)
    target = FakeStore({"integration/dhi-pull": {"username": "robot", "token": "old", "extra": "x"}})
    copy_secrets(FakeStore(dict(FULL_SOURCE)), target, copies)
    assert target.writes == [("update", "integration/dhi-pull", {"username": "robot", "token": "t"})]


@pytest.fixture
def soap_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Replace the key tools and record the passwords of each new set of keystores."""
    calls: list[tuple[str, str]] = []

    def keystores(sender_password: str, trust_password: str) -> SoapKeystores:
        calls.append((sender_password, trust_password))
        return SoapKeystores(sender_p12="s", untrusted_p12="u", truststore_p12="t")

    monkeypatch.setattr(okms_integration, "soap_keystores", keystores)
    monkeypatch.setattr(
        okms_integration,
        "sftp_public_keys",
        lambda host, client: SftpPublicKeys(known_hosts=f"pub {host}", authorized_keys=f"pub {client}"),
    )
    return calls


def test_fill_writes_keys_on_empty_domain(soap_calls: list[tuple[str, str]]) -> None:
    """An empty domain gets the copies, the public SFTP keys and the keystores."""
    target = FakeStore()
    fill_integration_domain(FakeStore(dict(FULL_SOURCE)), target)
    assert set(target.data) == {item.target for item in COPIES} | {SFTP_PUBLIC_PATH, SOAP_KEYS_PATH}
    assert target.data["integration/srdp-uc3-sftp-public"] == {
        "known-hosts": "pub host-1",
        "authorized-keys": "pub client-1",
    }
    assert target.data["integration/srdp-soap-keys"] == {"sender-p12": "s", "untrusted-p12": "u", "truststore-p12": "t"}
    assert soap_calls == [("sp", "tp")]


def test_soap_keys_stay_when_present(soap_calls: list[tuple[str, str]]) -> None:
    """Existing keystores are neither made again nor written."""
    target = FakeStore({SOAP_KEYS_PATH: {"sender-p12": "old"}})
    fill_integration_domain(FakeStore(dict(FULL_SOURCE)), target)
    assert target.data[SOAP_KEYS_PATH] == {"sender-p12": "old"}
    assert soap_calls == []


def test_second_fill_writes_nothing(soap_calls: list[tuple[str, str]]) -> None:
    """A rerun with the same source writes nothing."""
    target = FakeStore()
    fill_integration_domain(FakeStore(dict(FULL_SOURCE)), target)
    target.writes.clear()
    fill_integration_domain(FakeStore(dict(FULL_SOURCE)), target)
    assert target.writes == []


def test_public_keys_rewrite_on_change(soap_calls: list[tuple[str, str]]) -> None:
    """A new host key in the source updates the public keys."""
    target = FakeStore()
    fill_integration_domain(FakeStore(dict(FULL_SOURCE)), target)
    target.writes.clear()
    new_keys: dict[str, object] = {"client-private-key": "client-1", "host-private-key": "host-2"}
    fill_integration_domain(FakeStore({**FULL_SOURCE, "srdp/srdp-uc3-sftp": new_keys}), target)
    assert target.writes == [
        ("update", "integration/srdp-uc3-sftp", new_keys),
        ("update", SFTP_PUBLIC_PATH, {"known-hosts": "pub host-2", "authorized-keys": "pub client-1"}),
    ]


@pytest.mark.parametrize("path", [item.source for item in COPIES])
def test_failed_read_writes_nothing(soap_calls: list[tuple[str, str]], path: str) -> None:
    """A source path without its last key fails before any write, with only names in the message."""
    broken = dict(list(FULL_SOURCE[path].items())[:-1])
    key = list(FULL_SOURCE[path])[-1]
    target = FakeStore()
    with pytest.raises(ValueError, match=f"{path} has no key {key}"):
        fill_integration_domain(FakeStore({**FULL_SOURCE, path: broken}), target)
    assert target.writes == []


def test_failed_key_tool_writes_nothing(soap_calls: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch) -> None:
    """An OpenSSL that is too old stops before any write."""

    def too_old(_sender: str, _trust: str) -> SoapKeystores:
        msg = "OpenSSL 3.0"
        raise RuntimeError(msg)

    monkeypatch.setattr(okms_integration, "soap_keystores", too_old)
    target = FakeStore()
    with pytest.raises(RuntimeError, match=r"OpenSSL 3\.0"):
        fill_integration_domain(FakeStore(dict(FULL_SOURCE)), target)
    assert target.writes == []


def test_main_fills_integration_store(soap_calls: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch) -> None:
    """Main reads the data-platform domain and writes only to the integration domain."""
    names = ("OVH_CLIENT_ID", "OVH_CLIENT_SECRET", "OKMS_ID", "INTEGRATION_OKMS_ID")
    for name in (*names, "OKMS_REST_ENDPOINT", "INTEGRATION_OKMS_REST_ENDPOINT"):
        monkeypatch.setenv(name, name.lower())
    source, target = FakeStore(dict(FULL_SOURCE)), FakeStore()
    stores = {("okms_rest_endpoint", "okms_id"): source}
    stores["integration_okms_rest_endpoint", "integration_okms_id"] = target
    monkeypatch.setattr(okms_integration, "fetch_token", lambda *_a: "tok")
    monkeypatch.setattr(okms_integration, "OkmsClient", lambda endpoint, okms_id, _token: stores[endpoint, okms_id])
    okms_integration.main([])
    assert source.writes == []
    assert {SFTP_PUBLIC_PATH, SOAP_KEYS_PATH} < set(target.data)


HR_CDC = "srdp/srdp-hr-cdc"


def _source_without(path: str) -> FakeStore:
    return FakeStore({key: value for key, value in FULL_SOURCE.items() if key != path})


def test_absent_optional_source_is_skipped(soap_calls: list[tuple[str, str]], caplog: pytest.LogCaptureFixture) -> None:
    """Without the hr_cdc path the other targets are written, with one warning that names both paths."""
    target = FakeStore()
    with caplog.at_level(logging.INFO):
        fill_integration_domain(_source_without(HR_CDC), target)
    expected = {item.target for item in COPIES} | {SFTP_PUBLIC_PATH, SOAP_KEYS_PATH}
    assert set(target.data) == expected - {"integration/srdp-hr-cdc"}
    (warning,) = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert HR_CDC in warning
    assert "integration/srdp-hr-cdc" in warning


@pytest.mark.parametrize("path", [path for path in FULL_SOURCE if path != HR_CDC])
def test_absent_required_source_writes_nothing(soap_calls: list[tuple[str, str]], path: str) -> None:
    """Every path except hr_cdc is required."""
    target = FakeStore()
    with pytest.raises(ValueError, match=path):
        fill_integration_domain(_source_without(path), target)
    assert target.writes == []


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.HTTPError("https://okms.example", 403, "Forbidden", Message(), None),
        urllib.error.HTTPError("https://okms.example", 503, "Unavailable", Message(), None),
        urllib.error.URLError("no route"),
    ],
    ids=["403", "503", "network"],
)
def test_optional_read_error_writes_nothing(
    soap_calls: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch, error: urllib.error.URLError
) -> None:
    """A failed read of the optional path is no missing path."""
    source, target = FakeStore(dict(FULL_SOURCE)), FakeStore()

    def read(path: str) -> dict[str, object] | None:
        if path == HR_CDC:
            raise error
        return source.data.get(path)

    monkeypatch.setattr(source, "read", read)
    with pytest.raises(urllib.error.URLError) as err:
        fill_integration_domain(source, target)
    assert err.value is error
    assert target.writes == []
