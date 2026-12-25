# SPDX-License-Identifier: MPL-2.0
"""Gold event sensor: one CloudEvent on Kafka per gold materialization.

The sensor ``hr_gold_event_sensor`` (see ``make_gold_event_sensor``) runs after each successful run.
It reads the gold materializations of the run and publishes them with a ``confluent_kafka`` producer.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Protocol

import confluent_kafka
import dagster as dg
from confluent_kafka import KafkaError, Message

from srdp.events.model import (
    MAX_MODIFIED_AT_KEY,
    TOPIC,
    GoldEventSettings,
    GoldMaterializedEvent,
    encode_value,
    event_headers,
    kafka_client_config,
    subject,
)
from srdp.io.lake import table_ref
from srdp.layers import GOLD_SCHEMA

GOLD_EVENT_SENSOR_NAME = "hr_gold_event_sensor"
PRODUCER_CLIENT_ID = "hr-gold-event-sensor"
MESSAGE_TIMEOUT_MS = 8000
FLUSH_TIMEOUT_SECONDS = 10
ROW_COUNT_KEY = "dagster/row_count"

logger = logging.getLogger(__name__)

type Headers = list[tuple[str, str | bytes | None]]


class EventProducer(Protocol):
    """The part of a Kafka producer that the sensor uses."""

    def produce(
        self,
        topic: str,
        *,
        key: bytes,
        value: bytes,
        headers: Headers,
        on_delivery: Callable[[KafkaError | None, Message], None],
    ) -> None:
        """Queue one message."""
        ...

    def flush(self, timeout: float, /) -> int:
        """Wait for the queued messages and return how many are left."""
        ...


class GoldEventPublishError(RuntimeError):
    """Kafka did not take every gold event of a run."""


def kafka_producer(settings: GoldEventSettings) -> EventProducer:
    """Make the idempotent Kafka producer of the sensor.

    Args:
        settings: The Kafka settings.

    Returns:
        A producer that gives up on a message after ``MESSAGE_TIMEOUT_MS`` and logs through Python logging.
    """
    config = {
        **kafka_client_config(settings, PRODUCER_CLIENT_ID),
        "enable.idempotence": "true",
        "message.timeout.ms": str(MESSAGE_TIMEOUT_MS),
    }
    return confluent_kafka.Producer(config, logger=logger)


def _watermark(value: dg.MetadataValue, name: str) -> datetime | None:
    """Read the ``max_modified_at`` metadata value of the asset ``name``."""
    if isinstance(value, dg.NullMetadataValue):
        return None
    if isinstance(value, dg.TextMetadataValue) and value.text is not None:
        return datetime.fromisoformat(value.text)
    msg = f"{MAX_MODIFIED_AT_KEY} of {name} is {type(value).__name__}, expected text or null"
    raise ValueError(msg)


def event_from_materialization(materialization: dg.AssetMaterialization, run: dg.DagsterRun) -> GoldMaterializedEvent:
    """Build the event of one gold materialization from its row count and watermark only.

    Args:
        materialization: The materialization of a gold asset.
        run: The run that made it.

    Returns:
        The event.

    Raises:
        ValueError: The row count or the watermark is missing or has the wrong type.
    """
    path = list(materialization.asset_key.path)
    name = "/".join(path)
    metadata = materialization.metadata
    missing = [key for key in (ROW_COUNT_KEY, MAX_MODIFIED_AT_KEY) if key not in metadata]
    if missing:
        msg = f"materialization of {name} lacks {', '.join(missing)}"
        raise ValueError(msg)
    row_count = metadata[ROW_COUNT_KEY]
    if not isinstance(row_count, dg.IntMetadataValue) or row_count.value is None:
        msg = f"{ROW_COUNT_KEY} of {name} is {row_count!r}, expected an int"
        raise ValueError(msg)
    return GoldMaterializedEvent(
        asset_key=path,
        table=table_ref(path),
        run_id=run.run_id,
        job_name=run.job_name,
        row_count=row_count.value,
        max_modified_at=_watermark(metadata[MAX_MODIFIED_AT_KEY], name),
    )


def gold_events(instance: dg.DagsterInstance, run: dg.DagsterRun) -> list[tuple[GoldMaterializedEvent, datetime]]:
    """Build the events of the gold materializations of a run.

    Args:
        instance: The Dagster instance that holds the event log.
        run: The run.

    Returns:
        Each gold event with the UTC time of its materialization, in event log order.
    """
    records = instance.get_records_for_run(run.run_id, of_type=dg.DagsterEventType.ASSET_MATERIALIZATION).records
    return [
        (
            event_from_materialization(materialization, run),
            datetime.fromtimestamp(record.event_log_entry.timestamp, tz=UTC),
        )
        for record in records
        if (materialization := record.asset_materialization) is not None
        and materialization.asset_key.path[0] == GOLD_SCHEMA
    ]


def publish_events(
    producer: EventProducer,
    events: Sequence[tuple[GoldMaterializedEvent, datetime]],
    source: str,
    log: logging.Logger,
) -> None:
    """Send the events to ``TOPIC`` and wait until Kafka has them.

    Args:
        producer: The Kafka producer.
        events: The events with their materialization time.
        source: The ``ce_source`` of the messages.
        log: The logger that gets one line per delivered event.

    Raises:
        GoldEventPublishError: A delivery failed or a message is left after the flush.
    """
    errors: list[KafkaError] = []

    def on_delivery(error: KafkaError | None, message: Message) -> None:
        if error is not None:
            errors.append(error)
            return
        key = (message.key() or b"").decode("utf-8")
        log.info("Published %s to partition %s at offset %s", key, message.partition(), message.offset())

    for event, materialized_at in events:
        headers: Headers = list(event_headers(event, materialized_at, source))
        producer.produce(
            TOPIC,
            key=subject(event).encode("utf-8"),
            value=encode_value(event),
            headers=headers,
            on_delivery=on_delivery,
        )
    unflushed = producer.flush(FLUSH_TIMEOUT_SECONDS)
    if errors or unflushed > 0:
        first = errors[0] if errors else "none"
        run_id = events[0][0].run_id
        msg = f"run {run_id}: {len(errors)} failed and {unflushed} unflushed gold events, first Kafka error: {first}"
        raise GoldEventPublishError(msg)


def make_gold_event_sensor(settings: GoldEventSettings, source: str) -> dg.SensorDefinition:
    """Build the sensor that publishes the gold events of every successful run.

    Args:
        settings: The Kafka settings.
        source: The ``ce_source`` of the messages.

    Returns:
        A run-status sensor on SUCCESS that is running by default.
    """

    @dg.run_status_sensor(
        name=GOLD_EVENT_SENSOR_NAME,
        run_status=dg.DagsterRunStatus.SUCCESS,
        default_status=dg.DefaultSensorStatus.RUNNING,
    )
    def hr_gold_event_sensor(context: dg.RunStatusSensorContext) -> None:
        run = context.dagster_run
        events = gold_events(context.instance, run)
        if not events:
            return
        publish_events(kafka_producer(settings), events, source, context.log)

    return hr_gold_event_sensor
