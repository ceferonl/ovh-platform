# SPDX-License-Identifier: MPL-2.0
import json
import logging
from collections.abc import Iterator

import confluent_kafka as ck
import dagster as dg
import pytest
from dagster import MetadataValue
from tests.events.fakes import FakeProducer, ProducerFactory, success_context, synthetic_asset

from srdp.events.model import MAX_MODIFIED_AT_KEY, TOPIC, GoldEventSettings
from srdp.events.sensor import (
    GoldEventPublishError,
    gold_events,
    kafka_producer,
    make_gold_event_sensor,
    publish_events,
)

WATERMARK = "2026-12-22T08:09:41.123456Z"
ROW_COUNT = 3
SOURCE = "/srdp/education"
pytestmark = pytest.mark.usefixtures("gold_events_env")
WATERMARKED: dict[str, MetadataValue] = {
    "dagster/row_count": MetadataValue.int(ROW_COUNT),
    MAX_MODIFIED_AT_KEY: MetadataValue.text(WATERMARK),
}


@pytest.fixture
def instance() -> Iterator[dg.DagsterInstance]:
    """An ephemeral Dagster instance."""
    with dg.instance_for_test() as test_instance:
        yield test_instance


@pytest.fixture
def settings() -> GoldEventSettings:
    """Kafka settings from the synthetic ``GOLD_EVENTS_*`` variables."""
    return GoldEventSettings()


@pytest.fixture
def mixed_run(instance) -> dg.RunStatusSensorContext:
    """Sensor context of a run with two gold and one silver materialization."""
    assets = [
        synthetic_asset(["gold", "hr_a"], WATERMARKED),
        synthetic_asset(["gold", "hr_b"], WATERMARKED),
        synthetic_asset(["silver", "hr_c"], WATERMARKED),
    ]
    return success_context(instance, assets)


@pytest.fixture
def factory(monkeypatch) -> ProducerFactory:
    """A fake producer factory in place of ``kafka_producer``."""
    fake = ProducerFactory(FakeProducer())
    monkeypatch.setattr("srdp.events.sensor.kafka_producer", fake)
    return fake


def test_sensor_publishes_one_event_per_gold(settings, factory, mixed_run):
    """A run with two gold assets gives one message per gold asset, keyed by asset key."""
    make_gold_event_sensor(settings, SOURCE)(mixed_run)

    calls = factory.producer.calls
    assert sorted(call.key for call in calls) == [b"gold/hr_a", b"gold/hr_b"]
    assert {call.topic for call in calls} == {TOPIC}
    by_key = {call.key: call for call in calls}
    assert by_key[b"gold/hr_a"].headers["ce_id"] == f"{mixed_run.dagster_run.run_id}:gold/hr_a"
    assert {call.headers["ce_source"] for call in calls} == {SOURCE}


def test_event_value_has_six_fields(settings, factory, mixed_run):
    """The value holds the six event fields and none of the other metadata."""
    make_gold_event_sensor(settings, SOURCE)(mixed_run)

    value = json.loads(factory.producer.calls[0].value)
    assert set(value) == {"asset_key", "table", "run_id", "job_name", "row_count", "max_modified_at"}
    assert value["table"] == "ducklake.gold.hr_a"
    assert value["job_name"] == mixed_run.dagster_run.job_name
    assert value["row_count"] == ROW_COUNT
    assert value["max_modified_at"] == WATERMARK


def test_publish_logs_to_given_logger(mixed_run, caplog):
    """Each delivered event logs key, partition and offset on the passed logger."""
    run = mixed_run.dagster_run
    events = gold_events(mixed_run.instance, run)
    log = logging.getLogger("test.publish")

    with caplog.at_level(logging.INFO, logger="test.publish"):
        publish_events(FakeProducer(), events, SOURCE, log)

    assert "Published gold/hr_a to partition 0 at offset 0" in caplog.messages[0]
    assert len(caplog.messages) == 2


def test_run_without_gold_skips_producer(settings, factory, instance):
    """A run without a gold materialization makes no producer."""
    context = success_context(instance, [synthetic_asset(["silver", "hr_c"], WATERMARKED)])

    make_gold_event_sensor(settings, SOURCE)(context)

    assert factory.made == 0


def test_missing_watermark_names_asset(settings, factory, instance):
    """A gold materialization without the watermark fails with its asset key and sends nothing."""
    context = success_context(
        instance, [synthetic_asset(["gold", "hr_a"], {"dagster/row_count": MetadataValue.int(ROW_COUNT)})]
    )

    with pytest.raises(ValueError, match="gold/hr_a"):
        make_gold_event_sensor(settings, SOURCE)(context)
    assert factory.producer.calls == []


def test_delivery_error_fails_the_tick(settings, factory, mixed_run):
    """A delivery error fails the tick with the run id and the Kafka error."""
    factory.producer.error = ck.KafkaError(ck.KafkaError._MSG_TIMED_OUT)

    with pytest.raises(GoldEventPublishError, match=mixed_run.dagster_run.run_id) as raised:
        make_gold_event_sensor(settings, SOURCE)(mixed_run)
    assert "_MSG_TIMED_OUT" in str(raised.value)


def test_unflushed_message_fails_the_tick(settings, factory, mixed_run):
    """A message left after flush fails the tick with the run id."""
    factory.producer.unflushed = 1

    with pytest.raises(GoldEventPublishError, match=mixed_run.dagster_run.run_id):
        make_gold_event_sensor(settings, SOURCE)(mixed_run)


def test_twice_gives_same_ce_id(settings, factory, mixed_run):
    """Publishing the same run twice gives two messages with the same ce_id."""
    sensor = make_gold_event_sensor(settings, SOURCE)
    sensor(mixed_run)
    sensor(mixed_run)

    calls = factory.producer.calls
    assert len(calls) == 4
    assert calls[0].headers["ce_id"] == calls[2].headers["ce_id"]


def test_producer_config_is_bounded(settings, monkeypatch):
    """The producer is idempotent, times out after 8 s, names itself and logs through Python."""
    made = []
    monkeypatch.setattr(ck, "Producer", lambda config, **kwargs: made.append((config, kwargs)))

    kafka_producer(settings)

    ((config, kwargs),) = made
    assert config["enable.idempotence"] == "true"
    assert config["message.timeout.ms"] == "8000"
    assert config["client.id"] == "hr-gold-event-sensor"
    assert "logger" in kwargs
