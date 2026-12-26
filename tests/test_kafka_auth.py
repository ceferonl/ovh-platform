# SPDX-License-Identifier: MPL-2.0
from pathlib import Path

import pytest
from pydantic import ValidationError
from pydantic_settings import SettingsConfigDict

from srdp.kafka_auth import KafkaClientSettings, kafka_auth_config

SERVERS = "kafka.invalid:9093"
SSL_FIELDS = ("ssl_ca_location", "ssl_certificate_location", "ssl_key_location")


class ExampleSettings(KafkaClientSettings):
    """Settings with a prefix of their own, so that no bare variable of the shell counts."""

    model_config = SettingsConfigDict(env_prefix="EXAMPLE_KAFKA_")


@pytest.fixture
def pem_paths(tmp_path: Path) -> dict[str, Path]:
    """Three synthetic PEM files; the settings only check that they exist."""
    paths = {field: tmp_path / f"{field}.pem" for field in SSL_FIELDS}
    for path in paths.values():
        path.write_text("synthetic")
    return paths


def _ssl_settings(paths: dict[str, Path]) -> KafkaClientSettings:
    return ExampleSettings.model_validate({"bootstrap_servers": SERVERS, "security_protocol": "SSL", **paths})


def test_sasl_is_the_default() -> None:
    """Without a protocol the settings use SASL_PLAINTEXT and need a password."""
    settings = ExampleSettings.model_validate({"bootstrap_servers": SERVERS, "username": "u", "password": "p"})
    assert settings.security_protocol == "SASL_PLAINTEXT"
    with pytest.raises(ValidationError, match="password") as caught:
        ExampleSettings.model_validate({"bootstrap_servers": SERVERS, "username": "u"})
    assert "input_value" not in str(caught.value)


def test_sasl_config_signs_in_with_plain() -> None:
    """SASL_PLAINTEXT gives PLAIN with the username and the password."""
    settings = ExampleSettings.model_validate({"bootstrap_servers": SERVERS, "username": "u", "password": "p"})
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
