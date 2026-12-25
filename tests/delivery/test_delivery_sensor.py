# SPDX-License-Identifier: MPL-2.0
import json
import logging

import confluent_kafka as ck
import dagster as dg
import pytest
from confluent_kafka import OFFSET_BEGINNING
from tests.delivery.fakes import ROUTE, FakeConsumer, delivery

from srdp.delivery.delivery_sensor import (
    IDLE_SECONDS,
    MAX_MESSAGES,
    MAX_TICK_SECONDS,
    DeliveryEventError,
    kafka_delivery_consumer,
    make_delivery_sensor,
    read_deliveries,
)
from srdp.delivery.model import DeliveryEventSettings


def fake_clock(*times: float):
    """Return a clock that gives the times in order and then the last one."""
    ticks = iter(times)
    last = times[-1]

    def clock() -> float:
        return next(ticks, last)

    return clock


def test_first_tick_starts_at_beginning(dagster_instance):
    """Without a cursor the sensor assigns partition 0 at OFFSET_BEGINNING."""
    consumer = FakeConsumer()
    sensor = make_delivery_sensor(ROUTE, lambda: consumer)

    sensor(dg.build_sensor_context(instance=dagster_instance))

    assert [(part.topic, part.partition, part.offset) for part in consumer.assigned] == [
        ("demo.edu.delivered", 0, OFFSET_BEGINNING)
    ]


def tick(instance: dg.DagsterInstance, consumer: FakeConsumer, cursor: str | None) -> dg.SensorResult:
    """Evaluate the sensor once with this consumer and cursor."""
    return make_delivery_sensor(ROUTE, lambda: consumer)(dg.build_sensor_context(cursor=cursor, instance=instance))


def test_same_cluster_continues(dagster_instance):
    """On the cluster of the cursor, the sensor starts at its offset and stores the offset after the last message."""
    consumer = FakeConsumer([delivery(offset=7), delivery(offset=8)])

    result = tick(dagster_instance, consumer, '{"cluster_id": "cluster-1", "next_offset": 7}')

    assert [(part.topic, part.partition, part.offset) for part in consumer.assigned] == [(ROUTE.topic, 0, 7)]
    assert len(result.asset_events) == 2
    assert json.loads(result.cursor) == {"cluster_id": "cluster-1", "next_offset": 9}


def test_new_cluster_starts_at_beginning(dagster_instance):
    """The first delivery of a second Kafka is reported, although the cursor of the first Kafka is past its offset."""
    first = tick(dagster_instance, FakeConsumer([delivery(offset=0)], cluster_id="cluster-1"), None)
    assert json.loads(first.cursor) == {"cluster_id": "cluster-1", "next_offset": 1}
    second_kafka = FakeConsumer([delivery(offset=0)], cluster_id="cluster-2")

    second = tick(dagster_instance, second_kafka, first.cursor)

    assert [(part.topic, part.partition, part.offset) for part in second_kafka.assigned] == [
        (ROUTE.topic, 0, OFFSET_BEGINNING)
    ]
    assert len(second.asset_events) == 1
    assert json.loads(second.cursor) == {"cluster_id": "cluster-2", "next_offset": 1}


@pytest.mark.parametrize(("cursor", "offset"), [("12", 12), ("-2", OFFSET_BEGINNING)])
def test_integer_cursor_keeps_offset(dagster_instance, cursor, offset):
    """A cursor that is only an offset belongs to the current cluster, also without a new message."""
    consumer = FakeConsumer()

    result = tick(dagster_instance, consumer, cursor)

    assert [(part.topic, part.partition, part.offset) for part in consumer.assigned] == [(ROUTE.topic, 0, offset)]
    assert json.loads(result.cursor) == {"cluster_id": "cluster-1", "next_offset": offset}


@pytest.mark.parametrize("cursor", ["12", '{"cluster_id": "cluster-1", "next_offset": 12}', None])
def test_silent_broker_keeps_cursor(dagster_instance, caplog, cursor):
    """Without cluster metadata the tick reads nothing, keeps the cursor as it is and closes the consumer."""
    error = ck.KafkaException(ck.KafkaError(ck.KafkaError._TRANSPORT))
    consumer = FakeConsumer([delivery(offset=0)], metadata_error=error)

    with caplog.at_level(logging.WARNING, logger="srdp.delivery.delivery_sensor"):
        result = tick(dagster_instance, consumer, cursor)

    assert (result.asset_events, result.cursor) == ([], cursor)
    assert (consumer.assigned, consumer.closed) == ([], 1)
    assert "_TRANSPORT" in caplog.text


def test_metadata_waits_idle_timeout(dagster_instance):
    """The wait for the metadata is as long as one poll, so a tick without a broker takes no longer than one poll."""
    consumer = FakeConsumer()
    tick(dagster_instance, consumer, None)
    assert consumer.metadata_timeouts == [IDLE_SECONDS]


def test_unknown_cluster_id_keeps_offset(dagster_instance):
    """A broker that gives no cluster ID does not move the offset and does not erase the known ID."""
    consumer = FakeConsumer([delivery(offset=7)], cluster_id=None)

    result = tick(dagster_instance, consumer, '{"cluster_id": "cluster-1", "next_offset": 7}')

    assert [(part.topic, part.partition, part.offset) for part in consumer.assigned] == [(ROUTE.topic, 0, 7)]
    assert json.loads(result.cursor) == {"cluster_id": "cluster-1", "next_offset": 8}


def test_delivery_becomes_materialization():
    """A delivery event becomes one materialization with the metadata of the value."""
    (mat,), next_offset = read_deliveries(FakeConsumer([delivery(offset=7)]), 7, ROUTE)
    assert (mat.asset_key, next_offset) == (ROUTE.delivery_asset_key, 8)
    assert mat.metadata["dagster/row_count"] == dg.MetadataValue.int(1)


def test_other_type_is_skipped():
    """A message with another ce_type gives no event and moves the offset."""
    assert read_deliveries(FakeConsumer([delivery(offset=3, event_type="other.type")]), 3, ROUTE) == ([], 4)


def test_bad_value_names_offset():
    """An unparsable value raises DeliveryEventError with its offset."""
    with pytest.raises(DeliveryEventError, match="offset 5"):
        read_deliveries(FakeConsumer([delivery(offset=5, value=b"{}")]), 5, ROUTE)


def test_bad_value_not_in_message():
    """The error message names the offset and not the value."""
    with pytest.raises(DeliveryEventError) as raised:
        read_deliveries(FakeConsumer([delivery(offset=5, value=b'{"secret": "hunter2"}')]), 5, ROUTE)
    assert "hunter2" not in str(raised.value)


def test_empty_topic_keeps_cursor(dagster_instance):
    """No message within one cluster keeps the offset and gives no events."""
    result = tick(dagster_instance, FakeConsumer(), '{"cluster_id": "cluster-1", "next_offset": 12}')

    assert result.asset_events == []
    assert json.loads(result.cursor) == {"cluster_id": "cluster-1", "next_offset": 12}


def test_polls_with_idle_timeout():
    """The consumer polls with IDLE_SECONDS."""
    consumer = FakeConsumer([delivery(offset=0)])
    read_deliveries(consumer, 0, ROUTE)
    assert consumer.timeouts == [IDLE_SECONDS, IDLE_SECONDS]


def test_stops_after_max_messages():
    """Reading stops after MAX_MESSAGES messages."""
    consumer = FakeConsumer([delivery(offset=n, subject="x") for n in range(MAX_MESSAGES + 5)])
    events, next_offset = read_deliveries(consumer, 0, ROUTE)
    assert (events, next_offset) == ([], MAX_MESSAGES)


def test_stops_after_max_tick_seconds():
    """A clock past MAX_TICK_SECONDS stops reading with the offset of the last message read."""
    consumer = FakeConsumer([delivery(offset=n) for n in range(5)])
    clock = fake_clock(0.0, 1.0, MAX_TICK_SECONDS + 1)

    events, next_offset = read_deliveries(consumer, 0, ROUTE, clock)

    assert (len(events), next_offset) == (2, 2)
    assert len(consumer.messages) == 3


def test_consumer_closed_on_error(dagster_instance):
    """The consumer closes also when a value fails."""
    consumer = FakeConsumer([delivery(offset=5, value=b"{}")])
    with pytest.raises(DeliveryEventError):
        tick(dagster_instance, consumer, "5")
    assert consumer.closed == 1


def test_consumer_closed_after_read(dagster_instance):
    """The consumer closes after a normal read."""
    consumer = FakeConsumer([delivery(offset=1)])
    tick(dagster_instance, consumer, "1")
    assert consumer.closed == 1


def test_message_error_stops_without_moving(caplog):
    """A message with an error stops reading, keeps the offset and logs the error code."""
    error = ck.KafkaError(ck.KafkaError._TRANSPORT)
    consumer = FakeConsumer([delivery(offset=4), delivery(offset=5, error=error), delivery(offset=6)])

    with caplog.at_level(logging.WARNING, logger="srdp.delivery.delivery_sensor"):
        events, next_offset = read_deliveries(consumer, 4, ROUTE)

    assert (len(events), next_offset) == (1, 5)
    assert "_TRANSPORT" in caplog.text


def test_consumer_never_commits(monkeypatch):
    """The config has auto commit off and the group of the caller."""
    made = []
    monkeypatch.setattr("srdp.delivery.delivery_sensor.confluent_kafka.Consumer", made.append)
    settings = DeliveryEventSettings.model_validate(
        {"bootstrap_servers": "kafka.example.test:9092", "username": "edu", "password": "synthetic-password"}
    )

    kafka_delivery_consumer(settings, ROUTE.consumer_group)

    (config,) = made
    assert (config["enable.auto.commit"], config["group.id"]) == (False, "edu-delivery-group")
    assert config["enable.auto.offset.store"] is False
    assert config["auto.offset.reset"] == "earliest"
    assert config["sasl.mechanism"] == "PLAIN"


def test_message_of_other_subject_is_skipped():
    """An event with a subject other than route.subject gives no materialization and moves the offset."""
    consumer = FakeConsumer([delivery(offset=3, subject="uc3/hr_csv_delivery")])

    assert read_deliveries(consumer, 3, ROUTE) == ([], 4)


def test_sensor_name_and_interval():
    """The sensor has the name of the route and ticks every 30 seconds."""
    sensor = make_delivery_sensor(ROUTE, FakeConsumer)

    assert (sensor.name, sensor.minimum_interval_seconds) == ("edu_delivery_sensor", 30)
    assert sensor.default_status == dg.DefaultSensorStatus.RUNNING
