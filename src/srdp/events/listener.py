# SPDX-License-Identifier: MPL-2.0
"""Gold event listener: reads the gold events from Kafka and logs one line per event.

Run it with ``python -m srdp.events.listener``.
This module does not import Dagster.
"""

import logging
import signal
import sys
import threading
from types import FrameType
from typing import Protocol

import confluent_kafka
from confluent_kafka import Message

from srdp.events.model import (
    LISTENER_GROUP,
    TOPIC,
    GoldEventSettings,
    InvalidEventError,
    format_event_line,
    kafka_client_config,
    parse_message,
)

POLL_TIMEOUT_SECONDS = 1.0

logger = logging.getLogger(__name__)


class EventConsumer(Protocol):
    """The part of a Kafka consumer that the listener uses."""

    def subscribe(self, topics: list[str]) -> None:
        """Join the consumer group for the topics."""
        ...

    def poll(self, timeout: float) -> Message | None:
        """Return the next message or None after the timeout."""
        ...

    def commit(self, message: Message, asynchronous: bool) -> object:  # noqa: FBT001
        """Commit the offset after the message."""
        ...

    def close(self) -> None:
        """Leave the consumer group."""
        ...


def kafka_consumer(settings: GoldEventSettings) -> EventConsumer:
    """Make the Kafka consumer of the listener.

    Args:
        settings: The Kafka settings.

    Returns:
        A consumer in group ``LISTENER_GROUP`` that commits only when told to.
    """
    config = {
        **kafka_client_config(settings, LISTENER_GROUP),
        "group.id": LISTENER_GROUP,
        "auto.offset.reset": "earliest",
        "enable.auto.commit": "false",
    }
    # The stub makes `message` keyword-only, while the client also takes it by position, as `commit` passes it.
    return confluent_kafka.Consumer(config, logger=logging.getLogger(__name__))  # ty: ignore[invalid-return-type]


def handle_message(consumer: EventConsumer, message: Message) -> None:
    """Log a message and commit it.

    A valid event gives one info line. An invalid message gives one error line with
    partition and offset, and is committed too so it does not return.
    A message that carries a Kafka error gives a warning and no commit.

    Args:
        consumer: The consumer that delivered the message.
        message: The message.
    """
    error = message.error()
    if error is not None:
        logger.warning("Kafka error from poll: %s", error)
        return
    try:
        # The stub also allows dict and text headers, while a consumed message has a list with byte values.
        line = format_event_line(parse_message(message.headers(), message.value()))  # ty: ignore[invalid-argument-type]
    except InvalidEventError as err:
        logger.error(  # noqa: TRY400
            "Invalid message at partition %s offset %s: %s", message.partition(), message.offset(), err
        )
    else:
        logger.info("%s", line)
    consumer.commit(message, asynchronous=False)


def run(consumer: EventConsumer, stop: threading.Event) -> None:
    """Read ``TOPIC`` until ``stop`` is set, then close the consumer.

    Args:
        consumer: The Kafka consumer.
        stop: Set by a signal handler to end the loop.
    """
    consumer.subscribe([TOPIC])
    try:
        while not stop.is_set():
            message = consumer.poll(POLL_TIMEOUT_SECONDS)
            if message is not None:
                handle_message(consumer, message)
    finally:
        consumer.close()


def configure_logging() -> None:
    """Send log records as bare messages to stdout, flushed after each record."""
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[logging.StreamHandler(sys.stdout)])


def main() -> None:
    """Run the listener until SIGTERM or SIGINT."""
    configure_logging()
    settings = GoldEventSettings()
    stop = threading.Event()

    def request_stop(signum: int, frame: FrameType | None) -> None:
        del signum, frame
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    run(kafka_consumer(settings), stop)


if __name__ == "__main__":
    main()
