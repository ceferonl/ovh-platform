# SPDX-License-Identifier: MPL-2.0
"""The expected tables: the Polars rules of pad D on the same Kafka messages that Flink reads."""

from datetime import datetime
from typing import NamedTuple

import polars as pl
from confluent_kafka import Consumer, TopicPartition
from source import COST_CENTRE, MANAGER_ID, UNIT_ID

from etl.cdc import CDC_KEYS
from etl.cdc_silver import SOURCE_SCHEMAS, cdc_employments, cdc_organisations, cdc_persons, link_employments
from etl.silver import FTE_DTYPE, RULE_COLUMN, add_validity
from srdp.cdc import OFFSET_COLUMN, parse_change
from srdp.layers import DELETED_AT_COLUMN
from srdp.quarantine import SUPERSEDED_COLUMN

TIMEOUT_SECONDS = 10.0
LOAD_ID = "1"
VersionRow = tuple[str, str, object, object, datetime, datetime | None, datetime | None]


class Expected(NamedTuple):
    """Rows per Kafka offset: the valid versions and the rejected versions."""

    versions: dict[int, VersionRow]
    rejected: dict[int, tuple[str, bool]]


def read_topic(table: str) -> list[bytes]:
    """Return the value of every message of the one partition of a source topic."""
    consumer = Consumer({"bootstrap.servers": "kafka:9092", "group.id": "oracle", "enable.auto.commit": False})
    partition = TopicPartition(f"hr-cdc.public.{table}", 0, 0)
    try:
        _, end = consumer.get_watermark_offsets(partition, TIMEOUT_SECONDS)
        consumer.assign([partition])
        messages: list[bytes] = []
        while len(messages) < end:
            message = consumer.poll(TIMEOUT_SECONDS)
            if message is None or message.error() is not None:
                msg = f"read {len(messages)} of {end} messages of {table}: {message and message.error()}"
                raise TimeoutError(msg)
            messages.append(message.value())
        return messages
    finally:
        consumer.close()


def _bronze(table: str) -> pl.DataFrame:
    """Return the messages of a table as bronze rows, with a load id and a sortable row id."""
    rows = [
        {
            **parse_change(value, CDC_KEYS[table], 0, offset),
            "_dlt_load_id": LOAD_ID,
            "_dlt_id": f"{table}-{offset:09d}",
        }
        for offset, value in enumerate(read_topic(table))
    ]
    frame = pl.DataFrame(rows, infer_schema_length=None)
    # A column without any value has no type yet.
    return frame.with_columns(
        pl.col(name).cast(dtype) for name, dtype in SOURCE_SCHEMAS[table].items() if frame.schema[name] == pl.Null
    )


def _organisations(persons: pl.DataFrame, employees: pl.DataFrame) -> pl.DataFrame:
    """Return one valid department, so that no organisation rule can fail."""
    first = employees.row(0, named=True)
    unit = {
        "org_unit_id": UNIT_ID, "naam": "Unit", "afkorting": None, "parent_id": None, "type": "department",
        "kostenplaats": COST_CENTRE, "leidinggevende_id": MANAGER_ID, "mutatiedatum": first["mutatiedatum"],
        **{name: first[name] for name in employees.columns if name.startswith("_")},
    }  # fmt: skip
    schema = dict.fromkeys(("afkorting", "parent_id"), pl.String)
    return cdc_organisations(pl.DataFrame([unit], schema_overrides=schema), persons).valid


def _ms(value: datetime | None) -> datetime | None:
    """Cut a time to milliseconds, because pad D adds microseconds to equal source times."""
    return None if value is None else value.replace(microsecond=value.microsecond // 1000 * 1000)


def expected() -> Expected:
    """Compute the versions and the quarantine of the contracts with the functions of pad D."""
    employees, contracts = _bronze("employee"), _bronze("contract")
    # The spike sends numeric as text, the demo as a base64 decimal.
    contracts = contracts.with_columns(pl.col("fte").cast(FTE_DTYPE))
    persons = cdc_persons(employees).valid
    own = cdc_employments(contracts)
    linked = link_employments(contracts, own.valid, persons, _organisations(persons, employees))
    valid = add_validity(linked.valid, "employment_id")
    versions = {
        int(row["_dlt_id"].rsplit("-", 1)[1]): (
            row["employment_id"], row["employment_type"], row["fte"], row["start_date"],
            _ms(row["valid_from"]), _ms(row["valid_to"]), _ms(row[DELETED_AT_COLUMN]),
        )
        for row in valid.iter_rows(named=True)
    }  # fmt: skip
    rejected = {
        row[OFFSET_COLUMN]: (row[RULE_COLUMN], row[SUPERSEDED_COLUMN])
        for split in (own, linked)
        for row in split.rejected.iter_rows(named=True)
    }
    return Expected(versions, rejected)
