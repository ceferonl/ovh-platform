# SPDX-License-Identifier: MPL-2.0
"""Access check of the gold event topic, run as ``subscriber`` inside the listener container.

Each check returns ``None`` when Kafka refuses as expected, and a line that tells what happened otherwise.
This module does not import Dagster.
"""

import logging
import sys
import time

import confluent_kafka
from confluent_kafka import KafkaError, KafkaException
from confluent_kafka.admin import AdminClient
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

logger = logging.getLogger(__name__)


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


def main() -> None:
    """Run the three checks as ``subscriber``, log the result of each, and exit 1 when one fails."""
    configure_logging()
    settings = GoldEventSettings()
    checks = [
        ("subscriber_cannot_publish", check_subscriber_cannot_publish),
        ("foreign_group_is_denied", check_foreign_group_is_denied),
        ("bad_password_is_denied", check_bad_password_is_denied),
    ]
    failed = False
    for name, check in checks:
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
