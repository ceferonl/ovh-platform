# SPDX-License-Identifier: MPL-2.0
import logging
import os
import subprocess
import sys
from pathlib import Path

import confluent_kafka as ck
import pytest

from etl import event_access_check
from etl.event_access_check import check_bad_password_is_denied, check_subscriber_cannot_publish
from etl.events import GoldEventSettings

REPO_ROOT = Path(__file__).resolve().parents[4]


class AcceptingProducer:
    """A producer whose broker accepts every message."""

    def __init__(self, config: dict[str, object], **kwargs: object) -> None:
        """Store the config; the logger argument is ignored."""
        del kwargs
        self.config = config
        self.callbacks: list[object] = []

    def produce(self, topic: str, **kwargs: object) -> None:
        """Keep the delivery callback."""
        del topic
        self.callbacks.append(kwargs["on_delivery"])

    def flush(self, timeout: float) -> int:
        """Report a successful delivery of every message."""
        del timeout
        for callback in self.callbacks:
            callback(None, None)  # ty: ignore[call-non-callable]
        return 0


def test_subscriber_check_flags_success(monkeypatch):
    """A producer without an error makes the check return a line."""
    monkeypatch.setattr(ck, "Producer", AcceptingProducer)
    line = check_subscriber_cannot_publish(GoldEventSettings())
    assert line is not None
    assert "published" in line


class DenyingProducer(AcceptingProducer):
    """A producer whose broker refuses the topic in the delivery report."""

    def flush(self, timeout: float) -> int:
        """Report a topic authorization failure for every message."""
        del timeout
        error = ck.KafkaError(ck.KafkaError.TOPIC_AUTHORIZATION_FAILED)
        for callback in self.callbacks:
            callback(error, None)  # ty: ignore[call-non-callable]
        return 0


class FatalProducer(AcceptingProducer):
    """A producer whose flush raises a fatal cluster authorization error."""

    def flush(self, timeout: float) -> int:
        """Raise the fatal error."""
        del timeout
        raise ck.KafkaException(ck.KafkaError(ck.KafkaError.CLUSTER_AUTHORIZATION_FAILED))


def test_subscriber_check_passes_on_topic_denied(monkeypatch):
    """A topic authorization failure in the delivery report gives None."""
    monkeypatch.setattr(ck, "Producer", DenyingProducer)
    assert check_subscriber_cannot_publish(GoldEventSettings()) is None


def test_subscriber_check_survives_fatal_error(monkeypatch):
    """A fatal cluster authorization error from flush gives None, not a crash."""
    monkeypatch.setattr(ck, "Producer", FatalProducer)
    assert check_subscriber_cannot_publish(GoldEventSettings()) is None


def test_subscriber_producer_not_idempotent(monkeypatch):
    """The check producer does not ask for idempotence."""
    seen: list[dict[str, object]] = []

    class Spy(DenyingProducer):
        def __init__(self, config: dict[str, object], **kwargs: object) -> None:
            super().__init__(config, **kwargs)
            seen.append(config)

    monkeypatch.setattr(ck, "Producer", Spy)
    check_subscriber_cannot_publish(GoldEventSettings())
    assert "enable.idempotence" not in seen[0]


def test_bad_password_client_is_quiet(monkeypatch):
    """The admin client gets the module logger and log level 0."""
    seen: dict[str, object] = {}

    class FakeAdmin:
        def __init__(self, config: dict[str, object], **kwargs: object) -> None:
            seen["config"] = config
            seen["kwargs"] = kwargs

        def list_topics(self, timeout: float) -> None:
            del timeout
            raise ck.KafkaException(ck.KafkaError(ck.KafkaError._AUTHENTICATION))

        def poll(self, timeout: float) -> int:
            del timeout
            return 0

    monkeypatch.setattr(event_access_check, "AdminClient", FakeAdmin)
    assert check_bad_password_is_denied(GoldEventSettings()) is None
    assert seen["config"]["log_level"] == "0"  # ty: ignore[invalid-argument-type]
    assert seen["kwargs"] == {"logger": event_access_check.logger}


def test_access_check_fails_on_unexpected_success(monkeypatch, caplog):
    """Two passing checks and one failing check give two PASS lines, one FAIL line and exit 1."""
    monkeypatch.setattr(event_access_check, "check_subscriber_cannot_publish", lambda _settings: None)
    monkeypatch.setattr(event_access_check, "check_foreign_group_is_denied", lambda _settings: "group read a message")
    monkeypatch.setattr(event_access_check, "check_bad_password_is_denied", lambda _settings: None)
    with caplog.at_level(logging.INFO), pytest.raises(SystemExit) as caught:
        event_access_check.main()
    assert caught.value.code == 1
    assert [record.getMessage() for record in caplog.records] == [
        "PASS subscriber_cannot_publish",
        "FAIL foreign_group_is_denied: group read a message",
        "PASS bad_password_is_denied",
    ]


def test_access_check_does_not_import_dagster():
    """Importing etl.event_access_check leaves dagster out of sys.modules."""
    result = subprocess.run(
        [sys.executable, "-c", "import etl.event_access_check, sys; assert 'dagster' not in sys.modules"],
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "projects/hhs-hr/src")},
        check=False,
    )
    assert result.returncode == 0
