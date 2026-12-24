# SPDX-License-Identifier: MPL-2.0
import json
import subprocess
import sys
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from srdp.events.model import (
    GoldEventSettings,
    GoldMaterializedEvent,
    InvalidEventError,
    encode_value,
    event_headers,
    format_event_line,
    kafka_client_config,
    parse_message,
)

SOURCE = "/srdp/hr"
RUN_ID = "3417c8a5-1430-48af-badb-9518dc7ccccb"
MATERIALIZED_AT = datetime(2026, 12, 22, 8, 10, 3, tzinfo=UTC)
FIELDS = {
    "asset_key": ["gold", "hr_employee"],
    "table": "ducklake.gold.hr_employee",
    "run_id": RUN_ID,
    "job_name": "hr_chain_job",
    "row_count": 200,
    "max_modified_at": datetime(2026, 12, 22, 8, 9, 41, 123456, tzinfo=UTC),
}


@pytest.fixture
def event() -> GoldMaterializedEvent:
    """The synthetic gold event of the spec example."""
    return GoldMaterializedEvent(**FIELDS)


def test_headers_are_exactly_seven(event):
    """The headers are the seven CloudEvents attributes in spec order."""
    headers = event_headers(event, MATERIALIZED_AT, SOURCE)
    assert [name for name, _ in headers] == [
        "ce_specversion",
        "ce_id",
        "ce_source",
        "ce_type",
        "ce_time",
        "ce_subject",
        "content-type",
    ]
    assert dict(headers) == {
        "ce_specversion": b"1.0",
        "ce_id": f"{RUN_ID}:gold/hr_employee".encode(),
        "ce_source": b"/srdp/hr",
        "ce_type": b"srdp.asset.materialized",
        "ce_time": b"2026-12-22T08:10:03Z",
        "ce_subject": b"gold/hr_employee",
        "content-type": b"application/json",
    }


def test_headers_carry_given_source(event):
    """ce_source is the source that the caller gives."""
    assert dict(event_headers(event, MATERIALIZED_AT, "/srdp/education"))["ce_source"] == b"/srdp/education"


def test_value_has_exactly_six_fields(event):
    """The value is the six-field JSON of the spec."""
    assert json.loads(encode_value(event)) == {
        "asset_key": ["gold", "hr_employee"],
        "table": "ducklake.gold.hr_employee",
        "run_id": RUN_ID,
        "job_name": "hr_chain_job",
        "row_count": 200,
        "max_modified_at": "2026-12-22T08:09:41.123456Z",
    }


def test_max_modified_at_empty_is_null():
    """An empty table gives a null watermark."""
    empty = GoldMaterializedEvent(**{**FIELDS, "max_modified_at": None})
    assert json.loads(encode_value(empty))["max_modified_at"] is None


def test_event_rejects_extra_fields():
    """An unknown field such as null_counts fails validation."""
    with pytest.raises(ValidationError):
        GoldMaterializedEvent(**FIELDS, null_counts={})


def test_event_rejects_naive_datetime():
    """A naive max_modified_at fails validation."""
    with pytest.raises(ValidationError):
        GoldMaterializedEvent(**{**FIELDS, "max_modified_at": "2026-12-22T08:09:41"})


def test_parse_message_roundtrip(event):
    """Headers and value parse back into the same event."""
    received = parse_message(event_headers(event, MATERIALIZED_AT, SOURCE), encode_value(event))
    assert received.event_id == f"{RUN_ID}:gold/hr_employee"
    assert received.subject == "gold/hr_employee"
    assert received.time == MATERIALIZED_AT
    assert received.data == event


def test_parse_message_rejects_wrong_type(event):
    """A foreign ce_type is an invalid event."""
    headers = [(n, b"other" if n == "ce_type" else v) for n, v in event_headers(event, MATERIALIZED_AT, SOURCE)]
    with pytest.raises(InvalidEventError):
        parse_message(headers, encode_value(event))


def test_parse_message_rejects_bad_json(event):
    """Broken JSON is an invalid event."""
    with pytest.raises(InvalidEventError):
        parse_message(event_headers(event, MATERIALIZED_AT, SOURCE), b"{")


def test_parse_message_rejects_missing_header(event):
    """A missing ce_id is an invalid event."""
    headers = [(n, v) for n, v in event_headers(event, MATERIALIZED_AT, SOURCE) if n != "ce_id"]
    with pytest.raises(InvalidEventError):
        parse_message(headers, encode_value(event))


def test_parse_message_rejects_no_headers(event):
    """A message without headers is an invalid event."""
    with pytest.raises(InvalidEventError):
        parse_message(None, encode_value(event))


def test_format_event_line(event):
    """The log line matches spec section 9."""
    received = parse_message(event_headers(event, MATERIALIZED_AT, SOURCE), encode_value(event))
    assert format_event_line(received) == (
        f"2026-12-22T08:10:03Z gold/hr_employee rows=200 max_modified_at=2026-12-22T08:09:41.123456Z run={RUN_ID}"
    )


def test_format_event_line_null_watermark():
    """An empty table prints max_modified_at=null."""
    empty = GoldMaterializedEvent(**{**FIELDS, "max_modified_at": None})
    received = parse_message(event_headers(empty, MATERIALIZED_AT, SOURCE), encode_value(empty))
    assert "max_modified_at=null " in format_event_line(received)


def test_client_config_signs_in_with_plain(monkeypatch):
    """The client config holds the four SASL keys and the plain password."""
    monkeypatch.setenv("GOLD_EVENTS_BOOTSTRAP_SERVERS", "kafka.invalid:9092")
    monkeypatch.setenv("GOLD_EVENTS_USERNAME", "publisher")
    monkeypatch.setenv("GOLD_EVENTS_PASSWORD", "synthetic-pw")
    config = kafka_client_config(GoldEventSettings(), "x")
    assert config == {
        "bootstrap.servers": "kafka.invalid:9092",
        "security.protocol": "SASL_PLAINTEXT",
        "sasl.mechanisms": "PLAIN",
        "sasl.username": "publisher",
        "sasl.password": "synthetic-pw",
        "client.id": "x",
    }


def test_settings_need_all_three(monkeypatch):
    """Without the password the settings fail and the error shows no input."""
    monkeypatch.setenv("GOLD_EVENTS_BOOTSTRAP_SERVERS", "kafka.invalid:9092")
    monkeypatch.setenv("GOLD_EVENTS_USERNAME", "publisher")
    monkeypatch.delenv("GOLD_EVENTS_PASSWORD", raising=False)
    with pytest.raises(ValidationError) as caught:
        GoldEventSettings()
    message = str(caught.value)
    assert "password" in message
    assert "input_value" not in message


def test_events_does_not_import_dagster():
    """Importing srdp.events.model leaves dagster out of sys.modules."""
    result = subprocess.run(
        [sys.executable, "-c", "import srdp.events.model, sys; assert 'dagster' not in sys.modules"],
        check=False,
    )
    assert result.returncode == 0
