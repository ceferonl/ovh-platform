# SPDX-License-Identifier: MPL-2.0
"""Sign-in settings of the Kafka clients, for SASL/PLAIN and for mTLS.

This module does not import Dagster or a Kafka client.
"""

from typing import Literal, Self

from pydantic import FilePath, Secret, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_SASL_FIELDS = ("username", "password")
_SSL_FIELDS = ("ssl_ca_location", "ssl_certificate_location", "ssl_key_location")


class KafkaClientSettings(BaseSettings):
    """Where Kafka is and how a client signs in.

    The class has no variable prefix of its own. A subclass sets ``env_prefix`` or the caller gives ``_env_prefix``,
    because without a prefix the settings read bare variables such as ``USERNAME``.
    """

    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    bootstrap_servers: str
    security_protocol: Literal["SASL_PLAINTEXT", "SSL"] = "SASL_PLAINTEXT"
    username: str | None = None
    password: Secret[str] | None = None
    ssl_ca_location: FilePath | None = None
    ssl_certificate_location: FilePath | None = None
    ssl_key_location: FilePath | None = None

    @model_validator(mode="after")
    def _require_sign_in_fields(self) -> Self:
        """Refuse settings that lack a field of the chosen protocol."""
        required = _SSL_FIELDS if self.security_protocol == "SSL" else _SASL_FIELDS
        missing = [name for name in required if getattr(self, name) is None]
        if missing:
            msg = f"{self.security_protocol} needs: {', '.join(missing)}"
            raise ValueError(msg)
        return self


def kafka_auth_config(settings: KafkaClientSettings) -> dict[str, str]:
    """Return bootstrap.servers and the sign-in keys of librdkafka for the chosen protocol.

    Args:
        settings: The Kafka settings.

    Returns:
        The config dict, with a SASL password in plain text.

    Raises:
        ValueError: A SASL_PLAINTEXT sign-in has no username or password.
    """
    config = {"bootstrap.servers": settings.bootstrap_servers, "security.protocol": settings.security_protocol}
    if settings.security_protocol == "SSL":
        return config | {
            "ssl.ca.location": str(settings.ssl_ca_location),
            "ssl.certificate.location": str(settings.ssl_certificate_location),
            "ssl.key.location": str(settings.ssl_key_location),
        }
    if settings.username is None or settings.password is None:
        msg = "SASL_PLAINTEXT needs a username and a password"
        raise ValueError(msg)
    return config | {
        "sasl.mechanism": "PLAIN",
        "sasl.username": settings.username,
        "sasl.password": settings.password.get_secret_value(),
    }
