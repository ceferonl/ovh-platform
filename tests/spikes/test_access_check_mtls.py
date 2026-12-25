# SPDX-License-Identifier: MPL-2.0
"""Spike #394: the mTLS access check mirrors srdp.events.access_check."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from srdp.events import access_check as eac
from srdp.events import model as events

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "docs" / "research" / "2026-12-24-strimzi-profiel-ovhcloud" / "access_check_mtls.py"


@pytest.fixture(scope="module")
def mtls() -> ModuleType:
    """The mTLS access check module."""
    spec = importlib.util.spec_from_file_location("strimzi_profile_access_check_mtls", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_constants_match_access_check(mtls: ModuleType) -> None:
    """The mTLS check uses the same group, topic and expected error codes as srdp.events.access_check."""
    assert mtls.CHECK_GROUP == eac.CHECK_GROUP
    assert mtls.PUBLISH_DENIED == eac.PUBLISH_DENIED
    assert mtls.GROUP_DENIED == eac.GROUP_DENIED
    assert mtls.TOPIC == events.TOPIC


def test_cert_denied_covers_tls_errors(mtls: ModuleType) -> None:
    """CERT_DENIED holds _SSL and _TRANSPORT."""
    assert {mtls.KafkaError._SSL, mtls.KafkaError._TRANSPORT} <= mtls.CERT_DENIED


def test_ssl_config_has_no_sasl(mtls: ModuleType) -> None:
    """The client config uses SSL with a PKCS12 keystore and no sasl key."""
    settings = mtls.CheckSettings(bootstrap="kafka.example:9094", keystore_password="x", secrets_dir=Path("/s"))  # noqa: S106
    config = mtls.ssl_config(settings, "subscriber")
    assert config["security.protocol"] == "SSL"
    assert config["ssl.keystore.location"] == "/s/subscriber.p12"
    assert config["ssl.keystore.password"] == "x"
    assert not [key for key in config if key.startswith("sasl")]


def test_code_names_lists_distinct_names(mtls: ModuleType) -> None:
    """code_names names each error code once, in order of first sight."""
    codes = [mtls.KafkaError._SSL, mtls.KafkaError._TRANSPORT, mtls.KafkaError._SSL]
    assert mtls.code_names(codes) == "_SSL, _TRANSPORT"


def test_code_names_of_no_codes(mtls: ModuleType) -> None:
    """code_names returns none for an empty list."""
    assert mtls.code_names([]) == "none"


def test_verdict_passes_on_expected_code(mtls: ModuleType) -> None:
    """_verdict gives no reason when one of the codes is expected."""
    codes = [mtls.KafkaError._ALL_BROKERS_DOWN, mtls.KafkaError.GROUP_AUTHORIZATION_FAILED]
    assert mtls._verdict(codes, mtls.GROUP_DENIED, "no group authorization failure") == (None, codes)


@pytest.mark.parametrize(("codes", "names"), [(["_TIMED_OUT"], "_TIMED_OUT"), ([], "none")], ids=["other", "no-code"])
def test_verdict_fails_without_expected_code(mtls: ModuleType, codes: list[str], names: str) -> None:
    """_verdict gives a reason with the codes it saw when no code is expected."""
    values = [getattr(mtls.KafkaError, code) for code in codes]
    reason, seen = mtls._verdict(values, mtls.GROUP_DENIED, "no group authorization failure")
    assert reason == f"no group authorization failure; error codes seen: {names}"
    assert seen == values


CHECKS = ("check_subscriber_cannot_publish", "check_foreign_group_is_denied", "check_foreign_certificate_is_denied")


@pytest.mark.parametrize("failing", [None, *CHECKS])
def test_main_fails_with_one_failing_check(
    mtls: ModuleType, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, failing: str | None
) -> None:
    """Main runs every check, and returns 1 when one fails and 0 when all pass."""
    monkeypatch.setenv("KAFKA_SPIKE_BOOTSTRAP", "kafka.example:9094")
    monkeypatch.setenv("KAFKA_SPIKE_KEYSTORE_PASSWORD", "x")
    for name in CHECKS:
        outcome = mtls.Outcome("not refused" if name == failing else None, [])
        monkeypatch.setattr(mtls, name, lambda _settings, outcome=outcome: outcome)
    with caplog.at_level("INFO"):
        assert mtls.main() == (0 if failing is None else 1)
    results = [line for line in caplog.messages if line.startswith(("PASS", "FAIL"))]
    expected = [
        f"FAIL {name.removeprefix('check_')}: not refused" if name == failing else f"PASS {name.removeprefix('check_')}"
        for name in CHECKS
    ]
    assert results == expected
