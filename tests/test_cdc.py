# SPDX-License-Identifier: MPL-2.0
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest

from srdp.cdc import KafkaChangeReader, current_state, parse_change

FIXTURES = Path(__file__).parent / "projects" / "hr" / "etl" / "fixtures" / "debezium"


def _messages(table: str) -> list[tuple[bytes, bytes]]:
    """Return the key and value bytes of the recorded Debezium messages of one table."""
    rows = json.loads((FIXTURES / f"{table}.json").read_text())
    return [(json.dumps(row["key"]).encode(), json.dumps(row["value"]).encode()) for row in rows]


def test_snapshot_row_keeps_after_values():
    """A snapshot event gives the row of `after` with op r, LSN and position."""
    _, value = _messages("employee")[0]

    row = parse_change(value, "employee_id", partition=0, offset=7)

    assert row["employee_id"] == "100001"
    assert row["achternaam"] == "Jansen"
    assert row["mutatiedatum"] == datetime(2026, 12, 22, 18, 25, 44, 906688, tzinfo=UTC)
    assert row["_cdc_op"] == "r"
    assert row["_cdc_lsn"] == 29699824
    assert row["_cdc_ts_ms"] == 1797963982900
    assert (row["_kafka_partition"], row["_kafka_offset"]) == (0, 7)


def test_logical_types_are_converted():
    """Debezium dates, decimals and zoned timestamps become date, Decimal and datetime."""
    _, value = _messages("contract")[0]

    row = parse_change(value, "contract_id", partition=0, offset=0)

    assert row["fte"] == Decimal("0.6000")
    assert row["startdatum"] == date(2020, 1, 1)
    assert row["einddatum"] is None


def test_delete_takes_only_the_key():
    """A delete has the key column from `before` and null for every other column."""
    _, value = _messages("employee")[3]

    row = parse_change(value, "employee_id", partition=0, offset=3)

    assert row["_cdc_op"] == "d"
    assert row["employee_id"] == "999001"
    assert row["achternaam"] is None
    assert row["mutatiedatum"] is None


def test_delete_with_only_key_in_before():
    """A delete of a dropped table, with nulls beside the key in `before`, gives the key."""
    envelope = json.loads(_messages("employee")[3][1])
    before = envelope["payload"]["before"]
    envelope["payload"]["before"] = dict.fromkeys(before) | {"employee_id": "999001"}

    row = parse_change(json.dumps(envelope).encode(), "employee_id", partition=0, offset=3)

    assert row["employee_id"] == "999001"
    assert row["voornaam"] is None


def test_delete_without_key_is_refused():
    """A delete without the key column in `before` raises with the position of the message."""
    envelope = json.loads(_messages("employee")[3][1])
    envelope["payload"]["before"] = None

    with pytest.raises(ValueError, match="offset 3"):
        parse_change(json.dumps(envelope).encode(), "employee_id", partition=0, offset=3)


def test_unknown_op_is_refused():
    """An op outside r, c, u and d raises with the position of the message."""
    envelope = json.loads(_messages("employee")[1][1])
    envelope["payload"]["op"] = "t"

    with pytest.raises(ValueError, match="offset 5"):
        parse_change(json.dumps(envelope).encode(), "employee_id", partition=0, offset=5)


def _employee_changes() -> pl.DataFrame:
    rows = [
        parse_change(value, "employee_id", partition=0, offset=i) for i, (_, value) in enumerate(_messages("employee"))
    ]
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


def test_reader_reads_up_to_high_watermark(fake_consumer):
    """The reader yields the messages from the start offset to the high watermark."""
    consumer = fake_consumer({"hr-cdc.public.employee": _messages("employee")})

    changes = list(KafkaChangeReader(consumer).read("hr-cdc.public.employee", {0: 2}))

    assert [(change.partition, change.offset) for change in changes] == [(0, 2), (0, 3)]


def test_reader_skips_a_read_topic(fake_consumer):
    """A topic read up to its high watermark gives nothing and assigns nothing."""
    consumer = fake_consumer({"hr-cdc.public.employee": _messages("employee")})

    assert list(KafkaChangeReader(consumer).read("hr-cdc.public.employee", {0: 4})) == []
    assert consumer.assigned == []


def test_reader_times_out_without_messages(fake_consumer):
    """A missing message before the high watermark ends the read with TimeoutError."""
    consumer = fake_consumer({"hr-cdc.public.employee": _messages("employee")}, deliver=False)

    with pytest.raises(TimeoutError, match="partition 0 up to offset 4"):
        list(KafkaChangeReader(consumer, idle_timeout=0.05).read("hr-cdc.public.employee", {}))


def test_reader_refuses_a_missing_topic(fake_consumer):
    """A topic that the broker does not know raises LookupError."""
    with pytest.raises(LookupError, match=r"hr-cdc\.public\.employee"):
        list(KafkaChangeReader(fake_consumer({})).read("hr-cdc.public.employee", {}))
