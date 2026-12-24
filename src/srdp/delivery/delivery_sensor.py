# SPDX-License-Identifier: MPL-2.0
"""Delivery sensor: reports each delivery event on Kafka as a runless materialization.

The sensor (see ``make_delivery_sensor``) reads the topic of the route.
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

from srdp.delivery.model import (
    SENSOR_INTERVAL_SECONDS,
    DeliveryEvent,
    DeliveryEventSettings,
    DeliveryRoute,
    delivery_metadata,
)
from srdp.events.model import EVENT_TYPE
from srdp.kafka_auth import kafka_auth_config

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


def kafka_delivery_consumer(settings: DeliveryEventSettings, group_id: str) -> DeliveryConsumer:
    """Make a consumer that signs in as the settings say and never commits offsets.

    Args:
        settings: Broker address and sign-in.
        group_id: The consumer group.

    Returns:
        A confluent-kafka consumer in group ``group_id``.
    """
    return confluent_kafka.Consumer(
        {
            **kafka_auth_config(settings),
            "group.id": group_id,
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
        }
    )


def _is_delivery(message: Message, subject: str) -> bool:
    """Tell whether the CloudEvents headers mark a delivery event."""
    # A consumed message gives each header value as bytes.
    headers = {name: raw.decode("utf-8", errors="replace") for name, raw in message.headers() or []}  # ty: ignore[missing-union-attribute]
    return headers.get("ce_type") == EVENT_TYPE and headers.get("ce_subject") == subject


def _materialization(message: Message, route: DeliveryRoute) -> dg.AssetMaterialization:
    """Parse the value of a delivery message.

    Raises:
        DeliveryEventError: The value is not a delivery event. The message names the offset only.
    """
    try:
        event = DeliveryEvent.model_validate_json(message.value() or b"")
    except ValidationError as err:
        msg = f"offset {message.offset()} of {route.topic} is not a delivery event"
        raise DeliveryEventError(msg) from err
    return dg.AssetMaterialization(
        asset_key=route.delivery_asset_key, metadata=delivery_metadata(event, route.metadata_prefix)
    )


def read_deliveries(
    consumer: DeliveryConsumer, start_offset: int, route: DeliveryRoute, clock: Callable[[], float] = time.monotonic
) -> tuple[list[dg.AssetMaterialization], int]:
    """Read delivery events from partition 0.

    Reading stops when the topic is idle, after ``MAX_MESSAGES`` messages, after ``MAX_TICK_SECONDS``
    or at a message with an error. A message of another type or subject moves the offset only.

    Args:
        consumer: The consumer.
        start_offset: The offset to start at, or ``OFFSET_BEGINNING``.
        route: The topic, subject, asset and metadata prefix.
        clock: The monotonic clock.

    Returns:
        The materializations and the offset after the last message read.

    Raises:
        DeliveryEventError: A delivery message holds a bad value.
    """
    events: list[dg.AssetMaterialization] = []
    next_offset = start_offset
    started = clock()
    consumer.assign([TopicPartition(route.topic, PARTITION, start_offset)])
    for _ in range(MAX_MESSAGES):
        message = consumer.poll(IDLE_SECONDS)
        if message is None:
            break
        error = message.error()
        if error is not None:
            logger.warning("Kafka error %s at offset %s of %s", error.name(), message.offset(), route.topic)
            break
        if _is_delivery(message, route.subject):
            events.append(_materialization(message, route))
        # A consumed message has an offset.
        next_offset = message.offset() + 1  # ty: ignore[unsupported-operator]
        if clock() - started >= MAX_TICK_SECONDS:
            break
    return events, next_offset


def make_delivery_sensor(route: DeliveryRoute, open_consumer: Callable[[], DeliveryConsumer]) -> dg.SensorDefinition:
    """Build the sensor that reports delivery events as materializations of the delivery asset.

    Args:
        route: The names of the delivery chain.
        open_consumer: Makes a consumer for one tick.

    Returns:
        A sensor whose cursor is a ``DeliveryCursor`` as JSON. It starts at the beginning of the topic
        on another Kafka cluster, and keeps the cursor when the cluster gives no metadata.
    """

    @dg.sensor(
        name=route.delivery_sensor_name,
        default_status=dg.DefaultSensorStatus.RUNNING,
        minimum_interval_seconds=SENSOR_INTERVAL_SECONDS,
    )
    def delivery_sensor(context: dg.SensorEvaluationContext) -> dg.SensorResult:
        cursor = _parse_cursor(context.cursor)
        with closing(open_consumer()) as consumer:
            try:
                metadata = consumer.list_topics(timeout=IDLE_SECONDS)
            except KafkaException as err:
                logger.warning("Kafka gives no cluster metadata: %s", err.args[0].name())
                return dg.SensorResult(cursor=context.cursor)
            start = _start_on(cursor, metadata.cluster_id)
            events, next_offset = read_deliveries(consumer, start.next_offset, route)
        stored = DeliveryCursor(cluster_id=start.cluster_id, next_offset=next_offset)
        return dg.SensorResult(asset_events=events, cursor=stored.model_dump_json())

    return delivery_sensor
