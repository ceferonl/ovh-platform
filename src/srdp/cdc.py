# SPDX-License-Identifier: MPL-2.0
"""Debezium change events of a source database: parsing, reading from Kafka, bronze and silver assets."""

import base64
import time
from collections.abc import Callable, Iterator, Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import NamedTuple, Protocol

import dagster as dg
import dlt
import polars as pl
from confluent_kafka import Consumer, KafkaException, Message, TopicPartition
from confluent_kafka.admin import ClusterMetadata
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from srdp.io.dlt_ducklake import BRONZE_IO_MANAGER_KEY
from srdp.io.lake import LakeCatalog
from srdp.io.lake_dlt import dlt_destination
from srdp.kafka_auth import KafkaClientSettings, kafka_auth_config
from srdp.layers import BRONZE_SCHEMA, DELETED_AT_COLUMN, DUCKLAKE_IO_MANAGER_KEY, SILVER_SCHEMA, latest_versions

BROKER_TIMEOUT_SECONDS = 10.0
IDLE_TIMEOUT_SECONDS = 30.0
POLL_SECONDS = 1.0
OP_COLUMN = "_cdc_op"
LSN_COLUMN = "_cdc_lsn"
TS_COLUMN = "_cdc_ts_ms"
PARTITION_COLUMN = "_kafka_partition"
OFFSET_COLUMN = "_kafka_offset"
CHANGE_ORDER = [PARTITION_COLUMN, OFFSET_COLUMN]
DELETE_OP = "d"
ROW_OPS = frozenset({"r", "c", "u"})
DELETED_COLUMN = "is_deleted"
METADATA_PREFIXES = ("_cdc_", "_kafka_", "_dlt_")
EPOCH = date(1970, 1, 1)
DATE_TYPE = "io.debezium.time.Date"
ZONED_TIMESTAMP_TYPE = "io.debezium.time.ZonedTimestamp"
DECIMAL_TYPE = "org.apache.kafka.connect.data.Decimal"


class ChangeError(ValueError):
    """A CDC message that cannot be read. Its text holds no value from the message."""


class FieldSchema(BaseModel):
    """Connect schema of one field: its name, semantic type and parameters."""

    field: str
    name: str | None = None
    parameters: dict[str, str] = {}
    fields: list["FieldSchema"] = []


class StructSchema(BaseModel):
    """Connect schema of the event value: a struct of fields."""

    fields: list[FieldSchema]


class Source(BaseModel):
    """The source block of a Debezium event."""

    lsn: int
    ts_ms: int


class Payload(BaseModel):
    """The payload of a Debezium event."""

    op: str
    before: dict[str, JsonValue] | None = None
    after: dict[str, JsonValue] | None = None
    source: Source


class Envelope(BaseModel):
    """A Debezium event with its Connect schema, as the JSON converter writes it."""

    model_config = ConfigDict(populate_by_name=True)

    value_schema: StructSchema = Field(alias="schema")
    payload: Payload


def _convert(value: JsonValue, field: FieldSchema) -> object:
    """Turn a JSON value of a Debezium semantic type into its Python type."""
    if value is None:
        return None
    if field.name == DATE_TYPE:
        return EPOCH + timedelta(days=int(str(value)))
    if field.name == ZONED_TIMESTAMP_TYPE:
        return datetime.fromisoformat(str(value))
    if field.name == DECIMAL_TYPE:
        unscaled = int.from_bytes(base64.b64decode(str(value), validate=True), "big", signed=True)
        return Decimal(unscaled).scaleb(-int(field.parameters["scale"]))
    return value


def _convert_column(value: JsonValue, field: FieldSchema) -> object:
    """Convert the value of one column, or raise a `ChangeError` that names the column."""
    try:
        return _convert(value, field)
    except (ValueError, ArithmeticError, LookupError) as err:
        problem = type(err).__name__
    # Raised outside the except block: inside it, `__context__` keeps the error with the value.
    msg = f"column {field.field} does not convert from {field.name}: {problem}"
    raise ChangeError(msg)


def _read_envelope(value: bytes) -> Envelope:
    """Parse the envelope, or raise a `ChangeError` with the path and error type of each wrong field."""
    try:
        return Envelope.model_validate_json(value)
    except ValidationError as err:
        problems = [
            f"{'.'.join(str(part) for part in error['loc']) or 'message'}: {error['type']}"
            for error in err.errors(include_url=False, include_context=False, include_input=False)
        ]
    # Raised outside the except block: inside it, `__context__` keeps the error with the value.
    msg = f"invalid envelope, {', '.join(problems)}"
    raise ChangeError(msg)


def _row_fields(envelope: Envelope) -> list[FieldSchema]:
    """Return the field schemas of the `after` struct."""
    for field in envelope.value_schema.fields:
        if field.field == "after":
            return field.fields
    msg = "the schema has no after struct"
    raise ChangeError(msg)


def _source_row(envelope: Envelope, key_column: str) -> dict[str, object]:
    """Return the converted source columns; a delete has only the key."""
    payload = envelope.payload
    fields = _row_fields(envelope)
    if payload.op == DELETE_OP and payload.before is not None and payload.before.get(key_column) is not None:
        # The message key is empty when the table was dropped in the transaction of the delete.
        key = payload.before[key_column]
        return {field.field: _convert_column(key, field) if field.field == key_column else None for field in fields}
    if payload.op in ROW_OPS and payload.after is not None:
        return {field.field: _convert_column(payload.after.get(field.field), field) for field in fields}
    msg = "unknown op, or no row or key for the op"
    raise ChangeError(msg)


def parse_change(value: bytes, key_column: str, partition: int, offset: int) -> dict[str, object]:
    """Turn one Debezium message into a bronze row.

    Args:
        value: Message value, the JSON envelope with schema and payload.
        key_column: Primary key column of the source table.
        partition: Kafka partition of the message.
        offset: Kafka offset of the message.

    Returns:
        The source columns plus the op, LSN and source time of the change and the message position.
        A delete has ``key_column`` from ``before`` and null for every other column.

    Raises:
        ChangeError: If the envelope is invalid, a value does not convert, the op is unknown, or the event
            has no row or, for a delete, no key. The text has the position and no value from the message.
    """
    try:
        envelope = _read_envelope(value)
        row = _source_row(envelope, key_column)
    except ChangeError as err:
        msg = f"cannot read the message at partition {partition} offset {offset}: {err}"
        raise ChangeError(msg) from err
    payload = envelope.payload
    return {
        **row,
        OP_COLUMN: payload.op,
        LSN_COLUMN: payload.source.lsn,
        TS_COLUMN: payload.source.ts_ms,
        PARTITION_COLUMN: partition,
        OFFSET_COLUMN: offset,
    }


def current_state(changes: pl.DataFrame, key: str) -> pl.DataFrame:
    """Derive the current state per key from a stream of changes.

    Args:
        changes: Bronze rows with the columns of `CHANGE_ORDER`, `OP_COLUMN` and `TS_COLUMN`.
        key: Primary key column.

    Returns:
        One row per key with the values of its last version that is not a delete, `is_deleted`
        true when its last version is a delete, and `deleted_at` as the source time of that delete.
        Sorted on `key`, without the metadata columns.
    """
    source_columns = [column for column in changes.columns if not column.startswith(METADATA_PREFIXES)]
    is_deleted = pl.col(OP_COLUMN) == DELETE_OP
    last = latest_versions(changes, key, CHANGE_ORDER).select(
        key,
        is_deleted.alias(DELETED_COLUMN),
        pl.when(is_deleted)
        .then(pl.from_epoch(TS_COLUMN, time_unit="ms").dt.replace_time_zone("UTC"))
        .alias(DELETED_AT_COLUMN),
    )
    values = latest_versions(changes.filter(~is_deleted), key, CHANGE_ORDER).select(source_columns)
    return last.join(values, on=key, how="left").select(*source_columns, DELETED_COLUMN, DELETED_AT_COLUMN).sort(key)


class CdcSource(BaseModel):
    """Names of the CDC topics, tables and dlt pipeline of one source database."""

    model_config = ConfigDict(frozen=True)

    topic_prefix: str
    consumer_group: str
    pipeline_name: str
    table_prefix: str
    """Prefix of the bronze and silver tables, also the asset group and the start of the bronze op name."""
    keys: dict[str, str]
    """Key column per source table, in load order."""

    def topic_name(self, table: str) -> str:
        """Return the Debezium topic of a source table."""
        return f"{self.topic_prefix}.{table}"

    def bronze_key(self, table: str) -> dg.AssetKey:
        """Return the key of the bronze table with the changes of one source table."""
        return dg.AssetKey([BRONZE_SCHEMA, f"{self.table_prefix}_{table}"])


class CdcSettings(KafkaClientSettings):
    """Where the Kafka broker is and how the CDC reader signs in.

    The class has no variable prefix of its own. The caller gives it as ``_env_prefix``,
    because without a prefix the settings read bare variables such as ``USERNAME``.
    """


class RawChange(NamedTuple):
    """One Kafka message of a CDC topic."""

    partition: int
    offset: int
    key: bytes
    value: bytes


class ChangeConsumer(Protocol):
    """The part of a confluent-kafka ``Consumer`` that the reader uses."""

    def list_topics(self, topic: str, timeout: float, /) -> ClusterMetadata:
        """Return the metadata of one topic."""
        ...

    def get_watermark_offsets(self, partition: TopicPartition, timeout: float, /, *, cached: bool) -> tuple[int, int]:
        """Return the low and high watermark of one partition."""
        ...

    def assign(self, partitions: list[TopicPartition], /) -> None:
        """Read the given partitions from the given offsets."""
        ...

    def poll(self, timeout: float, /) -> Message | None:
        """Return the next message, or None after ``timeout`` seconds."""
        ...

    def close(self) -> None:
        """Leave the broker."""
        ...


def kafka_consumer(settings: CdcSettings, group_id: str) -> Consumer:
    """Build a consumer that signs in as the settings say and never commits offsets.

    Args:
        settings: Broker address and sign-in of the CDC reader.
        group_id: Consumer group that the consumer joins.

    Returns:
        A confluent-kafka consumer in group ``group_id``.
    """
    return Consumer(
        {
            **kafka_auth_config(settings),
            "group.id": group_id,
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
        }
    )


class KafkaChangeReader:
    """Reads CDC topics from given offsets up to their high watermark at the start of the read."""

    def __init__(self, consumer: ChangeConsumer, idle_timeout: float = IDLE_TIMEOUT_SECONDS) -> None:
        """Store the consumer and the longest wait for a next message.

        Args:
            consumer: Kafka consumer, built and closed by the caller.
            idle_timeout: Seconds without a message before the read fails.
        """
        self._consumer = consumer
        self._idle_timeout = idle_timeout

    def read(self, topic: str, start: Mapping[int, int]) -> Iterator[RawChange]:
        """Yield the messages of a topic from ``start`` up to the high watermark.

        Args:
            topic: Topic name.
            start: Next offset per partition; a partition without one starts at its low watermark.

        Yields:
            Every message after the start offset and before the high watermark, per partition in order.

        Raises:
            LookupError: If the broker does not know the topic.
            TimeoutError: If no message comes for ``idle_timeout`` seconds before the high watermark.
            KafkaException: If the broker reports an error.
        """
        metadata = self._consumer.list_topics(topic, BROKER_TIMEOUT_SECONDS)
        if topic not in metadata.topics or metadata.topics[topic].error is not None:
            msg = f"the broker has no topic {topic}"
            raise LookupError(msg)
        pending: dict[int, int] = {}
        assignment: list[TopicPartition] = []
        for partition in sorted(metadata.topics[topic].partitions):
            low, high = self._consumer.get_watermark_offsets(
                TopicPartition(topic, partition), BROKER_TIMEOUT_SECONDS, cached=False
            )
            begin = max(start.get(partition, low), low)
            if begin < high:
                pending[partition] = high
                assignment.append(TopicPartition(topic, partition, begin))
        if not assignment:
            return
        self._consumer.assign(assignment)
        yield from self._poll_until(topic, pending)

    def _poll_until(self, topic: str, pending: dict[int, int]) -> Iterator[RawChange]:
        """Poll until every partition in ``pending`` reached its high watermark."""
        last_message = time.monotonic()
        while pending:
            message = self._consumer.poll(POLL_SECONDS)
            if message is None:
                if time.monotonic() - last_message > self._idle_timeout:
                    waiting = ", ".join(f"partition {p} up to offset {o}" for p, o in sorted(pending.items()))
                    msg = f"no message on {topic} for {self._idle_timeout} s, still waiting for {waiting}"
                    raise TimeoutError(msg)
                continue
            if (error := message.error()) is not None:
                raise KafkaException(error)
            last_message = time.monotonic()
            partition, offset = message.partition(), message.offset()
            if partition is None or offset is None:
                continue
            yield RawChange(partition, offset, message.key() or b"", message.value() or b"")
            if offset + 1 >= pending.get(partition, 0):
                pending.pop(partition, None)


def _change_resource(source: CdcSource, reader: KafkaChangeReader, table: str):  # noqa: ANN202 - dlt resources have no public type
    """Build an append resource with the changes of one table after the offsets in its resource state."""
    name = f"{source.table_prefix}_{table}"

    @dlt.resource(name=name, table_name=name, write_disposition="append")
    def changes() -> Iterator[dict[str, object]]:
        """Yield the parsed changes and keep the next offset per partition in the resource state."""
        offsets: dict[str, int] = dlt.current.resource_state().setdefault("offsets", {})
        start = {int(partition): offset for partition, offset in offsets.items()}
        # dlt runs the resources round-robin and they share one consumer, so each topic
        # is read to its end before the first yield, and no assign interrupts another.
        topic = source.topic_name(table)
        raws = list(reader.read(topic, start))
        for raw in raws:
            offsets[str(raw.partition)] = raw.offset + 1
        try:
            yield from (parse_change(raw.value, source.keys[table], raw.partition, raw.offset) for raw in raws)
        except ChangeError as err:
            msg = f"{topic}: {err}"
            raise ChangeError(msg) from err

    return changes


def _make_bronze(source: CdcSource, connect: Callable[[], ChangeConsumer], catalog: LakeCatalog) -> dg.AssetsDefinition:
    """Build the multi-asset that loads the changes of all CDC topics into bronze in one dlt run."""
    specs = [
        dg.AssetSpec(key=source.bronze_key(table), group_name=source.table_prefix, skippable=True).with_io_manager_key(
            BRONZE_IO_MANAGER_KEY
        )
        for table in source.keys
    ]

    @dg.multi_asset(name=f"{source.table_prefix}_bronze", specs=specs)
    def bronze() -> Iterator[dg.MaterializeResult]:
        """Append the new changes and report each bronze table that exists as materialized."""
        target = dlt_destination(catalog)
        pipeline = dlt.pipeline(
            pipeline_name=source.pipeline_name,
            destination=target.destination,
            dataset_name=BRONZE_SCHEMA,
        )
        consumer = connect()
        try:
            reader = KafkaChangeReader(consumer)
            resources = [_change_resource(source, reader, table) for table in source.keys]
            # dlt annotates table_format without None, although None is its default.
            load_info = pipeline.run(resources, table_format=target.table_format)  # ty: ignore[invalid-argument-type]
        finally:
            consumer.close()
        load_info.raise_on_failed_jobs()
        loaded = {table["name"] for table in pipeline.default_schema.data_tables()}
        for table in source.keys:
            if f"{source.table_prefix}_{table}" in loaded:
                yield dg.MaterializeResult(
                    asset_key=source.bronze_key(table), metadata={"dlt_load_ids": ", ".join(load_info.loads_ids)}
                )

    return bronze


def _make_silver(source: CdcSource, table: str) -> dg.AssetsDefinition:
    """Build the asset with the current state of one source table."""

    @dg.asset(
        key=[SILVER_SCHEMA, f"{source.table_prefix}_{table}"],
        group_name=source.table_prefix,
        ins={"changes": dg.AssetIn(key=source.bronze_key(table), input_manager_key=DUCKLAKE_IO_MANAGER_KEY)},
    )
    def silver(changes: pl.LazyFrame) -> pl.DataFrame:
        """Derive the current state, with deleted rows flagged, from all bronze changes."""
        return current_state(changes.collect(), source.keys[table])

    return silver


def make_cdc_assets(
    source: CdcSource, connect: Callable[[], ChangeConsumer], catalog: LakeCatalog
) -> list[dg.AssetsDefinition]:
    """Build the CDC assets: one bronze multi-asset and one silver asset per source table.

    Args:
        source: Names of the topics, tables and pipeline of the source database.
        connect: Builds a Kafka consumer; the bronze asset closes it after the run.
        catalog: Lake catalog that dlt writes into.

    Returns:
        The bronze multi-asset and the assets ``silver.<table_prefix>_<table>``, all in group ``table_prefix``.
    """
    return [_make_bronze(source, connect, catalog), *(_make_silver(source, table) for table in source.keys)]
