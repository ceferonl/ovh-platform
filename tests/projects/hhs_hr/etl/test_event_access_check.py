# SPDX-License-Identifier: MPL-2.0
import logging
import os
import subprocess
import sys
from pathlib import Path

import confluent_kafka as ck
import pytest

from etl import event_access_check
from etl.event_access_check import check_subscriber_cannot_publish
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
