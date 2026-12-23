# SPDX-License-Identifier: MPL-2.0
"""Test helper that builds Debezium messages of the HR source and a fake Kafka consumer over them."""

import base64
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import confluent_kafka as ck
import polars as pl
from confluent_kafka.admin import ClusterMetadata, PartitionMetadata, TopicMetadata

from etl.cdc import CDC_KEYS, DATE_TYPE, DECIMAL_TYPE, EPOCH, ZONED_TIMESTAMP_TYPE, parse_change, topic_name
from seed.generate import CONTRACT_SCHEMA, EMPLOYEE_SCHEMA, ORG_UNIT_SCHEMA, SourceTables
from seed.source import TABLES

SNAPSHOT_TS_MS = 1_797_000_000_000
LOAD_ID = "1000.1"
FTE_SCALE = 4
SCHEMAS = {"organisation_unit": ORG_UNIT_SCHEMA, "employee": EMPLOYEE_SCHEMA, "contract": CONTRACT_SCHEMA}
UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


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


def at(ts_ms: int) -> datetime:
    """Return the moment of a source time in milliseconds, in UTC, as `deleted_at` shows it."""
    return UNIX_EPOCH + timedelta(milliseconds=ts_ms)


def _field_schema(column: str, dtype: pl.DataType) -> dict[str, object]:
    """Return the Connect field schema of one source column."""
    if column == "fte":
        return {"field": column, "name": DECIMAL_TYPE, "parameters": {"scale": str(FTE_SCALE)}}
    if isinstance(dtype, pl.Date):
        return {"field": column, "name": DATE_TYPE}
    if isinstance(dtype, pl.Datetime):
        return {"field": column, "name": ZONED_TIMESTAMP_TYPE}
    return {"field": column}


def _encode_decimal(value: float | Decimal) -> str:
    """Return the base64 of the unscaled value, big-endian and signed, as Debezium writes a decimal."""
    unscaled = int(Decimal(str(value)).scaleb(FTE_SCALE).to_integral_value())
    return base64.b64encode(unscaled.to_bytes(unscaled.bit_length() // 8 + 1, "big", signed=True)).decode()


def _encode(column: str, value: object) -> object:
    """Return the JSON value of one source value, as the Debezium JSON converter writes it."""
    if value is None:
        return None
    if column == "fte" and isinstance(value, float | Decimal):
        return _encode_decimal(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return (value - EPOCH).days
    return value


class EventLog:
    """Debezium messages of the three source tables, one topic per table with one partition."""

    def __init__(self) -> None:
        """Start with an empty topic per table and no written rows."""
        self.topics: dict[str, list[tuple[bytes, bytes]]] = {topic_name(table): [] for table in TABLES}
        self._rows: dict[str, dict[str, dict[str, object]]] = {table: {} for table in TABLES}
        self._lsn = 0

    def snapshot(self, tables: SourceTables, ts_ms: int) -> None:
        """Append one event with op ``r`` per row of every table."""
        for table, frame in zip(TABLES, tables, strict=True):
            for row in frame.iter_rows(named=True):
                self.write(table, row, op="r", ts_ms=ts_ms)

    def write(self, table: str, row: Mapping[str, object], *, op: str, ts_ms: int) -> None:
        """Append one event with op ``c``, ``u`` or ``r`` and the values of ``row``; its key comes from the row."""
        key = str(row[CDC_KEYS[table]])
        self._rows[table][key] = dict(row)
        after = {column: _encode(column, row.get(column)) for column in SCHEMAS[table]}
        self._append(table, key, op, after, ts_ms)

    def delete(self, table: str, key: str, ts_ms: int) -> None:
        """Append one event with op ``d``; ``before`` holds only the key, as with the default replica identity."""
        before = dict.fromkeys(SCHEMAS[table]) | {CDC_KEYS[table]: key}
        self._append(table, key, "d", None, ts_ms, before=before)

    def row(self, table: str, key: str) -> dict[str, object]:
        """Return the last written values of a key."""
        return dict(self._rows[table][key])

    def bronze(self, table: str) -> pl.DataFrame:
        """Return every message of a table as a bronze row, as dlt loads it."""
        rows = [
            {
                **parse_change(value, CDC_KEYS[table], 0, offset),
                "_dlt_load_id": LOAD_ID,
                "_dlt_id": f"{table}-{offset}",
            }
            for offset, (_, value) in enumerate(self.topics[topic_name(table)])
        ]
        return pl.DataFrame(rows, infer_schema_length=None)

    def consumer(self) -> FakeConsumer:
        """Return a new fake consumer over a copy of the topics."""
        return FakeConsumer({topic: list(messages) for topic, messages in self.topics.items()})

    def _append(
        self,
        table: str,
        key: str,
        op: str,
        after: dict[str, object] | None,
        ts_ms: int,
        *,
        before: dict[str, object] | None = None,
    ) -> None:
        """Append one message with the key and the envelope of one change."""
        self._lsn += 1
        fields = [_field_schema(column, dtype) for column, dtype in SCHEMAS[table].items()]
        envelope = {
            "schema": {"fields": [{"field": "after", "fields": fields}]},
            "payload": {"op": op, "before": before, "after": after, "source": {"lsn": self._lsn, "ts_ms": ts_ms}},
        }
        message_key = {"payload": {CDC_KEYS[table]: key}}
        self.topics[topic_name(table)].append((json.dumps(message_key).encode(), json.dumps(envelope).encode()))
