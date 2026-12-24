# SPDX-License-Identifier: MPL-2.0
import importlib
import json
import logging
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

import confluent_kafka as ck
import dagster as dg
import pytest
from dagster import MetadataValue
from pydantic import ValidationError
from tests.lake_connection import connect_lake

from etl.event_sensor import (
    GOLD_EVENT_SENSOR_NAME,
    GoldEventPublishError,
    gold_events,
    kafka_producer,
    make_gold_event_sensor,
    publish_events,
)
from etl.events import MAX_MODIFIED_AT_KEY, TOPIC, GoldEventSettings

WATERMARK = "2026-12-22T08:09:41.123456Z"
ROW_COUNT = 3
WATERMARKED: dict[str, MetadataValue] = {
    "dagster/row_count": MetadataValue.int(ROW_COUNT),
    MAX_MODIFIED_AT_KEY: MetadataValue.text(WATERMARK),
}


@dataclass(frozen=True)
class ProduceCall:
    """One call of ``produce`` on the fake producer."""

    topic: str
    key: bytes
    value: bytes
    headers: dict[str, str]


@dataclass
class FakeProducer:
    """A producer that records ``produce`` calls and reports them on ``flush``."""

    error: ck.KafkaError | None = None
    unflushed: int = 0
    calls: list[ProduceCall] = field(default_factory=list)
    _pending: list[tuple[ProduceCall, Callable[[ck.KafkaError | None, ck.Message], None]]] = field(default_factory=list)

    def produce(
        self,
        topic: str,
        *,
        key: bytes,
        value: bytes,
        headers: list[tuple[str, bytes]],
        on_delivery: Callable[[ck.KafkaError | None, ck.Message], None],
    ) -> None:
        """Record the call and keep its callback until ``flush``."""
        call = ProduceCall(topic, key, value, {name: raw.decode() for name, raw in headers})
        self.calls.append(call)
        self._pending.append((call, on_delivery))

    def flush(self, timeout: float, /) -> int:
        """Call every pending callback with the configured error and return ``unflushed``."""
        del timeout
        for offset, (call, on_delivery) in enumerate(self._pending):
            message = ck.Message(topic=call.topic, partition=0, offset=offset, key=call.key, value=call.value)
            on_delivery(self.error, message)
        self._pending = []
        return self.unflushed


@dataclass
class ProducerFactory:
    """Stands in for ``kafka_producer`` and counts how often the sensor made a producer."""

    producer: FakeProducer
    made: int = 0

    def __call__(self, settings: GoldEventSettings) -> FakeProducer:
        """Return the one fake producer."""
        del settings
        self.made += 1
        return self.producer


def _synthetic_asset(path: Sequence[str], metadata: Mapping[str, MetadataValue]) -> dg.AssetsDefinition:
    @dg.asset(key=list(path))
    def synthetic() -> dg.Output[int]:
        return dg.Output[int](1, metadata=metadata)

    return synthetic


def _success_context(
    instance: dg.DagsterInstance, assets: Sequence[dg.AssetsDefinition], resources: Mapping[str, object] | None = None
) -> dg.RunStatusSensorContext:
    result = dg.materialize(list(assets), resources=resources, instance=instance, raise_on_error=True)
    record = instance.get_records_for_run(result.run_id, of_type=dg.DagsterEventType.RUN_SUCCESS).records[0]
    event = record.event_log_entry.dagster_event
    assert event is not None
    return dg.build_run_status_sensor_context(
        sensor_name=GOLD_EVENT_SENSOR_NAME,
        dagster_instance=instance,
        dagster_run=result.dagster_run,
        dagster_event=event,
    )


def _load_defs() -> dg.Definitions:
    return importlib.reload(importlib.import_module("etl.definitions")).defs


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
        _synthetic_asset(["gold", "hr_a"], WATERMARKED),
        _synthetic_asset(["gold", "hr_b"], WATERMARKED),
        _synthetic_asset(["silver", "hr_c"], WATERMARKED),
    ]
    return _success_context(instance, assets)


@pytest.fixture
def factory(monkeypatch) -> ProducerFactory:
    """A fake producer factory in place of ``kafka_producer``."""
    fake = ProducerFactory(FakeProducer())
    monkeypatch.setattr("etl.event_sensor.kafka_producer", fake)
    return fake


def test_sensor_publishes_one_event_per_gold(settings, factory, mixed_run):
    """A run with two gold assets gives one message per gold asset, keyed by asset key."""
    make_gold_event_sensor(settings)(mixed_run)

    calls = factory.producer.calls
    assert sorted(call.key for call in calls) == [b"gold/hr_a", b"gold/hr_b"]
    assert {call.topic for call in calls} == {TOPIC}
    by_key = {call.key: call for call in calls}
    assert by_key[b"gold/hr_a"].headers["ce_id"] == f"{mixed_run.dagster_run.run_id}:gold/hr_a"


def test_event_value_has_six_fields(settings, factory, mixed_run):
    """The value holds the six event fields and none of the other metadata."""
    make_gold_event_sensor(settings)(mixed_run)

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
        publish_events(FakeProducer(), events, run.run_id, log)

    assert "Published gold/hr_a to partition 0 at offset 0" in caplog.messages[0]
    assert len(caplog.messages) == 2


def test_run_without_gold_skips_producer(settings, factory, instance):
    """A run without a gold materialization makes no producer."""
    context = _success_context(instance, [_synthetic_asset(["silver", "hr_c"], WATERMARKED)])

    make_gold_event_sensor(settings)(context)

    assert factory.made == 0


def test_missing_watermark_names_asset(settings, factory, instance):
    """A gold materialization without the watermark fails with its asset key and sends nothing."""
    context = _success_context(
        instance, [_synthetic_asset(["gold", "hr_a"], {"dagster/row_count": MetadataValue.int(ROW_COUNT)})]
    )

    with pytest.raises(ValueError, match="gold/hr_a"):
        make_gold_event_sensor(settings)(context)
    assert factory.producer.calls == []


def test_delivery_error_fails_the_tick(settings, factory, mixed_run):
    """A delivery error fails the tick with the run id and the Kafka error."""
    factory.producer.error = ck.KafkaError(ck.KafkaError._MSG_TIMED_OUT)

    with pytest.raises(GoldEventPublishError, match=mixed_run.dagster_run.run_id) as raised:
        make_gold_event_sensor(settings)(mixed_run)
    assert "_MSG_TIMED_OUT" in str(raised.value)


def test_unflushed_message_fails_the_tick(settings, factory, mixed_run):
    """A message left after flush fails the tick with the run id."""
    factory.producer.unflushed = 1

    with pytest.raises(GoldEventPublishError, match=mixed_run.dagster_run.run_id):
        make_gold_event_sensor(settings)(mixed_run)


def test_twice_gives_same_ce_id(settings, factory, mixed_run):
    """Publishing the same run twice gives two messages with the same ce_id."""
    sensor = make_gold_event_sensor(settings)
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
    assert config["client.id"] == "hhs-hr-gold-event-sensor"
    assert "logger" in kwargs


def test_gold_event_sensor_runs_by_default(minimal_env):
    """The daemon ticks the gold event sensor on SUCCESS without a UI step."""
    sensor = _load_defs().resolve_sensor_def(GOLD_EVENT_SENSOR_NAME)
    assert sensor.default_status == dg.DefaultSensorStatus.RUNNING
    # Dagster exposes no public run_status; only the daemon evaluation applies the filter.
    assert sensor._run_status == dg.DagsterRunStatus.SUCCESS


def test_definitions_need_gold_events(minimal_env, monkeypatch):
    """Without GOLD_EVENTS_PASSWORD the code location does not load and the error names it."""
    monkeypatch.delenv("GOLD_EVENTS_PASSWORD")
    with pytest.raises(ValidationError, match="password"):
        _load_defs()


def test_no_event_sensor_without_broker(minimal_env, monkeypatch):
    """Without GOLD_EVENTS_* variables, as in the chart, the definitions load without the gold event sensor."""
    for name in ("BOOTSTRAP_SERVERS", "USERNAME", "PASSWORD"):
        monkeypatch.delenv(f"GOLD_EVENTS_{name}")
    assert GOLD_EVENT_SENSOR_NAME not in {sensor.name for sensor in _load_defs().sensors}


def test_chain_event_matches_gold_watermark(settings, factory, instance, chain_defs, ducklake_settings):
    """A chain run gives three gold events; hr_employee carries the table's max modified_at."""
    context = _success_context(instance, list(chain_defs.assets), chain_defs.resources)

    make_gold_event_sensor(settings)(context)

    values = {call.key: json.loads(call.value) for call in factory.producer.calls}
    assert sorted(values) == [b"gold/hr_contract", b"gold/hr_employee", b"gold/hr_organisation"]
    with connect_lake(ducklake_settings) as conn:
        latest = conn.execute("SELECT max(modified_at) FROM ducklake.gold.hr_employee").fetchall()[0][0]
    published = values[b"gold/hr_employee"]["max_modified_at"]
    assert datetime.fromisoformat(published) == latest
