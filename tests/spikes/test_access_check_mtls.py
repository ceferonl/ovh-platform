# SPDX-License-Identifier: MPL-2.0
"""Spike #394: the mTLS access check mirrors etl.event_access_check."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from etl import event_access_check as eac
from etl import events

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


def test_constants_match_event_access_check(mtls: ModuleType) -> None:
    """The mTLS check uses the same group, topic and expected error codes as etl.event_access_check."""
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
