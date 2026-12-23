import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal

import confluent_kafka as ck
import polars as pl
import pytest
from confluent_kafka.admin import ClusterMetadata, PartitionMetadata, TopicMetadata

TIED_LOAD_ID = "9000.1"


@pytest.fixture
def minimal_env(monkeypatch):
    """Environment that makes the code location loadable without any database."""
    monkeypatch.setenv("HR_SOURCE_DSN", "postgresql://u:p@127.0.0.1:1/none")
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("ODS_PG_USER", "ods_writer")
    monkeypatch.setenv("ODS_PG_PASSWORD", "pw")


@pytest.fixture
def cdc_env(minimal_env, monkeypatch):
    """Environment of the pad D overlay, which adds the CDC assets; no broker is reached."""
    monkeypatch.setenv("HR_CDC_BOOTSTRAP_SERVERS", "127.0.0.1:1")
    monkeypatch.setenv("HR_CDC_USERNAME", "cdc-reader")
    monkeypatch.setenv("HR_CDC_PASSWORD", "synthetic")


def with_version(
    frame: pl.DataFrame, key_column: str, key: str, changes: Mapping[str, str | Decimal | None], mutated_at: datetime
) -> pl.DataFrame:
    """Append a new bronze version of the row with `key`, with `changes` applied."""
    copy = frame.filter(pl.col(key_column) == key).tail(1)
    copy = copy.with_columns(
        *(pl.lit(value).cast(frame.schema[column]).alias(column) for column, value in changes.items()),
        pl.lit(mutated_at).cast(frame.schema["mutatiedatum"]).alias("mutatiedatum"),
        pl.lit(f"version-{uuid.uuid4().hex}").alias("_dlt_id"),
    )
    return pl.concat([frame, copy])


def with_unit_value(units: pl.DataFrame, code: str, column: str, value: str | None) -> pl.DataFrame:
    """Return the units with `column` set to `value` for the unit with `org_unit_id == code`."""
    return units.with_columns(
        pl.when(pl.col("org_unit_id") == code)
        .then(pl.lit(value, dtype=units.schema[column]))
        .otherwise(pl.col(column))
        .alias(column)
    )


def tied_version(
    frame: pl.DataFrame, key_column: str, key: str, changes: Mapping[str, str | Decimal | None]
) -> pl.DataFrame:
    """Append a bronze version of the row with `key` from a later load, with the same mutatiedatum."""
    copy = frame.filter(pl.col(key_column) == key).tail(1)
    copy = copy.with_columns(
        *(pl.lit(value).cast(frame.schema[column]).alias(column) for column, value in changes.items()),
        pl.lit(TIED_LOAD_ID).alias("_dlt_load_id"),
        pl.lit(f"tied-{uuid.uuid4().hex}").alias("_dlt_id"),
    )
    return pl.concat([frame, copy])


class FakeConsumer:
    """A Kafka consumer over fixed messages per topic, each topic with one partition."""

    def __init__(self, topics: Mapping[str, Sequence[tuple[bytes | None, bytes]]], *, deliver: bool = True) -> None:
        """Store the messages per topic; with ``deliver`` false, poll never returns a message."""
        self.topics = topics
        self.deliver = deliver
        self.assigned: list[ck.TopicPartition] = []
        self.closed = False
        self._queue: list[ck.Message] = []

    def list_topics(self, topic: str, timeout: float, /) -> ClusterMetadata:
        """Return metadata with one partition for a known topic, and no topic otherwise."""
        del timeout
        metadata = ClusterMetadata()
        if topic in self.topics:
            found = TopicMetadata()
            found.partitions = {0: PartitionMetadata()}
            metadata.topics = {topic: found}
        return metadata

    def get_watermark_offsets(
        self, partition: ck.TopicPartition, timeout: float, /, *, cached: bool
    ) -> tuple[int, int]:
        """Return 0 and the number of messages of the topic."""
        del timeout, cached
        return 0, len(self.topics[partition.topic])

    def assign(self, partitions: list[ck.TopicPartition], /) -> None:
        """Queue the messages of the partitions from their offsets."""
        self.assigned = partitions
        self._queue = [
            ck.Message(topic=tp.topic, partition=0, offset=offset, key=key, value=value, error=None)
            for tp in partitions
            for offset, (key, value) in enumerate(self.topics[tp.topic])
            if offset >= tp.offset
        ]

    def poll(self, timeout: float, /) -> ck.Message | None:
        """Return the next queued message, or None."""
        del timeout
        if not self.deliver or not self._queue:
            return None
        return self._queue.pop(0)

    def close(self) -> None:
        """Remember that the consumer was closed."""
        self.closed = True


@pytest.fixture
def fake_consumer():
    """Factory of a fake Kafka consumer over fixed messages per topic."""
    return FakeConsumer


@pytest.fixture
def uc3_env(minimal_env, monkeypatch):
    """Environment of the pad D overlay, which adds the UC3 assets and sensors; no broker is reached."""
    monkeypatch.setenv("HHS_UC3_SFTP_LINEAGE_NAMESPACE", "sftp://uc3-sftp-receiver:2222")
    monkeypatch.setenv("HHS_UC3_OEAPI_LINEAGE_NAMESPACE", "https://api.srdp.localhost")
    monkeypatch.setenv("HHS_UC3_EVENTS_BOOTSTRAP_SERVERS", "127.0.0.1:1")
    monkeypatch.setenv("HHS_UC3_EVENTS_USERNAME", "lineage")
    monkeypatch.setenv("HHS_UC3_EVENTS_PASSWORD", "synthetic")
