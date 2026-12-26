# SPDX-License-Identifier: MPL-2.0
"""Access check of the gold event topic, run as ``subscriber`` inside the listener container.

Each check returns ``None`` when Kafka refuses as expected, and a line that tells what happened otherwise.
The third check offers a wrong password with SASL and a forged certificate with mTLS.
``GOLD_EVENTS_SKIP_FOREIGN_GROUP_CHECK`` replaces the consumer group check by a ``SKIP`` line.
This module does not import Dagster.
"""

import logging
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import confluent_kafka
from confluent_kafka import KafkaError, KafkaException
from confluent_kafka.admin import AdminClient
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import Secret

from srdp.events.listener import configure_logging
from srdp.events.model import TOPIC, GoldEventSettings, kafka_client_config

TIMEOUT_SECONDS = 15
CHECK_GROUP = "gold-event-access-check"
CHECK_CLIENT_ID = "gold-event-access-check"
WRONG_PASSWORD = "not-the-password"  # noqa: S105

PUBLISH_DENIED = {KafkaError.TOPIC_AUTHORIZATION_FAILED, KafkaError.CLUSTER_AUTHORIZATION_FAILED}
GROUP_DENIED = {KafkaError.GROUP_AUTHORIZATION_FAILED}
SIGN_IN_DENIED = {KafkaError._AUTHENTICATION}  # noqa: SLF001
CERT_DENIED = {KafkaError._SSL, KafkaError._TRANSPORT, KafkaError._AUTHENTICATION}  # noqa: SLF001
NO_CERTIFICATE_ALERT = "alert certificate required"
CERT_REFUSED_ALERTS = (
    "alert certificate unknown",
    "alert unknown ca",
    "alert bad certificate",
    "alert decrypt error",
)
FORGED_BACKDATE = timedelta(minutes=5)
FORGED_LIFETIME = timedelta(days=1)

logger = logging.getLogger(__name__)


class AccessCheckSettings(GoldEventSettings):
    """The Kafka settings of the access check, read from ``GOLD_EVENTS_*`` variables."""

    skip_foreign_group_check: bool = False


def _verdict(codes: list[int], expected: set[int], unexpected: str) -> str | None:
    """Return ``None`` when an expected code was seen, else a line with ``unexpected`` and the codes seen."""
    if expected.intersection(codes):
        return None
    return f"{unexpected}; error codes seen: {codes}"


def check_subscriber_cannot_publish(settings: GoldEventSettings) -> str | None:
    """Check that ``subscriber`` cannot produce to the topic.

    Args:
        settings: The Kafka settings of ``subscriber``.

    Returns:
        ``None`` on a topic or cluster authorization failure, else a line about what happened.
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
            **kafka_client_config(settings, CHECK_CLIENT_ID),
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
        return "the message was published"
    return _verdict(codes, PUBLISH_DENIED, "no authorization failure")


def check_foreign_group_is_denied(settings: GoldEventSettings) -> str | None:
    """Check that a consumer group other than the listener group is refused.

    Args:
        settings: The Kafka settings of ``subscriber``.

    Returns:
        ``None`` on a group authorization failure, else a line about what happened.
    """
    codes: list[int] = []
    consumer = confluent_kafka.Consumer(
        {
            **kafka_client_config(settings, CHECK_CLIENT_ID),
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
                return "the group read a message"
            codes.append(error.code())
    finally:
        consumer.close()
    return _verdict(codes, GROUP_DENIED, "no group authorization failure")


def check_bad_password_is_denied(settings: GoldEventSettings) -> str | None:
    """Check that a sign-in with a wrong password is refused.

    Args:
        settings: The Kafka settings; the check replaces the password.

    Returns:
        ``None`` on an authentication failure, else a line about what happened.
    """
    codes: list[int] = []
    wrong = settings.model_copy(update={"password": Secret(WRONG_PASSWORD)})
    # The stub leaves callables such as `error_cb` out of the config type.
    admin = AdminClient(
        {  # ty: ignore[invalid-argument-type]
            **kafka_client_config(wrong, CHECK_CLIENT_ID),
            "log_level": "0",
            "error_cb": lambda error: codes.append(error.code()),
        },
        logger=logger,
    )
    try:
        admin.list_topics(timeout=TIMEOUT_SECONDS)
    except KafkaException as err:
        codes.append(err.args[0].code())
    admin.poll(0)
    return _verdict(codes, SIGN_IN_DENIED, "no authentication failure")


def forged_client_certificate(own_certificate: bytes) -> tuple[str, str]:
    """Make a client certificate that has the names of the own one and is signed by an unknown key.

    Args:
        own_certificate: PEM of the own certificate, possibly followed by its chain.

    Returns:
        The PEM of the forged certificate and the PEM of its private key.
    """
    own = x509.load_pem_x509_certificate(own_certificate)
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    forged = (
        x509.CertificateBuilder()
        .subject_name(own.subject)
        .issuer_name(own.issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - FORGED_BACKDATE)
        .not_valid_after(now + FORGED_LIFETIME)
        .sign(ec.generate_private_key(ec.SECP256R1()), hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return forged.public_bytes(serialization.Encoding.PEM).decode(), key_pem.decode()


def check_foreign_certificate_is_denied(settings: GoldEventSettings) -> str | None:
    """Check that a certificate that the Kafka CA did not sign is refused.

    The own certificate signs in first, then the forged one.

    Args:
        settings: The mTLS settings of ``subscriber``.

    Returns:
        ``None`` on a TLS or authentication failure with a certificate alert of the broker,
        else a line about what happened.

    Raises:
        ValueError: The settings have no certificate location.
    """
    if settings.ssl_certificate_location is None:
        msg = "SSL needs ssl_certificate_location"
        raise ValueError(msg)
    config = kafka_client_config(settings, CHECK_CLIENT_ID)
    try:
        # The stub types the config values as a union, and `dict` is invariant.
        AdminClient(config, logger=logger).list_topics(timeout=TIMEOUT_SECONDS)  # ty: ignore[invalid-argument-type]
    except KafkaException as err:
        return f"the login with the own certificate failed; error codes seen: {[err.args[0].code()]}"

    certificate_pem, key_pem = forged_client_certificate(Path(settings.ssl_certificate_location).read_bytes())
    del config["ssl.certificate.location"], config["ssl.key.location"]
    errors: list[KafkaError] = []
    # The stub leaves callables such as `error_cb` out of the config type.
    admin = AdminClient(
        {  # ty: ignore[invalid-argument-type]
            **config,
            "ssl.certificate.pem": certificate_pem,
            "ssl.key.pem": key_pem,
            "log_level": "0",
            "error_cb": errors.append,
        },
        logger=logger,
    )
    try:
        admin.list_topics(timeout=TIMEOUT_SECONDS)
    except KafkaException as err:
        errors.append(err.args[0])
    else:
        return "the foreign certificate was accepted"
    admin.poll(0)
    codes = [error.code() for error in errors]
    texts = [error.str() for error in errors]
    lowered = [text.lower() for text in texts]
    if any(NO_CERTIFICATE_ALERT in text for text in lowered):
        return f"the client did not send the certificate; error codes seen: {codes}"
    if not any(alert in text for text in lowered for alert in CERT_REFUSED_ALERTS):
        return f"the broker did not refuse the certificate; error codes seen: {codes}; texts: {texts}"
    return _verdict(codes, CERT_DENIED, "no TLS failure")


def select_checks(settings: GoldEventSettings) -> list[tuple[str, Callable[[GoldEventSettings], str | None]]]:
    """Return the three checks of the protocol in the settings, each with its name.

    Args:
        settings: The Kafka settings.

    Returns:
        The names and checks, in the order to run them.

    Raises:
        ValueError: The protocol has no checks.
    """
    match settings.security_protocol:
        case "SASL_PLAINTEXT":
            sign_in_check = ("bad_password_is_denied", check_bad_password_is_denied)
        case "SSL":
            sign_in_check = ("foreign_certificate_is_denied", check_foreign_certificate_is_denied)
        case unknown:
            msg = f"no access check for security protocol {unknown!r}"
            raise ValueError(msg)
    return [
        ("subscriber_cannot_publish", check_subscriber_cannot_publish),
        ("foreign_group_is_denied", check_foreign_group_is_denied),
        sign_in_check,
    ]


def main() -> None:
    """Run the checks of the protocol as ``subscriber``, and exit 1 when one fails.

    Each check logs ``PASS`` or ``FAIL``, and a consumer group check that the settings skip logs ``SKIP``.
    """
    configure_logging()
    settings = AccessCheckSettings()
    failed = False
    for name, check in select_checks(settings):
        if name == "foreign_group_is_denied" and settings.skip_foreign_group_check:
            logger.info(
                "SKIP %s: GOLD_EVENTS_SKIP_FOREIGN_GROUP_CHECK is on, so Kafka may accept a foreign consumer group",
                name,
            )
            continue
        problem = check(settings)
        if problem is None:
            logger.info("PASS %s", name)
        else:
            failed = True
            logger.info("FAIL %s: %s", name, problem)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
