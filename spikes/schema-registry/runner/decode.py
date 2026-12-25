# SPDX-License-Identifier: MPL-2.0
"""Decode registry messages of spike #166 into the inline envelope that `srdp.cdc.parse_change` reads."""

import json
import struct
from collections.abc import Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from srdp.cdc import FieldSchema, StructSchema

MAGIC_BYTE = 0
PREFIX_LENGTH = 5
STRUCT_FIELDS = ("before", "after")
NULL_TYPE = "null"
OBJECT_TYPE = "object"


class JsonSchemaProperty(BaseModel):
    """A JSON Schema node with the Connect annotations that the Confluent converter writes."""

    model_config = ConfigDict(populate_by_name=True)

    type: str | None = None
    title: str | None = None
    properties: dict[str, "JsonSchemaProperty"] = {}
    one_of: list["JsonSchemaProperty"] = Field(default=[], alias="oneOf")
    connect_index: int = Field(default=0, alias="connect.index")
    connect_parameters: dict[str, str] = Field(default={}, alias="connect.parameters")


class TaskState(BaseModel):
    """The state of one task of a connector, with the first line of its failure trace."""

    connector: str
    state: str
    trace: str | None = None


class TaskStatus(BaseModel):
    """One task in the status answer of the Connect REST API."""

    state: str
    trace: str | None = None


class ConnectorInfo(BaseModel):
    """The connector block in the status answer."""

    state: str


class ConnectorStatus(BaseModel):
    """The answer of `GET /connectors/<name>/status`."""

    name: str
    connector: ConnectorInfo | None = None
    tasks: list[TaskStatus] = []


def split_value(value: bytes, partition: int, offset: int) -> tuple[int, bytes]:
    """Split a registry message into its schema ID and its JSON.

    Args:
        value: Message value with the 5-byte prefix of the Confluent converter.
        partition: Kafka partition of the message, for the error message.
        offset: Kafka offset of the message, for the error message.

    Returns:
        The schema ID from bytes 1 to 4 (big-endian) and the bytes after the prefix.

    Raises:
        ValueError: If the value is shorter than 5 bytes or byte 0 is not 0x00.
    """
    if len(value) < PREFIX_LENGTH or value[0] != MAGIC_BYTE:
        msg = f"no schema registry prefix at partition {partition} offset {offset}: {value[:PREFIX_LENGTH]!r}"
        raise ValueError(msg)
    (schema_id,) = struct.unpack(">I", value[1:PREFIX_LENGTH])
    return schema_id, value[PREFIX_LENGTH:]


def _object_variant(node: JsonSchemaProperty) -> JsonSchemaProperty | None:
    """Return the object variant of a node that is an object or a oneOf of null and object."""
    candidates = [node, *node.one_of]
    return next((c for c in candidates if c.type == OBJECT_TYPE or c.properties), None)


def _value_variant(node: JsonSchemaProperty) -> JsonSchemaProperty:
    """Return the variant of a field that is not null."""
    return next((c for c in node.one_of if c.type != NULL_TYPE), node)


def _field_schemas(struct: JsonSchemaProperty) -> list[FieldSchema]:
    """Turn the properties of an object into field schemas in column order."""
    ordered = sorted(struct.properties.items(), key=lambda item: item[1].connect_index)
    return [
        FieldSchema(field=name, name=variant.title, parameters=variant.connect_parameters)
        for name, node in ordered
        for variant in [_value_variant(node)]
    ]


def struct_schema(json_schema: Mapping[str, JsonValue]) -> StructSchema:
    """Map the JSON Schema of a Debezium envelope to the Connect schema that `srdp.cdc` reads.

    Args:
        json_schema: The parsed JSON Schema from the registry.

    Returns:
        A struct with one field per `before` and `after` that the schema has, holding the fields
        of the object variant with the Connect logical name in `name` and its parameters.
    """
    root = JsonSchemaProperty.model_validate(json_schema)
    fields: list[FieldSchema] = []
    for name in STRUCT_FIELDS:
        struct = _object_variant(root.properties[name]) if name in root.properties else None
        if struct is not None:
            fields.append(FieldSchema(field=name, fields=_field_schemas(struct)))
    return StructSchema(fields=fields)


def inline_envelope(payload: bytes, schema: StructSchema) -> bytes:
    """Build the JSON envelope that the inline converter writes.

    Args:
        payload: The JSON after the registry prefix.
        schema: The Connect schema of the event.

    Returns:
        JSON with the keys `schema` and `payload`.
    """
    envelope = {"schema": schema.model_dump(mode="json"), "payload": json.loads(payload)}
    return json.dumps(envelope).encode()


def average_size(values: Sequence[bytes]) -> float:
    """Return the average length in bytes of the values."""
    return sum(len(value) for value in values) / len(values)


def task_failure_summary(status: Mapping[str, JsonValue]) -> list[TaskState]:
    """Return the state of every task of a connector with the first line of its trace.

    Args:
        status: The answer of `GET /connectors/<name>/status`.

    Returns:
        One entry per task.
    """
    parsed = ConnectorStatus.model_validate(status)
    return [
        TaskState(connector=parsed.name, state=task.state, trace=task.trace.splitlines()[0] if task.trace else None)
        for task in parsed.tasks
    ]


def connector_state(status: Mapping[str, JsonValue]) -> str:
    """Return the connector-level state, or UNKNOWN when the status has no connector block.

    Args:
        status: The answer of `GET /connectors/<name>/status`.

    Returns:
        The state, such as RUNNING or FAILED.
    """
    info = ConnectorStatus.model_validate(status).connector
    return info.state if info else "UNKNOWN"
