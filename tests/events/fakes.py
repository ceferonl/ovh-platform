# SPDX-License-Identifier: MPL-2.0
"""Fake Kafka producer and sensor context, shared by the tests of the gold event sensor."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

import confluent_kafka as ck
import dagster as dg
from dagster import MetadataValue

from srdp.events.model import GoldEventSettings
from srdp.events.sensor import GOLD_EVENT_SENSOR_NAME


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


def synthetic_asset(path: Sequence[str], metadata: Mapping[str, MetadataValue]) -> dg.AssetsDefinition:
    """An asset with the key ``path`` that reports ``metadata``."""

    @dg.asset(key=list(path))
    def synthetic() -> dg.Output[int]:
        return dg.Output[int](1, metadata=metadata)

    return synthetic


def success_context(
    instance: dg.DagsterInstance, assets: Sequence[dg.AssetsDefinition], resources: Mapping[str, object] | None = None
) -> dg.RunStatusSensorContext:
    """Materialize the assets and build the sensor context of the successful run."""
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
