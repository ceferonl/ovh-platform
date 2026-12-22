# SPDX-License-Identifier: MPL-2.0
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest

from etl.cdc import current_state, parse_change

FIXTURES = Path(__file__).parent / "fixtures" / "debezium"


def _messages(table: str) -> list[tuple[bytes, bytes]]:
    """Return the key and value bytes of the recorded Debezium messages of one table."""
    rows = json.loads((FIXTURES / f"{table}.json").read_text())
    return [(json.dumps(row["key"]).encode(), json.dumps(row["value"]).encode()) for row in rows]


def test_snapshot_row_keeps_after_values():
    """A snapshot event gives the row of `after` with op r, LSN and position."""
    key, value = _messages("employee")[0]

    row = parse_change(key, value, partition=0, offset=7)

    assert row["employee_id"] == "100001"
    assert row["achternaam"] == "Jansen"
    assert row["mutatiedatum"] == datetime(2026, 12, 22, 18, 25, 44, 906688, tzinfo=UTC)
    assert row["_cdc_op"] == "r"
    assert row["_cdc_lsn"] == 29699824
    assert row["_cdc_ts_ms"] == 1797963982900
    assert (row["_kafka_partition"], row["_kafka_offset"]) == (0, 7)


def test_logical_types_are_converted():
    """Debezium dates, decimals and zoned timestamps become date, Decimal and datetime."""
    key, value = _messages("contract")[0]

    row = parse_change(key, value, partition=0, offset=0)

    assert row["fte"] == Decimal("0.6000")
    assert row["startdatum"] == date(2020, 1, 1)
    assert row["einddatum"] is None


def test_delete_takes_only_the_key():
    """A delete has the key from the message key and null for every other column."""
    key, value = _messages("employee")[3]

    row = parse_change(key, value, partition=0, offset=3)

    assert row["_cdc_op"] == "d"
    assert row["employee_id"] == "999001"
    assert row["achternaam"] is None
    assert row["mutatiedatum"] is None


def test_unknown_op_is_refused():
    """An op outside r, c, u and d raises with the position of the message."""
    key, value = _messages("employee")[1]
    envelope = json.loads(value)
    envelope["payload"]["op"] = "t"

    with pytest.raises(ValueError, match="offset 5"):
        parse_change(key, json.dumps(envelope).encode(), partition=0, offset=5)


def _employee_changes() -> pl.DataFrame:
    rows = [parse_change(key, value, partition=0, offset=i) for i, (key, value) in enumerate(_messages("employee"))]
    return pl.DataFrame(rows)


def test_current_state_flags_the_deleted_row():
    """Insert, update and delete of one key give one row with the updated values and is_deleted."""
    state = current_state(_employee_changes(), "employee_id")

    deleted = state.filter(pl.col("employee_id") == "999001").row(0, named=True)
    assert deleted["is_deleted"] is True
    assert deleted["achternaam"] == "Berg"
    assert deleted["deleted_at"] == datetime(2026, 12, 22, 18, 26, 42, 647000, tzinfo=UTC)
    live = state.filter(pl.col("employee_id") == "100001").row(0, named=True)
    assert live["is_deleted"] is False
    assert live["deleted_at"] is None
    assert state.height == 2


def test_current_state_orders_on_kafka_offset():
    """The later offset wins, also when its LSN is lower."""
    changes = _employee_changes().with_columns(pl.lit(1).alias("_cdc_lsn"))
    reordered = pl.concat([changes.slice(3), changes.slice(0, 3)])

    state = current_state(reordered, "employee_id")

    assert state.filter(pl.col("employee_id") == "999001")["is_deleted"].item() is True


def test_current_state_drops_metadata_columns():
    """The current state has the source columns plus is_deleted and deleted_at."""
    state = current_state(_employee_changes(), "employee_id")

    assert state.columns == [
        "employee_id", "voornaam", "tussenvoegsel", "achternaam", "status", "mutatiedatum", "is_deleted", "deleted_at",
    ]  # fmt: skip
