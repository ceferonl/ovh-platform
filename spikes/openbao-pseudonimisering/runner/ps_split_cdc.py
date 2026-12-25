# SPDX-License-Identifier: MPL-2.0
"""Make Debezium messages from the synthetic HR source, and build silver of the CDC route from them."""

import base64
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import NamedTuple

import polars as pl
from ps_chain import Tables, add_columns, clean_absences, clean_bsn
from ps_source import TABLES, SpikeSource, build_changes, build_source

from etl.cdc import CDC_KEYS
from etl.cdc_silver import (
    cdc_employments,
    cdc_organisations,
    cdc_persons,
    change_versions,
    current_deletions,
    link_employments,
    mark_deletions,
)
from etl.quarantine import rejected_table
from srdp.cdc import DATE_TYPE, DECIMAL_TYPE, DELETE_OP, EPOCH, ZONED_TIMESTAMP_TYPE, parse_change
from srdp.layers import DELETED_AT_COLUMN

ABSENCE_SHIFT = timedelta(weeks=5200)
SNAPSHOT_AT = datetime(2026, 12, 3, tzinfo=UTC)
CHANGED_AT = datetime(2026, 12, 4, tzinfo=UTC)
DELETED_AT = datetime(2026, 12, 5, tzinfo=UTC)
DELETED_EMPLOYEE_ID = "100004"

_EMPLOYEE_TABLE = "employee"
_ABSENCE_TABLE = "verzuim"
_KEYS = {**CDC_KEYS, _ABSENCE_TABLE: "verzuim_id"}
_DECIMAL_SCALES = {"fte": 4, "salaris": 2}
_SALARY_DTYPE = pl.Decimal(10, 2)
_LOAD_ID = "cdc"
_ROW_ID = "_dlt_id"
_PERSON_DELETED_AT = "_person_deleted_at"


class _Change(NamedTuple):
    op: str
    at: datetime
    row: dict[str, object]


def separate_dates(source: SpikeSource) -> SpikeSource:
    """Move the start and end date of each absence by ``ABSENCE_SHIFT``. The ``mutatiedatum`` stays."""
    return source._replace(absences=source.absences.with_columns(pl.col("startdatum", "einddatum") + ABSENCE_SHIFT))


def split_sources() -> tuple[SpikeSource, SpikeSource]:
    """Return the source and its changes, with absence dates that occur nowhere else."""
    return separate_dates(build_source()), separate_dates(build_changes())


def change_messages(source: SpikeSource, changes: SpikeSource) -> dict[str, list[bytes]]:
    """Make the Debezium messages of each source table.

    Args:
        source: The rows of the snapshot.
        changes: The changed employees and contracts, and the new absences.

    Returns:
        By table name, in order: the snapshot at ``SNAPSHOT_AT``, the changes at ``CHANGED_AT`` and,
        for ``employee``, the deletion of ``DELETED_EMPLOYEE_ID`` at ``DELETED_AT``.
    """
    messages = {}
    for table, rows, changed in zip(TABLES, source, changes, strict=True):
        op = "c" if table == _ABSENCE_TABLE else "u"
        events = [_Change("r", SNAPSHOT_AT, row) for row in rows.to_dicts()]
        events += [_Change(op, CHANGED_AT, row) for row in changed.to_dicts()]
        if table == _EMPLOYEE_TABLE:
            events.append(_Change(DELETE_OP, DELETED_AT, {_KEYS[table]: DELETED_EMPLOYEE_ID}))
        messages[table] = [_message(rows.schema, event, lsn) for lsn, event in enumerate(events, start=1)]
    return messages


def _message(schema: pl.Schema, change: _Change, lsn: int) -> bytes:
    """Return the envelope of one change. A delete has its row in ``before``, any other op in ``after``."""
    image = {column: _encode(column, change.row.get(column)) for column in schema}
    is_delete = change.op == DELETE_OP
    fields = [_field_schema(column, dtype) for column, dtype in schema.items()]
    envelope = {
        "schema": {"fields": [{"field": "after", "fields": fields}]},
        "payload": {
            "op": change.op,
            "before": image if is_delete else None,
            "after": None if is_delete else image,
            "source": {"lsn": lsn, "ts_ms": int(change.at.timestamp() * 1000)},
        },
    }
    return json.dumps(envelope).encode()


def _field_schema(column: str, dtype: pl.DataType) -> dict[str, object]:
    """Return the Connect field schema of one source column."""
    if column in _DECIMAL_SCALES:
        return {"field": column, "name": DECIMAL_TYPE, "parameters": {"scale": str(_DECIMAL_SCALES[column])}}
    if isinstance(dtype, pl.Date):
        return {"field": column, "name": DATE_TYPE}
    if isinstance(dtype, pl.Datetime):
        return {"field": column, "name": ZONED_TIMESTAMP_TYPE}
    return {"field": column}


def _encode(column: str, value: object) -> object:
    """Return the JSON value of one source value, as the Debezium JSON converter writes it."""
    if value is None:
        return None
    if column in _DECIMAL_SCALES:
        # Debezium writes a decimal as the base64 of its unscaled value, big-endian and signed.
        unscaled = int(Decimal(str(value)).scaleb(_DECIMAL_SCALES[column]).to_integral_value())
        return base64.b64encode(unscaled.to_bytes(unscaled.bit_length() // 8 + 1, "big", signed=True)).decode()
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return (value - EPOCH).days
    return value


def bronze_changes(messages: Mapping[str, Sequence[bytes]]) -> Tables:
    """Read the messages into bronze tables, with the load columns of dlt.

    Args:
        messages: The messages by source table, in the order of their offsets.

    Returns:
        ``hr_cdc_<table>`` with one row per message.

    Raises:
        ValueError: If a message cannot be read.
    """
    return {
        f"hr_cdc_{table}": pl.DataFrame(
            [
                {
                    **parse_change(value, _KEYS[table], 0, offset),
                    "_dlt_load_id": _LOAD_ID,
                    _ROW_ID: f"{table}-{offset}",
                }
                for offset, value in enumerate(values)
            ],
            infer_schema_length=None,
        )
        for table, values in messages.items()
    }


def build_cdc_silver(bronze: Tables) -> Tables:
    """Build the silver tables of the CDC route.

    Args:
        bronze: The tables of ``bronze_changes``.

    Returns:
        The table names of ``ps_chain.build_silver``. The valid rows also have ``deleted_at``.
    """
    employees, contracts = bronze["hr_cdc_employee"], bronze["hr_cdc_contract"]
    person_split = cdc_persons(employees)
    persons = add_columns(person_split.valid, employees.select(_ROW_ID, clean_bsn().alias("bsn")), [_ROW_ID])
    organisation_split = cdc_organisations(bronze["hr_cdc_organisation_unit"], persons)
    row_split = cdc_employments(contracts)
    link_split = link_employments(contracts, row_split.valid, persons, organisation_split.valid)
    pay = contracts.select(
        _ROW_ID, pl.col("schaal").alias("scale"), pl.col("salaris").cast(_SALARY_DTYPE).alias("salary")
    )
    absence_versions = change_versions(bronze["hr_cdc_verzuim"], _KEYS[_ABSENCE_TABLE])
    absence_split = mark_deletions(clean_absences(absence_versions, persons), absence_versions)
    return {
        "hr_person": persons,
        "hr_organisation": organisation_split.valid,
        "hr_employment": add_columns(link_split.valid, pay, [_ROW_ID]),
        "hr_absence": close_absences(absence_split.valid, persons),
        rejected_table("person"): person_split.rejected,
        rejected_table("organisation"): organisation_split.rejected,
        rejected_table("employment"): pl.concat([row_split.rejected, link_split.rejected]),
        rejected_table("absence"): absence_split.rejected,
    }


def close_absences(absences: pl.DataFrame, persons: pl.DataFrame) -> pl.DataFrame:
    """End the absences of each deleted person, as ``link_employments`` does for contracts.

    Args:
        absences: Valid absence rows with ``bsn``, ``modified_at`` and ``deleted_at``.
        persons: Valid person rows with ``bsn`` and ``deleted_at``.

    Returns:
        The rows with a ``modified_at`` before the deletion of their person. Their ``deleted_at`` is the
        earliest of their own deletion and that of the person.
    """
    codes = persons.select("bsn", pl.col("primaryCode").struct.field("code")).drop_nulls().unique()
    deletions = (
        current_deletions(persons)
        .join(codes, on="code", validate="1:m")
        .select("bsn", pl.col(DELETED_AT_COLUMN).alias(_PERSON_DELETED_AT))
    )
    deleted_at = pl.col(_PERSON_DELETED_AT)
    return (
        absences.join(deletions, on="bsn", how="left", validate="m:1", maintain_order="left")
        .filter(deleted_at.is_null() | (pl.col("modified_at") < deleted_at))
        .with_columns(pl.min_horizontal(DELETED_AT_COLUMN, _PERSON_DELETED_AT).alias(DELETED_AT_COLUMN))
        .select(absences.columns)
    )
