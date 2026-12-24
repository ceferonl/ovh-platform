# SPDX-License-Identifier: MPL-2.0
import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field

import confluent_kafka as ck
import dagster as dg
import pytest
from confluent_kafka import OFFSET_BEGINNING, TopicPartition
from confluent_kafka.admin import ClusterMetadata

from etl.events import EVENT_TYPE
from etl.uc3 import (
    DELIVERED_TOPIC,
    DELIVERY_ASSET_KEY,
    DELIVERY_SUBJECT,
    UC3_SENSOR_INTERVAL_SECONDS,
    Uc3DeliveryEventSettings,
)
from etl.uc3_delivery_sensor import (
    DELIVERY_SENSOR_GROUP,
    DELIVERY_SENSOR_NAME,
    IDLE_SECONDS,
    MAX_MESSAGES,
    MAX_TICK_SECONDS,
    DeliveryEventError,
    kafka_delivery_consumer,
    make_uc3_delivery_sensor,
    read_deliveries,
)

VALUE = b"""{
  "asset_key": ["uc3", "hr_csv_delivery"],
  "source_ce_id": "3417c8a5-1430-48af-badb-9518dc7ccccb:gold/hr_employee",
  "run_id": "3417c8a5-1430-48af-badb-9518dc7ccccb",
  "file_name": "hr-medewerkers-3417c8a5-1430-48af-badb-9518dc7ccccb.csv",
  "changed_since": null,
  "max_modified_at": "2026-12-22T08:09:41.123456Z",
  "replay": false,
  "row_count": 1
}"""


@dataclass
class FakeMessage:
    """A Kafka message with the accessors of ``confluent_kafka.Message`` that the sensor reads."""

    message_offset: int
    message_headers: list[tuple[str, bytes]]
    message_value: bytes | None
    message_error: ck.KafkaError | None = None

    def offset(self) -> int:
        """Return the offset."""
        return self.message_offset

    def headers(self) -> list[tuple[str, bytes]]:
        """Return the headers."""
        return self.message_headers

    def value(self) -> bytes | None:
        """Return the value."""
        return self.message_value

    def error(self) -> ck.KafkaError | None:
        """Return the error."""
        return self.message_error


@dataclass
class FakeConsumer:
    """A consumer of one cluster that gives its messages in order and then ``None``."""

    messages: list[FakeMessage] = field(default_factory=list)
    cluster_id: str | None = "cluster-1"
    metadata_error: ck.KafkaException | None = None
    metadata_timeouts: list[float] = field(default_factory=list)
    assigned: list[TopicPartition] = field(default_factory=list)
    timeouts: list[float] = field(default_factory=list)
    closed: int = 0

    def list_topics(self, *, timeout: float) -> ClusterMetadata:
        """Return metadata with the cluster ID, or raise the error."""
        self.metadata_timeouts.append(timeout)
        if self.metadata_error is not None:
            raise self.metadata_error
        metadata = ClusterMetadata()
        metadata.cluster_id = self.cluster_id
        return metadata

    def assign(self, partitions: list[TopicPartition], /) -> None:
        """Record the partitions."""
        self.assigned = partitions

    def poll(self, timeout: float, /) -> FakeMessage | None:
        """Return the next message or ``None``."""
        self.timeouts.append(timeout)
        return self.messages.pop(0) if self.messages else None

    def close(self) -> None:
        """Count the close."""
        self.closed += 1


def delivery(
    offset: int,
    subject: str = DELIVERY_SUBJECT,
    event_type: str = EVENT_TYPE,
    value: bytes = VALUE,
    error: ck.KafkaError | None = None,
) -> FakeMessage:
    """Make a delivery message with the CloudEvents headers."""
    headers = [("ce_type", event_type.encode()), ("ce_subject", subject.encode())]
    return FakeMessage(offset, headers, value, error)


def fake_clock(*times: float):
    """Return a clock that gives the times in order and then the last one."""
    ticks = iter(times)
    last = times[-1]

    def clock() -> float:
        return next(ticks, last)

    return clock


@pytest.fixture
def instance() -> Iterator[dg.DagsterInstance]:
    """An ephemeral Dagster instance."""
    with dg.instance_for_test() as test_instance:
        yield test_instance


def test_first_tick_starts_at_beginning(instance):
    """Without a cursor the sensor assigns partition 0 at OFFSET_BEGINNING."""
    consumer = FakeConsumer()
    sensor = make_uc3_delivery_sensor(lambda: consumer)

    sensor(dg.build_sensor_context(instance=instance))

    assert consumer.assigned == [TopicPartition("srdp.uc3.delivered", 0, OFFSET_BEGINNING)]


def tick(instance: dg.DagsterInstance, consumer: FakeConsumer, cursor: str | None) -> dg.SensorResult:
    """Evaluate the sensor once with this consumer and cursor."""
    return make_uc3_delivery_sensor(lambda: consumer)(dg.build_sensor_context(cursor=cursor, instance=instance))


def test_same_cluster_continues(instance):
    """On the cluster of the cursor, the sensor starts at its offset and stores the offset after the last message."""
    consumer = FakeConsumer([delivery(offset=7), delivery(offset=8)])

    result = tick(instance, consumer, '{"cluster_id": "cluster-1", "next_offset": 7}')

    assert consumer.assigned == [TopicPartition(DELIVERED_TOPIC, 0, 7)]
    assert len(result.asset_events) == 2
    assert json.loads(result.cursor) == {"cluster_id": "cluster-1", "next_offset": 9}


def test_new_cluster_starts_at_beginning(instance):
    """The first delivery of a second Kafka is reported, although the cursor of the first Kafka is past its offset."""
    first = tick(instance, FakeConsumer([delivery(offset=0)], cluster_id="cluster-1"), None)
    assert json.loads(first.cursor) == {"cluster_id": "cluster-1", "next_offset": 1}
    second_kafka = FakeConsumer([delivery(offset=0)], cluster_id="cluster-2")

    second = tick(instance, second_kafka, first.cursor)

    assert second_kafka.assigned == [TopicPartition(DELIVERED_TOPIC, 0, OFFSET_BEGINNING)]
    assert len(second.asset_events) == 1
    assert json.loads(second.cursor) == {"cluster_id": "cluster-2", "next_offset": 1}


@pytest.mark.parametrize(("cursor", "offset"), [("12", 12), ("-2", OFFSET_BEGINNING)])
def test_integer_cursor_keeps_offset(instance, cursor, offset):
    """A cursor that is only an offset belongs to the current cluster, also without a new message."""
    consumer = FakeConsumer()

    result = tick(instance, consumer, cursor)

    assert consumer.assigned == [TopicPartition(DELIVERED_TOPIC, 0, offset)]
    assert json.loads(result.cursor) == {"cluster_id": "cluster-1", "next_offset": offset}


@pytest.mark.parametrize("cursor", ["12", '{"cluster_id": "cluster-1", "next_offset": 12}', None])
def test_silent_broker_keeps_cursor(instance, caplog, cursor):
    """Without cluster metadata the tick reads nothing, keeps the cursor as it is and closes the consumer."""
    error = ck.KafkaException(ck.KafkaError(ck.KafkaError._TRANSPORT))
    consumer = FakeConsumer([delivery(offset=0)], metadata_error=error)

    with caplog.at_level(logging.WARNING, logger="etl.uc3_delivery_sensor"):
        result = tick(instance, consumer, cursor)

    assert (result.asset_events, result.cursor) == ([], cursor)
    assert (consumer.assigned, consumer.closed) == ([], 1)
    assert "_TRANSPORT" in caplog.text


def test_metadata_waits_idle_timeout(instance):
    """The wait for the metadata is as long as one poll, so a tick without a broker takes no longer than one poll."""
    consumer = FakeConsumer()
    tick(instance, consumer, None)
    assert consumer.metadata_timeouts == [IDLE_SECONDS]


def test_unknown_cluster_id_keeps_offset(instance):
    """A broker that gives no cluster ID does not move the offset and does not erase the known ID."""
    consumer = FakeConsumer([delivery(offset=7)], cluster_id=None)

    result = tick(instance, consumer, '{"cluster_id": "cluster-1", "next_offset": 7}')

    assert consumer.assigned == [TopicPartition(DELIVERED_TOPIC, 0, 7)]
    assert json.loads(result.cursor) == {"cluster_id": "cluster-1", "next_offset": 8}


def test_delivery_becomes_materialization():
    """A delivery event becomes one materialization with the metadata of the value."""
    (mat,), next_offset = read_deliveries(FakeConsumer([delivery(offset=7)]), 7)
    assert (mat.asset_key, next_offset) == (DELIVERY_ASSET_KEY, 8)
    assert mat.metadata["dagster/row_count"] == dg.MetadataValue.int(1)


def test_other_subject_is_skipped():
    """A message with another ce_subject gives no event and moves the offset."""
    assert read_deliveries(FakeConsumer([delivery(offset=3, subject="gold/hr_employee")]), 3) == ([], 4)


def test_other_type_is_skipped():
    """A message with another ce_type gives no event and moves the offset."""
    assert read_deliveries(FakeConsumer([delivery(offset=3, event_type="other.type")]), 3) == ([], 4)


def test_bad_value_names_offset():
    """An unparsable value raises DeliveryEventError with its offset."""
    with pytest.raises(DeliveryEventError, match="offset 5"):
        read_deliveries(FakeConsumer([delivery(offset=5, value=b"{}")]), 5)


def test_bad_value_not_in_message():
    """The error message names the offset and not the value."""
    with pytest.raises(DeliveryEventError) as raised:
        read_deliveries(FakeConsumer([delivery(offset=5, value=b'{"secret": "hunter2"}')]), 5)
    assert "hunter2" not in str(raised.value)


def test_empty_topic_keeps_cursor(instance):
    """No message within one cluster keeps the offset and gives no events."""
    result = tick(instance, FakeConsumer(), '{"cluster_id": "cluster-1", "next_offset": 12}')

    assert result.asset_events == []
    assert json.loads(result.cursor) == {"cluster_id": "cluster-1", "next_offset": 12}


def test_polls_with_idle_timeout():
    """The consumer polls with IDLE_SECONDS."""
    consumer = FakeConsumer([delivery(offset=0)])
    read_deliveries(consumer, 0)
    assert consumer.timeouts == [IDLE_SECONDS, IDLE_SECONDS]


def test_stops_after_max_messages():
    """Reading stops after MAX_MESSAGES messages."""
    consumer = FakeConsumer([delivery(offset=n, subject="x") for n in range(MAX_MESSAGES + 5)])
    events, next_offset = read_deliveries(consumer, 0)
    assert (events, next_offset) == ([], MAX_MESSAGES)


def test_stops_after_max_tick_seconds():
    """A clock past MAX_TICK_SECONDS stops reading with the offset of the last message read."""
    consumer = FakeConsumer([delivery(offset=n) for n in range(5)])
    clock = fake_clock(0.0, 1.0, MAX_TICK_SECONDS + 1)

    events, next_offset = read_deliveries(consumer, 0, clock)

    assert (len(events), next_offset) == (2, 2)
    assert len(consumer.messages) == 3


def test_consumer_closed_on_error(instance):
    """The consumer closes also when a value fails."""
    consumer = FakeConsumer([delivery(offset=5, value=b"{}")])
    with pytest.raises(DeliveryEventError):
        tick(instance, consumer, "5")
    assert consumer.closed == 1


def test_consumer_closed_after_read(instance):
    """The consumer closes after a normal read."""
    consumer = FakeConsumer([delivery(offset=1)])
    tick(instance, consumer, "1")
    assert consumer.closed == 1


def test_message_error_stops_without_moving(caplog):
    """A message with an error stops reading, keeps the offset and logs the error code."""
    error = ck.KafkaError(ck.KafkaError._TRANSPORT)
    consumer = FakeConsumer([delivery(offset=4), delivery(offset=5, error=error), delivery(offset=6)])

    with caplog.at_level(logging.WARNING, logger="etl.uc3_delivery_sensor"):
        events, next_offset = read_deliveries(consumer, 4)

    assert (len(events), next_offset) == (1, 5)
    assert "_TRANSPORT" in caplog.text


def test_consumer_never_commits(monkeypatch):
    """The config has auto commit off and the group of the sensor."""
    made = []
    monkeypatch.setattr("etl.uc3_delivery_sensor.confluent_kafka.Consumer", made.append)
    monkeypatch.setenv("UC3_EVENTS_BOOTSTRAP_SERVERS", "kafka.example.test:9092")
    monkeypatch.setenv("UC3_EVENTS_USERNAME", "uc3")
    monkeypatch.setenv("UC3_EVENTS_PASSWORD", "synthetic-password")
    settings = Uc3DeliveryEventSettings()

    kafka_delivery_consumer(settings)

    (config,) = made
    assert (config["enable.auto.commit"], config["group.id"]) == (False, DELIVERY_SENSOR_GROUP)
    assert config["enable.auto.offset.store"] is False
    assert config["auto.offset.reset"] == "earliest"
    assert config["sasl.mechanism"] == "PLAIN"


def test_sensor_name():
    """The sensor has the fixed name."""
    assert make_uc3_delivery_sensor(FakeConsumer).name == DELIVERY_SENSOR_NAME


def test_sensor_interval_is_30_seconds():
    """The sensor ticks every 30 seconds."""
    assert make_uc3_delivery_sensor(FakeConsumer).minimum_interval_seconds == UC3_SENSOR_INTERVAL_SECONDS == 30
