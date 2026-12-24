# SPDX-License-Identifier: MPL-2.0
"""Spike #166: entry point of the runner. Usage: ``spike.py <rules|bronze|sizes|task-status>``.

Every command writes one line per outcome to stdout, as ``RESULT <key> <value>``.
"""

import json
import logging
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NamedTuple

import decode
import duckdb
import httpx
import polars as pl
from confluent_kafka import Consumer, KafkaException, TopicPartition
from pydantic import JsonValue
from pydantic_settings import BaseSettings, SettingsConfigDict

from etl.cdc import CDC_KEYS
from srdp.cdc import LSN_COLUMN, OFFSET_COLUMN, PARTITION_COLUMN, TS_COLUMN, parse_change

if TYPE_CHECKING:
    from srdp.cdc import StructSchema

logger = logging.getLogger("spike")

BRONZE_PATH = Path("/cache/bronze.duckdb")
# The file name makes `bronze` a catalog, so the schema `bronze` needs the full path.
BRONZE_SCHEMA = "bronze.bronze"
PREFIXES = ("inline", "registry")
TABLES = ("employee", "contract")
KAFKA_TIMEOUT_SECONDS = 10.0
HTTP_TIMEOUT_SECONDS = 30.0
ERROR_LENGTH = 200
USAGE_EXIT = 2
HTTP_CONFLICT = 409
HTTP_NOT_FOUND = 404
UNEQUAL_COLUMNS = (PARTITION_COLUMN, OFFSET_COLUMN, LSN_COLUMN, TS_COLUMN)
PROBE_GROUP = "spike"
PROBE_ARTIFACT = "compat-probe"
PROBE_ARTIFACT_BACKWARD = "compat-probe-backward"
PROBE_ARTIFACT_CLOSED = "compat-probe-closed"
SCHEMA_DRAFT = "http://json-schema.org/draft-07/schema#"
PROBE_V1: dict[str, JsonValue] = {
    "$schema": SCHEMA_DRAFT,
    "type": "object",
    "properties": {"employee_id": {"type": "string"}, "achternaam": {"type": "string"}},
    "required": ["employee_id", "achternaam"],
}
PROBE_V2_BREAKING: dict[str, JsonValue] = {
    "$schema": SCHEMA_DRAFT,
    "type": "object",
    "properties": {"employee_id": {"type": "string"}},
    "required": ["employee_id"],
}
PROBE_V3_COMPATIBLE: dict[str, JsonValue] = {
    "$schema": SCHEMA_DRAFT,
    "type": "object",
    "properties": {"employee_id": {"type": "string"}, "achternaam": {"type": "string"}, "roepnaam": {"type": "string"}},
    "required": ["employee_id", "achternaam"],
}


class RegistrySpikeSettings(BaseSettings):
    """Addresses of the spike stack, from `REGISTRY_SPIKE_*`."""

    model_config = SettingsConfigDict(env_prefix="REGISTRY_SPIKE_")

    bootstrap: str = "kafka:9092"
    registry_url: str = "http://registry:8080/apis/registry/v3"
    ccompat_url: str = "http://registry:8080/apis/ccompat/v7"
    compatibility: Literal["FULL", "BACKWARD"] = "FULL"


class Message(NamedTuple):
    """One Kafka message with its position."""

    partition: int
    offset: int
    value: bytes


def result(key: str, *values: object) -> None:
    """Write one RESULT line to stdout."""
    sys.stdout.write(" ".join(["RESULT", key, *(str(value) for value in values)]) + "\n")


def read_topic(bootstrap: str, topic: str) -> list[Message]:
    """Return every message of partition 0 of a topic, without tombstones."""
    consumer = Consumer({"bootstrap.servers": bootstrap, "group.id": "registry-spike", "enable.auto.commit": False})
    partition = TopicPartition(topic, 0, 0)
    try:
        _, end = consumer.get_watermark_offsets(partition, KAFKA_TIMEOUT_SECONDS)
        consumer.assign([partition])
        messages: list[Message] = []
        position = 0
        while position < end:
            message = consumer.poll(KAFKA_TIMEOUT_SECONDS)
            if message is None or message.error() is not None:
                msg = f"read {position} of {end} messages of {topic}: {message and message.error()}"
                raise TimeoutError(msg)
            # A polled message always has an offset and a partition.
            offset, partition_id, value = message.offset() or 0, message.partition() or 0, message.value()
            position = offset + 1
            if value is not None:
                messages.append(Message(partition_id, offset, value))
        return messages
    finally:
        consumer.close()


def _error_text(response: httpx.Response) -> str:
    """Return the first characters of the body of a response."""
    return response.text[:ERROR_LENGTH].replace("\n", " ")


def _put_rule(client: httpx.Client, rule: str, config: str) -> None:
    """Set a global rule, creating it or replacing its config."""
    body = {"ruleType": rule, "config": config}
    response = client.post("/admin/rules", json=body)
    if response.status_code == HTTP_CONFLICT:
        response = client.put(f"/admin/rules/{rule}", json=body)
    response.raise_for_status()


def _content(schema: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Wrap a JSON Schema as the content of an artifact version."""
    return {"content": json.dumps(schema), "contentType": "application/json"}


def close_schema(schema: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Return a copy of a JSON Schema that forbids undeclared properties."""
    return {**schema, "additionalProperties": False}


def _probe_artifact(client: httpx.Client, artifacts: str, artifact_id: str, label: str, *, closed: bool) -> int:
    """Probe a compatible, then a breaking change on an artifact with its own BACKWARD rule.

    The compatible version goes first, so the breaking one is compared with a version that keeps `achternaam`.
    """
    shape = close_schema if closed else dict
    artifact = f"{artifacts}/{artifact_id}"
    client.delete(artifact)
    created = client.post(
        artifacts,
        json={
            "artifactId": artifact_id,
            "artifactType": "JSON",
            "firstVersion": {"content": _content(shape(PROBE_V1))},
        },
    )
    if not created.is_success:
        result("rules-error", created.status_code, _error_text(created))
        return 1
    rule = client.post(f"{artifact}/rules", json={"ruleType": "COMPATIBILITY", "config": "BACKWARD"})
    if not rule.is_success:
        result("rules-error", rule.status_code, _error_text(rule))
        return 1
    versions = f"{artifact}/versions"
    compatible = client.post(versions, json={"content": _content(shape(PROBE_V3_COMPATIBLE))})
    result(f"rule-{label}-compatible", compatible.status_code, "" if compatible.is_success else _error_text(compatible))
    breaking = client.post(versions, json={"content": _content(shape(PROBE_V2_BREAKING))})
    result(f"rule-{label}-breaking", breaking.status_code, "" if breaking.is_success else _error_text(breaking))
    return 0


def run_rules(settings: RegistrySpikeSettings) -> int:
    """Set the global rules, probe the global rule and probe two artifacts with a BACKWARD rule.

    Sets the global rules VALIDITY=FULL and COMPATIBILITY from the settings, then posts a breaking and a
    compatible version to an artifact that has only the global rules. The backward probe uses an open
    schema and the closed probe a schema closed with `close_schema`. Each probe artifact has its own
    BACKWARD rule and gets the compatible version before the breaking one.

    Args:
        settings: Registry settings with the URL and the global compatibility rule.

    Returns:
        0 when every artifact was created, 1 when the registry refuses one.
    """
    artifacts = f"/groups/{PROBE_GROUP}/artifacts"
    with httpx.Client(base_url=settings.registry_url, timeout=HTTP_TIMEOUT_SECONDS) as client:
        _put_rule(client, "VALIDITY", "FULL")
        _put_rule(client, "COMPATIBILITY", settings.compatibility)
        result("rules", "VALIDITY=FULL", f"COMPATIBILITY={settings.compatibility}")
        client.delete(f"{artifacts}/{PROBE_ARTIFACT}")
        created = client.post(
            artifacts,
            json={
                "artifactId": PROBE_ARTIFACT,
                "artifactType": "JSON",
                "firstVersion": {"content": _content(PROBE_V1)},
            },
        )
        if not created.is_success:
            result("rules-error", created.status_code, _error_text(created))
            return 1
        versions = f"{artifacts}/{PROBE_ARTIFACT}/versions"
        breaking = client.post(versions, json={"content": _content(PROBE_V2_BREAKING)})
        result("rule-breaking", breaking.status_code, _error_text(breaking))
        compatible = client.post(versions, json={"content": _content(PROBE_V3_COMPATIBLE)})
        result("rule-compatible", compatible.status_code)
        probes = (
            (PROBE_ARTIFACT_BACKWARD, "backward", False),
            (PROBE_ARTIFACT_CLOSED, "closed", True),
        )
        return max(
            _probe_artifact(client, artifacts, artifact_id, label, closed=closed)
            for artifact_id, label, closed in probes
        )


def _frame(rows: list[dict[str, object]]) -> pl.DataFrame:
    """Return rows as a frame in which every value of a column has a type."""
    return pl.DataFrame(rows, infer_schema_length=None)


def _decode_registry_rows(
    settings: RegistrySpikeSettings, client: httpx.Client, table: str, messages: list[Message]
) -> list[dict[str, object]]:
    """Decode the registry messages of a table into bronze rows, fetching each schema once."""
    schemas: dict[int, StructSchema] = {}
    rows: list[dict[str, object]] = []
    for message in messages:
        schema_id, payload = decode.split_value(message.value, message.partition, message.offset)
        if schema_id not in schemas:
            response = client.get(f"{settings.ccompat_url}/schemas/ids/{schema_id}")
            response.raise_for_status()
            schemas[schema_id] = decode.struct_schema(json.loads(response.json()["schema"]))
        envelope = decode.inline_envelope(payload, schemas[schema_id])
        rows.append(parse_change(envelope, CDC_KEYS[table], message.partition, message.offset))
    return rows


def _quoted(columns: Sequence[str]) -> str:
    """Return column names as a quoted SQL list."""
    return ", ".join('"' + column.replace('"', '""') + '"' for column in columns)


def _diff_rows(con: duckdb.DuckDBPyConnection, table: str, columns: Sequence[str]) -> int:
    """Count the rows that only one of the two bronze tables has."""
    selected = _quoted(columns)
    inline, registry = f"{BRONZE_SCHEMA}.{table}_inline", f"{BRONZE_SCHEMA}.{table}_registry"
    count = 0
    for left, right in ((inline, registry), (registry, inline)):
        query = f"SELECT count(*) FROM (SELECT {selected} FROM {left} EXCEPT SELECT {selected} FROM {right})"  # noqa: S608
        row = con.execute(query).fetchone()
        count += row[0] if row else 0
    return count


def _compare_table(
    settings: RegistrySpikeSettings, client: httpx.Client, con: duckdb.DuckDBPyConnection, table: str
) -> None:
    """Build both bronze tables of one source table and log how they differ."""
    inline = [
        parse_change(m.value, CDC_KEYS[table], m.partition, m.offset)
        for m in read_topic(settings.bootstrap, f"inline.public.{table}")
    ]
    registry_messages = read_topic(settings.bootstrap, f"registry.public.{table}")
    registry = _decode_registry_rows(settings, client, table, registry_messages)
    for suffix, rows in (("inline", inline), ("registry", registry)):
        frame = _frame(rows)  # noqa: F841 - read by DuckDB through its replacement scan
        con.execute(f"CREATE OR REPLACE TABLE {BRONZE_SCHEMA}.{table}_{suffix} AS SELECT * FROM frame")  # noqa: S608
    columns = [name for name in _frame(inline).columns if name not in UNEQUAL_COLUMNS]
    result(f"bronze-{table}-rows", len(inline), len(registry))
    result(f"bronze-{table}-diff", _diff_rows(con, table, columns))
    sample = {key: str(value) for key, value in registry[0].items()} if registry else {}
    result(f"bronze-{table}-sample", json.dumps(sample, sort_keys=True))


def run_bronze(settings: RegistrySpikeSettings) -> int:
    """Rebuild the bronze rows of both topics per table and compare them."""
    BRONZE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS) as client, duckdb.connect(str(BRONZE_PATH)) as con:
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {BRONZE_SCHEMA}")
        for table in TABLES:
            try:
                _compare_table(settings, client, con, table)
            except (ValueError, KeyError, TimeoutError, httpx.HTTPError, KafkaException, duckdb.Error) as err:
                result(f"bronze-{table}-error", str(err).replace("\n", " "))
    return 0


def run_sizes(settings: RegistrySpikeSettings) -> int:
    """Log the average value size in bytes per prefix and table."""
    for table in TABLES:
        for prefix in PREFIXES:
            values = [m.value for m in read_topic(settings.bootstrap, f"{prefix}.public.{table}")]
            result(f"size-{prefix}-{table}", round(decode.average_size(values), 1))
    return 0


def run_task_status(_settings: RegistrySpikeSettings) -> int:
    """Log the state of each task from a connector status on stdin."""
    status = json.load(sys.stdin)
    result("connector", status.get("name", "-"), decode.connector_state(status))
    for task in decode.task_failure_summary(status):
        result("task", task.connector, task.state, task.trace or "-")
    return 0


COMMANDS: dict[str, Callable[[RegistrySpikeSettings], int]] = {
    "rules": run_rules,
    "bronze": run_bronze,
    "sizes": run_sizes,
    "task-status": run_task_status,
}


def main(argv: Sequence[str]) -> int:
    """Run one command of the spike and return its exit code."""
    if len(argv) != 1 or argv[0] not in COMMANDS:
        logger.error("usage: spike.py {%s}", "|".join(COMMANDS))
        return USAGE_EXIT
    return COMMANDS[argv[0]](RegistrySpikeSettings())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(main(sys.argv[1:]))
