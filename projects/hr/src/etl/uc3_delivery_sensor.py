# SPDX-License-Identifier: MPL-2.0
"""UC3 delivery sensor: reports each delivery event on Kafka as a runless materialization.

The sensor ``uc3_delivery_sensor`` (see ``make_uc3_delivery_sensor``) reads ``DELIVERED_TOPIC``.
The cursor is a ``DeliveryCursor`` as JSON: the Kafka cluster and the next offset in it.
The consumer never commits to the broker.
"""

import logging
import time
from collections.abc import Callable
from contextlib import closing
from typing import Protocol

import confluent_kafka
import dagster as dg
from confluent_kafka import OFFSET_BEGINNING, KafkaException, Message, TopicPartition
from confluent_kafka.admin import ClusterMetadata
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from etl.events import EVENT_TYPE
from etl.kafka_auth import kafka_auth_config
from etl.uc3 import (
    DELIVERED_TOPIC,
    DELIVERY_ASSET_KEY,
    DELIVERY_SUBJECT,
    UC3_SENSOR_INTERVAL_SECONDS,
    Uc3DeliveryEvent,
    Uc3DeliveryEventSettings,
    delivery_metadata,
)

DELIVERY_SENSOR_NAME = "uc3_delivery_sensor"
DELIVERY_SENSOR_GROUP = "uc3-delivery-sensor"
IDLE_SECONDS = 2.0
MAX_MESSAGES = 100
MAX_TICK_SECONDS = 10.0
PARTITION = 0

logger = logging.getLogger(__name__)


class DeliveryConsumer(Protocol):
    """The part of a Kafka consumer that the sensor uses."""

    def list_topics(self, *, timeout: float) -> ClusterMetadata:
        """Return the metadata of the cluster, or raise ``KafkaException`` after the timeout."""
        ...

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


class DeliveryCursor(BaseModel):
    """The next offset to read, and the Kafka cluster that it belongs to."""

    model_config = ConfigDict(frozen=True)

    cluster_id: str | None = None
    next_offset: int = Field(default=OFFSET_BEGINNING, ge=OFFSET_BEGINNING)


def _parse_cursor(text: str | None) -> DeliveryCursor:
    """Read a stored cursor. A bare integer, the older format, is an offset without a cluster.

    Raises:
        ValidationError: The text is not a cursor.
    """
    if not text:
        return DeliveryCursor()
    if text.removeprefix("-").isdigit():
        return DeliveryCursor(next_offset=int(text))
    return DeliveryCursor.model_validate_json(text)


def _start_on(cursor: DeliveryCursor, cluster_id: str | None) -> DeliveryCursor:
    """Return where to start on a cluster: at the cursor, or at the beginning when it is of another cluster."""
    if cluster_id is None or cluster_id == cursor.cluster_id:
        return cursor
    if cursor.cluster_id is None:
        return cursor.model_copy(update={"cluster_id": cluster_id})
    return DeliveryCursor(cluster_id=cluster_id)


def kafka_delivery_consumer(settings: Uc3DeliveryEventSettings) -> DeliveryConsumer:
    """Make a consumer that signs in as the settings say and never commits offsets.

    Args:
        settings: Broker address and sign-in.

    Returns:
        A confluent-kafka consumer in group ``DELIVERY_SENSOR_GROUP``.
    """
    return confluent_kafka.Consumer(
        {
            **kafka_auth_config(settings),
            "group.id": DELIVERY_SENSOR_GROUP,
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
        }
    )


def _is_delivery(message: Message) -> bool:
    """Tell whether the CloudEvents headers mark a delivery event."""
    headers = {name: raw.decode("utf-8", errors="replace") for name, raw in message.headers() or []}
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
    """Read delivery events from partition 0.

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
        next_offset = message.offset() + 1
        if clock() - started >= MAX_TICK_SECONDS:
            break
    return events, next_offset


def make_uc3_delivery_sensor(open_consumer: Callable[[], DeliveryConsumer]) -> dg.SensorDefinition:
    """Build the sensor that reports delivery events as materializations of the delivery asset.

    Args:
        open_consumer: Makes a consumer for one tick.

    Returns:
        A sensor whose cursor is a ``DeliveryCursor`` as JSON. It starts at the beginning of the topic
        on another Kafka cluster, and keeps the cursor when the cluster gives no metadata.
    """

    @dg.sensor(
        name=DELIVERY_SENSOR_NAME,
        default_status=dg.DefaultSensorStatus.RUNNING,
        minimum_interval_seconds=UC3_SENSOR_INTERVAL_SECONDS,
    )
    def uc3_delivery_sensor(context: dg.SensorEvaluationContext) -> dg.SensorResult:
        cursor = _parse_cursor(context.cursor)
        with closing(open_consumer()) as consumer:
            try:
                metadata = consumer.list_topics(timeout=IDLE_SECONDS)
            except KafkaException as err:
                logger.warning("Kafka gives no cluster metadata: %s", err.args[0].name())
                return dg.SensorResult(cursor=context.cursor)
            start = _start_on(cursor, metadata.cluster_id)
            events, next_offset = read_deliveries(consumer, start.next_offset)
        stored = DeliveryCursor(cluster_id=start.cluster_id, next_offset=next_offset)
        return dg.SensorResult(asset_events=events, cursor=stored.model_dump_json())

    return uc3_delivery_sensor
