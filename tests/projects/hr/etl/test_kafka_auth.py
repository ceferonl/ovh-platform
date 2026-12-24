# SPDX-License-Identifier: MPL-2.0
import importlib
from pathlib import Path

import pytest
from pydantic import ValidationError

from etl.cdc import CdcSettings
from etl.events import GoldEventSettings
from etl.kafka_auth import KafkaClientSettings, kafka_auth_config
from etl.uc3 import Uc3DeliveryEventSettings

SERVERS = "kafka.invalid:9093"
SSL_FIELDS = ("ssl_ca_location", "ssl_certificate_location", "ssl_key_location")


@pytest.fixture
def pem_paths(tmp_path: Path) -> dict[str, Path]:
    """Three synthetic PEM files; the settings only check that they exist."""
    paths = {field: tmp_path / f"{field}.pem" for field in SSL_FIELDS}
    for path in paths.values():
        path.write_text("synthetic")
    return paths


def _ssl_settings(paths: dict[str, Path]) -> KafkaClientSettings:
    return CdcSettings.model_validate({"bootstrap_servers": SERVERS, "security_protocol": "SSL", **paths})


def test_sasl_is_the_default() -> None:
    """Without a protocol the settings use SASL_PLAINTEXT and need a password."""
    settings = CdcSettings.model_validate({"bootstrap_servers": SERVERS, "username": "u", "password": "p"})
    assert settings.security_protocol == "SASL_PLAINTEXT"
    with pytest.raises(ValidationError, match="password") as caught:
        CdcSettings.model_validate({"bootstrap_servers": SERVERS, "username": "u"})
    assert "input_value" not in str(caught.value)


def test_sasl_config_signs_in_with_plain() -> None:
    """SASL_PLAINTEXT gives PLAIN with the username and the password."""
    settings = CdcSettings.model_validate({"bootstrap_servers": SERVERS, "username": "u", "password": "p"})
    assert kafka_auth_config(settings) == {
        "bootstrap.servers": SERVERS,
        "security.protocol": "SASL_PLAINTEXT",
        "sasl.mechanism": "PLAIN",
        "sasl.username": "u",
        "sasl.password": "p",
    }


def test_ssl_config_has_three_paths(pem_paths: dict[str, Path]) -> None:
    """SSL gives the three PEM paths and no sasl key."""
    assert kafka_auth_config(_ssl_settings(pem_paths)) == {
        "bootstrap.servers": SERVERS,
        "security.protocol": "SSL",
        "ssl.ca.location": str(pem_paths["ssl_ca_location"]),
        "ssl.certificate.location": str(pem_paths["ssl_certificate_location"]),
        "ssl.key.location": str(pem_paths["ssl_key_location"]),
    }


def test_ssl_missing_key_fails_at_start(pem_paths: dict[str, Path]) -> None:
    """SSL with a key path that does not exist raises a ValidationError naming ssl_key_location."""
    pem_paths["ssl_key_location"].unlink()
    with pytest.raises(ValidationError, match="ssl_key_location"):
        _ssl_settings(pem_paths)


def test_ssl_names_every_missing_path() -> None:
    """SSL without any path raises one error that names all three fields."""
    with pytest.raises(ValidationError) as caught:
        _ssl_settings({})
    assert all(field in str(caught.value) for field in SSL_FIELDS)


def test_ssl_needs_no_password(pem_paths: dict[str, Path]) -> None:
    """SSL settings validate without username and password."""
    settings = _ssl_settings(pem_paths)
    assert (settings.username, settings.password) == (None, None)


@pytest.mark.parametrize(
    ("cls", "prefix"),
    [(GoldEventSettings, "GOLD_EVENTS_"), (CdcSettings, "HR_CDC_"), (Uc3DeliveryEventSettings, "UC3_EVENTS_")],
)
def test_settings_keep_their_prefix(
    cls: type[KafkaClientSettings], prefix: str, pem_paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each settings class reads SECURITY_PROTOCOL and the SSL paths under its own prefix."""
    monkeypatch.setenv(f"{prefix}BOOTSTRAP_SERVERS", SERVERS)
    monkeypatch.setenv(f"{prefix}SECURITY_PROTOCOL", "SSL")
    for field, path in pem_paths.items():
        monkeypatch.setenv(f"{prefix}{field.upper()}", str(path))
    assert kafka_auth_config(cls())["ssl.key.location"] == str(pem_paths["ssl_key_location"])


def test_ssl_without_bootstrap_stays_pad_a(minimal_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """HR_CDC_SECURITY_PROTOCOL=SSL without HR_CDC_BOOTSTRAP_SERVERS builds pad A, with no CDC asset."""
    monkeypatch.delenv("HR_CDC_BOOTSTRAP_SERVERS", raising=False)
    monkeypatch.setenv("HR_CDC_SECURITY_PROTOCOL", "SSL")

    defs = importlib.reload(importlib.import_module("etl.definitions")).defs

    names = {key.path[-1] for key in defs.resolve_asset_graph().get_all_asset_keys()}
    assert "hr_employee" in names
    assert not {name for name in names if name.startswith("hr_cdc_")}
