# SPDX-License-Identifier: MPL-2.0
import logging
import os
import subprocess
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path

import confluent_kafka as ck
import pytest

from etl.event_listener import POLL_TIMEOUT_SECONDS, handle_message, kafka_consumer, run
from etl.events import LISTENER_GROUP, TOPIC, GoldEventSettings, GoldMaterializedEvent, encode_value, event_headers

REPO_ROOT = Path(__file__).resolve().parents[4]
MATERIALIZED_AT = datetime(2026, 12, 22, 8, 10, 3, tzinfo=UTC)
WATERMARK = datetime(2026, 12, 22, 8, 9, 41, 123456, tzinfo=UTC)
RUN_ID = "3417c8a5-1430-48af-badb-9518dc7ccccb"
LINE = f"2026-12-22T08:10:03Z gold/hr_employee rows=200 max_modified_at=2026-12-22T08:09:41.123456Z run={RUN_ID}"


class FakeConsumer:
    """A consumer that records subscribe, commit and close, and plays back fixed polls."""

    def __init__(self, polls: list[ck.Message | None] | None = None, stop: threading.Event | None = None) -> None:
        """Store the poll results; ``stop`` is set when they run out."""
        self.polls = list(polls or [])
        self.stop = stop
        self.subscribed: list[str] = []
        self.committed: list[ck.Message] = []
        self.closed = False

    def subscribe(self, topics: list[str]) -> None:
        """Record the topics."""
        self.subscribed = topics

    def poll(self, timeout: float) -> ck.Message | None:
        """Return the next poll result, and set ``stop`` after the last one."""
        del timeout
        message = self.polls.pop(0) if self.polls else None
        if not self.polls and self.stop is not None:
            self.stop.set()
        return message

    def commit(self, message: ck.Message, asynchronous: bool) -> None:  # noqa: FBT001
        """Record the committed message."""
        assert asynchronous is False
        self.committed.append(message)

    def close(self) -> None:
        """Record the close."""
        self.closed = True


def _event(run_id: str = RUN_ID) -> GoldMaterializedEvent:
    return GoldMaterializedEvent(
        asset_key=["gold", "hr_employee"],
        table="ducklake.gold.hr_employee",
        run_id=run_id,
        job_name="hhs_hr_chain",
        row_count=200,
        max_modified_at=WATERMARK,
    )


def _message(offset: int = 0, *, event: GoldMaterializedEvent | None = None, value: bytes | None = None) -> ck.Message:
    event = event or _event()
    return ck.Message(
        topic=TOPIC,
        partition=0,
        offset=offset,
        key=b"gold/hr_employee",
        value=value if value is not None else encode_value(event),
        headers=event_headers(event, MATERIALIZED_AT),
    )


def test_valid_message_logs_one_line(caplog):
    """A valid event gives the spec line at INFO and one commit."""
    consumer = FakeConsumer()
    message = _message()
    with caplog.at_level(logging.INFO):
        handle_message(consumer, message)
    assert [record.getMessage() for record in caplog.records] == [LINE]
    assert consumer.committed == [message]


def test_invalid_message_is_committed(caplog):
    """A broken JSON value gives one ERROR with partition and offset, and a commit."""
    consumer = FakeConsumer()
    message = _message(offset=7, value=b"{")
    with caplog.at_level(logging.INFO):
        handle_message(consumer, message)
    assert [record.levelno for record in caplog.records] == [logging.ERROR]
    assert "partition 0 offset 7" in caplog.records[0].getMessage()
    assert consumer.committed == [message]


def test_error_message_is_not_committed(caplog):
    """A message that carries a Kafka error gives one WARNING and no commit."""
    consumer = FakeConsumer()
    failed = ck.Message(topic=TOPIC, error=ck.KafkaError(ck.KafkaError.UNKNOWN_TOPIC_OR_PART))
    with caplog.at_level(logging.INFO):
        handle_message(consumer, failed)
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    assert consumer.committed == []


def test_run_closes_consumer_on_stop():
    """The loop subscribes to the topic, stops after the event is set and closes the consumer."""
    stop = threading.Event()
    consumer = FakeConsumer([None, None], stop)
    run(consumer, stop)
    assert consumer.subscribed == [TOPIC]
    assert consumer.closed


def test_duplicate_events_show_same_run(caplog):
    """Two messages with one ce_id give two lines with the same run."""
    consumer = FakeConsumer()
    with caplog.at_level(logging.INFO):
        handle_message(consumer, _message(offset=0))
        handle_message(consumer, _message(offset=1))
    lines = [record.getMessage() for record in caplog.records]
    assert len(lines) == 2
    assert {line.rsplit("run=", 1)[1] for line in lines} == {RUN_ID}


def test_consumer_config_uses_listener_group(monkeypatch):
    """The consumer joins the listener group and commits by hand."""
    made: list[dict[str, str]] = []
    monkeypatch.setattr(ck, "Consumer", lambda config, **_kwargs: made.append(config))
    kafka_consumer(GoldEventSettings())
    assert made[0]["group.id"] == LISTENER_GROUP == "gold-event-listener"
    assert made[0]["auto.offset.reset"] == "earliest"
    assert made[0]["enable.auto.commit"] == "false"


def test_poll_timeout_is_one_second():
    """The poll timeout is short enough for a quick stop."""
    assert pytest.approx(1.0) == POLL_TIMEOUT_SECONDS


def test_listener_does_not_import_dagster():
    """Importing etl.event_listener leaves dagster out of sys.modules."""
    result = subprocess.run(
        [sys.executable, "-c", "import etl.event_listener, sys; assert 'dagster' not in sys.modules"],
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "projects/hhs-hr/src")},
        check=False,
    )
    assert result.returncode == 0
