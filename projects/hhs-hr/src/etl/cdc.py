# SPDX-License-Identifier: MPL-2.0
"""Debezium change events of the HR source: parsing, reading from Kafka, bronze and silver assets."""

import base64
from datetime import date, datetime, timedelta
from decimal import Decimal

import polars as pl
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from etl.silver import latest_versions

CDC_KEYS = {"organisation_unit": "org_unit_id", "employee": "employee_id", "contract": "contract_id"}
OP_COLUMN = "_cdc_op"
LSN_COLUMN = "_cdc_lsn"
TS_COLUMN = "_cdc_ts_ms"
PARTITION_COLUMN = "_kafka_partition"
OFFSET_COLUMN = "_kafka_offset"
CHANGE_ORDER = [PARTITION_COLUMN, OFFSET_COLUMN]
DELETE_OP = "d"
ROW_OPS = frozenset({"r", "c", "u"})
DELETED_COLUMN = "is_deleted"
DELETED_AT_COLUMN = "deleted_at"
METADATA_PREFIXES = ("_cdc_", "_kafka_", "_dlt_")
EPOCH = date(1970, 1, 1)
DATE_TYPE = "io.debezium.time.Date"
ZONED_TIMESTAMP_TYPE = "io.debezium.time.ZonedTimestamp"
DECIMAL_TYPE = "org.apache.kafka.connect.data.Decimal"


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


class KeyEnvelope(BaseModel):
    """The message key: the primary key columns of the row."""

    payload: dict[str, JsonValue]


def _convert(value: JsonValue, field: FieldSchema) -> object:
    """Turn a JSON value of a Debezium semantic type into its Python type."""
    if value is None:
        return None
    if field.name == DATE_TYPE:
        return EPOCH + timedelta(days=int(str(value)))
    if field.name == ZONED_TIMESTAMP_TYPE:
        return datetime.fromisoformat(str(value))
    if field.name == DECIMAL_TYPE:
        unscaled = int.from_bytes(base64.b64decode(str(value)), "big", signed=True)
        return Decimal(unscaled).scaleb(-int(field.parameters["scale"]))
    return value


def _row_fields(envelope: Envelope) -> list[FieldSchema]:
    """Return the field schemas of the `after` struct."""
    return next(field.fields for field in envelope.value_schema.fields if field.field == "after")


def parse_change(key: bytes, value: bytes, partition: int, offset: int) -> dict[str, object]:
    """Turn one Debezium message into a bronze row.

    Args:
        key: Message key, the JSON of the primary key.
        value: Message value, the JSON envelope with schema and payload.
        partition: Kafka partition of the message.
        offset: Kafka offset of the message.

    Returns:
        The source columns plus the op, LSN and source time of the change and the message position.
        A delete has the key columns from ``key`` and null for every other column.

    Raises:
        ValueError: If the op is unknown or the event has no row.
    """
    envelope = Envelope.model_validate_json(value)
    payload = envelope.payload
    fields = _row_fields(envelope)
    if payload.op == DELETE_OP:
        keys = KeyEnvelope.model_validate_json(key).payload
        row = {field.field: _convert(keys.get(field.field), field) for field in fields}
    elif payload.op in ROW_OPS and payload.after is not None:
        row = {field.field: _convert(payload.after.get(field.field), field) for field in fields}
    else:
        msg = f"cannot read op {payload.op!r} at partition {partition} offset {offset}"
        raise ValueError(msg)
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
