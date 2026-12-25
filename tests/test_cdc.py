# SPDX-License-Identifier: MPL-2.0
import json
import traceback
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import dagster as dg
import polars as pl
import pytest
from tests.lake_connection import connect_lake

from srdp.cdc import (
    DATE_TYPE,
    DECIMAL_TYPE,
    ZONED_TIMESTAMP_TYPE,
    CdcSettings,
    CdcSource,
    KafkaChangeReader,
    current_state,
    kafka_consumer,
    make_cdc_assets,
    parse_change,
)
from srdp.io.dlt_ducklake import BRONZE_IO_MANAGER_KEY, DltBronzeIOManager
from srdp.io.ducklake import ducklake_catalog_from_env
from srdp.io.io_manager import lake_io_manager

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


SOURCE_VALUE = "Zandstra-9917"


def _course_event(column: dict[str, object], value: object, **payload: object) -> bytes:
    """Return a create event with one source column besides the key, and the given payload fields."""
    event = {
        "schema": {"fields": [{"field": "after", "fields": [{"field": "course_id"}, column]}]},
        "payload": {
            "op": "c",
            "after": {"course_id": "c1", column["field"]: value},
            "source": {"lsn": 1, "ts_ms": 1000},
            **payload,
        },
    }
    return json.dumps(event).encode()


def _exception_chain(err: BaseException | None) -> list[BaseException]:
    """Return an exception with every cause and context behind it, also a suppressed context."""
    if err is None:
        return []
    return [err, *_exception_chain(err.__cause__), *_exception_chain(err.__context__)]


@pytest.mark.parametrize(
    ("value", "source_value"),
    [
        pytest.param(b'{"title": Zandstra-9917', SOURCE_VALUE, id="invalid-json"),
        pytest.param(_course_event({"field": "title"}, "x", after=[SOURCE_VALUE]), SOURCE_VALUE, id="envelope-type"),
        pytest.param(_course_event({"field": "title"}, "x", op=SOURCE_VALUE), SOURCE_VALUE, id="unknown-op"),
        pytest.param(_course_event({"field": "day", "name": DATE_TYPE}, SOURCE_VALUE), SOURCE_VALUE, id="date"),
        pytest.param(_course_event({"field": "day", "name": DATE_TYPE}, 1234567890), "1234567890", id="date-range"),
        pytest.param(
            _course_event({"field": "at", "name": ZONED_TIMESTAMP_TYPE}, SOURCE_VALUE), SOURCE_VALUE, id="timestamp"
        ),
        pytest.param(
            _course_event({"field": "fee", "name": DECIMAL_TYPE, "parameters": {"scale": "2"}}, SOURCE_VALUE + "é"),
            SOURCE_VALUE,
            id="decimal",
        ),
        pytest.param(
            _course_event({"field": "fee", "name": DECIMAL_TYPE}, SOURCE_VALUE), SOURCE_VALUE, id="decimal-no-scale"
        ),
        pytest.param(
            _course_event({"field": "title"}, SOURCE_VALUE).replace(b'"after", "fields"', b'"before", "fields"'),
            SOURCE_VALUE,
            id="no-after-schema",
        ),
    ],
)
def test_broken_message_hides_its_values(value, source_value):
    """A broken message gives its position, and no value of it in the error, its cause or its context."""
    with pytest.raises(ValueError, match="partition 2 offset 5") as caught:
        parse_change(value, "course_id", partition=2, offset=5)

    chain = _exception_chain(caught.value)
    assert all(source_value not in "".join(traceback.format_exception(err)) for err in chain)


def test_broken_value_names_its_column():
    """A value that does not convert gives the name of its column."""
    value = _course_event({"field": "day", "name": DATE_TYPE}, SOURCE_VALUE)

    with pytest.raises(ValueError, match="column day"):
        parse_change(value, "course_id", partition=0, offset=0)


def test_broken_envelope_names_its_field():
    """An envelope with a wrong type gives the path of the field."""
    value = _course_event({"field": "title"}, "x", source={"lsn": 1, "ts_ms": SOURCE_VALUE})

    with pytest.raises(ValueError, match=r"payload\.source\.ts_ms"):
        parse_change(value, "course_id", partition=0, offset=0)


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


def _course_source() -> CdcSource:
    return CdcSource(
        topic_prefix="edu.public",
        consumer_group="edu",
        pipeline_name="edu_cdc",
        table_prefix="edu_cdc",
        keys={"course": "course_id"},
    )


def test_cdc_assets_follow_source(ducklake_settings, fake_consumer):
    """The keys, the group and the op names come from the source description."""
    source = _course_source()

    assets = make_cdc_assets(source, lambda: fake_consumer({}), ducklake_catalog_from_env())

    keys = {key for asset in assets for key in asset.keys}
    assert keys == {dg.AssetKey(["bronze", "edu_cdc_course"]), dg.AssetKey(["silver", "edu_cdc_course"])}
    assert {group for asset in assets for group in asset.group_names_by_key.values()} == {"edu_cdc"}
    assert [asset.op.name for asset in assets] == ["edu_cdc_bronze", "silver__edu_cdc_course"]
    assert source.topic_name("course") == "edu.public.course"


def test_run_reads_the_topics_of_the_source(ducklake_settings, fake_consumer, monkeypatch, tmp_path):
    """A run reads the topic, key column and pipeline name of the source description."""
    monkeypatch.setenv("DLT_DATA_DIR", str(tmp_path / "dlt"))
    columns = [{"field": "course_id"}, {"field": "title"}]
    event = {
        "schema": {"fields": [{"field": "after", "fields": columns}]},
        "payload": {"op": "c", "after": {"course_id": "c1", "title": "Algebra"}, "source": {"lsn": 1, "ts_ms": 1000}},
    }
    topics = {"edu.public.course": [(uuid.uuid4().bytes, json.dumps(event).encode())]}
    assets = make_cdc_assets(_course_source(), lambda: fake_consumer(topics), ducklake_catalog_from_env())

    dg.materialize(
        assets,
        resources={"io_manager": lake_io_manager, BRONZE_IO_MANAGER_KEY: DltBronzeIOManager()},
        raise_on_error=True,
    )

    with connect_lake(ducklake_settings) as conn:
        rows = conn.execute("SELECT course_id, title, is_deleted FROM ducklake.silver.edu_cdc_course").fetchall()
    assert rows == [("c1", "Algebra", False)]
    assert (tmp_path / "dlt" / "pipelines" / "edu_cdc").is_dir()


def test_run_stops_on_a_broken_message(ducklake_settings, fake_consumer, monkeypatch, tmp_path, capfd):
    """Every run fails on a broken message, names its position and logs no value of it."""
    monkeypatch.setenv("DLT_DATA_DIR", str(tmp_path / "dlt"))
    good = _course_event({"field": "day", "name": DATE_TYPE}, 1)
    broken = _course_event({"field": "day", "name": DATE_TYPE}, SOURCE_VALUE)
    topics = {"edu.public.course": [(b"1", good), (b"2", broken)]}
    assets = make_cdc_assets(_course_source(), lambda: fake_consumer(topics), ducklake_catalog_from_env())
    resources = {"io_manager": lake_io_manager, BRONZE_IO_MANAGER_KEY: DltBronzeIOManager()}

    runs = [dg.materialize(assets, resources=resources, raise_on_error=False) for _ in range(2)]

    for run in runs:
        assert not run.success
        failure = str(run.failure_data_for_node("edu_cdc_bronze"))
        assert "edu.public.course: cannot read the message at partition 0 offset 1" in failure
        assert SOURCE_VALUE not in failure
    output = capfd.readouterr()
    assert SOURCE_VALUE not in output.out + output.err


def test_consumer_joins_the_given_group(monkeypatch):
    """The Kafka consumer signs in with the settings and joins the group of the caller."""
    configs: list[dict[str, object]] = []
    monkeypatch.setattr("srdp.cdc.Consumer", configs.append)
    settings = CdcSettings(bootstrap_servers="127.0.0.1:1", username="reader", password="synthetic")  # noqa: S106 - synthetic test value

    kafka_consumer(settings, "edu-bronze")

    assert (configs[0]["group.id"], configs[0]["sasl.username"]) == ("edu-bronze", "reader")
