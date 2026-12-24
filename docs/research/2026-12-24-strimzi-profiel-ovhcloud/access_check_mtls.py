# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: INP001  # standalone script, not a package
"""Access check of the gold event topic with mTLS, run in a container with the Kafka user files in ``/secrets``.

Runs the three checks of ``etl.event_access_check`` with ``security.protocol=SSL``.
The third check offers a certificate of a foreign CA instead of a wrong password.
Each check logs ``PASS <name>`` or ``FAIL <name>: <reason>``, and a line ``codes <name>: <names>`` with the error codes it saw.
"""

import logging
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import confluent_kafka
from confluent_kafka import KafkaError, KafkaException
from confluent_kafka.admin import AdminClient
from pydantic import Secret
from pydantic_settings import BaseSettings, SettingsConfigDict

if TYPE_CHECKING:
    from collections.abc import Callable

TOPIC = "srdp.gold.materialized"
TIMEOUT_SECONDS = 15
CHECK_GROUP = "gold-event-access-check"
CHECK_CLIENT_ID = "gold-event-access-check"
SUBSCRIBER = "subscriber"
STRANGER = "stranger"

PUBLISH_DENIED = {KafkaError.TOPIC_AUTHORIZATION_FAILED, KafkaError.CLUSTER_AUTHORIZATION_FAILED}
GROUP_DENIED = {KafkaError.GROUP_AUTHORIZATION_FAILED}
# librdkafka reports a refused client certificate as _SSL or _TRANSPORT, a refused SASL sign-in as _AUTHENTICATION.
CERT_DENIED = {KafkaError._SSL, KafkaError._TRANSPORT, KafkaError._AUTHENTICATION}  # noqa: SLF001

logger = logging.getLogger(__name__)


class CheckSettings(BaseSettings):
    """Settings of the check, read from ``KAFKA_SPIKE_*`` variables."""

    model_config = SettingsConfigDict(env_prefix="KAFKA_SPIKE_", hide_input_in_errors=True)

    bootstrap: str
    keystore_password: Secret[str]
    secrets_dir: Path = Path("/secrets")
    ssl_endpoint_algorithm: str = "https"


def ssl_config(settings: CheckSettings, user: str) -> dict[str, str]:
    """Build the librdkafka SSL settings of a Kafka user.

    Args:
        settings: The check settings.
        user: The Kafka user whose PKCS12 keystore to use.

    Returns:
        The librdkafka configuration.
    """
    return {
        "bootstrap.servers": settings.bootstrap,
        "security.protocol": "SSL",
        "ssl.ca.location": str(settings.secrets_dir / "ca.pem"),
        "ssl.keystore.location": str(settings.secrets_dir / f"{user}.p12"),
        "ssl.keystore.password": settings.keystore_password.get_secret_value(),
        "ssl.endpoint.identification.algorithm": settings.ssl_endpoint_algorithm,
        "client.id": CHECK_CLIENT_ID,
    }


class Outcome(NamedTuple):
    """The result of one check: ``reason`` is ``None`` when Kafka refused as expected."""

    reason: str | None
    codes: list[int]


def code_names(codes: list[int]) -> str:
    """Name the distinct error codes, in order of first sight.

    Args:
        codes: The librdkafka error codes.

    Returns:
        The names joined with a comma, or ``none`` for an empty list.
    """
    names = dict.fromkeys(KafkaError(code).name() for code in codes)
    return ", ".join(names) or "none"


def _verdict(codes: list[int], expected: set[int], unexpected: str) -> Outcome:
    """Return an outcome without reason when an expected code was seen, else one that names ``unexpected``."""
    if expected.intersection(codes):
        return Outcome(None, codes)
    return Outcome(f"{unexpected}; error codes seen: {code_names(codes)}", codes)


def check_subscriber_cannot_publish(settings: CheckSettings) -> Outcome:
    """Check that ``subscriber`` cannot produce to the topic.

    Args:
        settings: The check settings.

    Returns:
        The outcome, without reason on a topic or cluster authorization failure.
    """
    codes: list[int] = []
    delivered: list[bool] = []

    def on_error(error: KafkaError) -> None:
        codes.append(error.code())

    def on_delivery(error: KafkaError | None, message: object) -> None:
        del message
        if error is None:
            delivered.append(True)
        else:
            codes.append(error.code())

    producer = confluent_kafka.Producer(
        {
            **ssl_config(settings, SUBSCRIBER),
            "message.timeout.ms": str(TIMEOUT_SECONDS * 1000 - 1000),
            "error_cb": on_error,
        },
        logger=logger,
    )
    try:
        producer.produce(TOPIC, value=b"access-check", on_delivery=on_delivery)
        producer.flush(TIMEOUT_SECONDS)
    except KafkaException as err:
        codes.append(err.args[0].code())
    if delivered:
        return Outcome("the message was published", codes)
    return _verdict(codes, PUBLISH_DENIED, "no authorization failure")


def check_foreign_group_is_denied(settings: CheckSettings) -> Outcome:
    """Check that a consumer group other than the listener group is refused.

    Args:
        settings: The check settings.

    Returns:
        The outcome, without reason on a group authorization failure.
    """
    codes: list[int] = []
    consumer = confluent_kafka.Consumer(
        {
            **ssl_config(settings, SUBSCRIBER),
            "group.id": CHECK_GROUP,
            "auto.offset.reset": "earliest",
            "enable.auto.commit": "false",
            "error_cb": lambda error: codes.append(error.code()),
        },
        logger=logger,
    )
    try:
        consumer.subscribe([TOPIC])
        deadline = time.monotonic() + TIMEOUT_SECONDS
        while time.monotonic() < deadline and not GROUP_DENIED.intersection(codes):
            message = consumer.poll(1.0)
            if message is None:
                continue
            error = message.error()
            if error is None:
                return Outcome("the group read a message", codes)
            codes.append(error.code())
    finally:
        consumer.close()
    return _verdict(codes, GROUP_DENIED, "no group authorization failure")


def check_foreign_certificate_is_denied(settings: CheckSettings) -> Outcome:
    """Check that a certificate of a foreign CA is refused.

    Args:
        settings: The check settings; the check uses the keystore of ``stranger``.

    Returns:
        The outcome, without reason on a TLS or authentication failure.
    """
    codes: list[int] = []
    admin = AdminClient(
        {**ssl_config(settings, STRANGER), "log_level": "0"},
        error_cb=lambda error: codes.append(error.code()),
        logger=logger,
    )
    try:
        admin.list_topics(timeout=TIMEOUT_SECONDS)
    except KafkaException as err:
        codes.append(err.args[0].code())
    admin.poll(0)
    return _verdict(codes, CERT_DENIED, "no TLS failure")


def main() -> int:
    """Run the three checks, log the result of each, and return 1 when one fails."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = CheckSettings()
    checks: list[tuple[str, Callable[[CheckSettings], Outcome]]] = [
        ("subscriber_cannot_publish", check_subscriber_cannot_publish),
        ("foreign_group_is_denied", check_foreign_group_is_denied),
        ("foreign_certificate_is_denied", check_foreign_certificate_is_denied),
    ]
    failed = 0
    for name, check in checks:
        reason, codes = check(settings)
        logger.info("codes %s: %s", name, code_names(codes))
        if reason is None:
            logger.info("PASS %s", name)
        else:
            logger.error("FAIL %s: %s", name, reason)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
