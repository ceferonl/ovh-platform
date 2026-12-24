# SPDX-License-Identifier: MPL-2.0
"""UC3 delivery sensor: reports each delivery event on Kafka as a runless materialization.

The sensor ``uc3_delivery_sensor`` (see ``make_uc3_delivery_sensor``) reads ``DELIVERED_TOPIC``.
The cursor is the next offset. The consumer never commits to the broker.
"""

import logging
import time
from collections.abc import Callable
from typing import Protocol

import confluent_kafka
import dagster as dg
from confluent_kafka import OFFSET_BEGINNING, Message, TopicPartition
from pydantic import ValidationError

from etl.uc3 import (
    DELIVERED_TOPIC,
    DELIVERY_ASSET_KEY,
    DELIVERY_SUBJECT,
    UC3_SENSOR_INTERVAL_SECONDS,
)
from srdp.delivery.model import Uc3DeliveryEvent, Uc3DeliveryEventSettings, delivery_metadata
from srdp.events.model import EVENT_TYPE

DELIVERY_SENSOR_NAME = "uc3_delivery_sensor"
DELIVERY_SENSOR_GROUP = "uc3-delivery-sensor"
IDLE_SECONDS = 2.0
MAX_MESSAGES = 100
MAX_TICK_SECONDS = 10.0
PARTITION = 0

logger = logging.getLogger(__name__)


class DeliveryConsumer(Protocol):
    """The part of a Kafka consumer that the sensor uses."""

    def assign(self, partitions: list[TopicPartition], /) -> None:
        """Read the given partitions from the given offsets."""
        ...

    def poll(self, timeout: float, /) -> Message | None:
        """Return the next message, or ``None`` after the timeout."""
        ...

    def close(self) -> None:
        """Close the consumer."""
        ...


class DeliveryEventError(ValueError):
    """A message on the delivery topic does not hold a delivery event."""


def kafka_delivery_consumer(settings: Uc3DeliveryEventSettings) -> DeliveryConsumer:
    """Make a consumer that signs in with SASL/PLAIN and never commits offsets.

    Args:
        settings: Broker address and credentials.

    Returns:
        A confluent-kafka consumer in group ``DELIVERY_SENSOR_GROUP``.
    """
    return confluent_kafka.Consumer(
        {
            "bootstrap.servers": settings.bootstrap_servers,
            "security.protocol": "SASL_PLAINTEXT",
            "sasl.mechanism": "PLAIN",
            "sasl.username": settings.username,
            "sasl.password": settings.password.get_secret_value(),
            "group.id": DELIVERY_SENSOR_GROUP,
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
        }
    )


def _is_delivery(message: Message) -> bool:
    """Tell whether the CloudEvents headers mark a delivery event."""
    # A consumed message gives each header value as bytes.
    headers = {name: raw.decode("utf-8", errors="replace") for name, raw in message.headers() or []}  # ty: ignore[missing-union-attribute]
    return headers.get("ce_type") == EVENT_TYPE and headers.get("ce_subject") == DELIVERY_SUBJECT


def _materialization(message: Message) -> dg.AssetMaterialization:
    """Parse the value of a delivery message.

    Raises:
        DeliveryEventError: The value is not a delivery event. The message names the offset only.
    """
    try:
        event = Uc3DeliveryEvent.model_validate_json(message.value() or b"")
    except ValidationError as err:
        msg = f"offset {message.offset()} of {DELIVERED_TOPIC} is not a delivery event"
        raise DeliveryEventError(msg) from err
    return dg.AssetMaterialization(asset_key=DELIVERY_ASSET_KEY, metadata=delivery_metadata(event))


def read_deliveries(
    consumer: DeliveryConsumer, start_offset: int, clock: Callable[[], float] = time.monotonic
) -> tuple[list[dg.AssetMaterialization], int]:
    """Read delivery events from partition 0 and close the consumer.

    Reading stops when the topic is idle, after ``MAX_MESSAGES`` messages, after ``MAX_TICK_SECONDS``
    or at a message with an error. A message of another type or subject moves the offset only.

    Args:
        consumer: The consumer.
        start_offset: The offset to start at, or ``OFFSET_BEGINNING``.
        clock: The monotonic clock.

    Returns:
        The materializations and the offset after the last message read.

    Raises:
        DeliveryEventError: A delivery message holds a bad value.
    """
    events: list[dg.AssetMaterialization] = []
    next_offset = start_offset
    started = clock()
    try:
        consumer.assign([TopicPartition(DELIVERED_TOPIC, PARTITION, start_offset)])
        for _ in range(MAX_MESSAGES):
            message = consumer.poll(IDLE_SECONDS)
            if message is None:
                break
            error = message.error()
            if error is not None:
                logger.warning("Kafka error %s at offset %s of %s", error.name(), message.offset(), DELIVERED_TOPIC)
                break
            if _is_delivery(message):
                events.append(_materialization(message))
            # A consumed message has an offset.
            next_offset = message.offset() + 1  # ty: ignore[unsupported-operator]
            if clock() - started >= MAX_TICK_SECONDS:
                break
    finally:
        consumer.close()
    return events, next_offset


def make_uc3_delivery_sensor(open_consumer: Callable[[], DeliveryConsumer]) -> dg.SensorDefinition:
    """Build the sensor that reports delivery events as materializations of the delivery asset.

    Args:
        open_consumer: Makes a consumer for one tick.

    Returns:
        A sensor whose cursor is the next offset, as text.
    """

    @dg.sensor(
        name=DELIVERY_SENSOR_NAME,
        default_status=dg.DefaultSensorStatus.RUNNING,
        minimum_interval_seconds=UC3_SENSOR_INTERVAL_SECONDS,
    )
    def uc3_delivery_sensor(context: dg.SensorEvaluationContext) -> dg.SensorResult:
        start = int(context.cursor) if context.cursor else OFFSET_BEGINNING
        events, next_offset = read_deliveries(open_consumer(), start)
        return dg.SensorResult(asset_events=events, cursor=str(next_offset))

    return uc3_delivery_sensor
