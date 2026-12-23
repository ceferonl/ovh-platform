"""Tests for copying the role passwords to the integration OKMS domain."""

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field

import pytest

from srdp.setup.okms_integration import COPIES, copy_secrets

READER = "srdp/srdp-ods-pg-reader"
UC3 = "srdp/srdp-uc3"
TARGET_READER = "integration/srdp-ods-pg-reader"
TARGET_UC3 = "integration/srdp-uc3"
SOURCE: dict[str, dict[str, object]] = {READER: {"password": "a"}, UC3: {"db-password": "b"}}


@dataclass
class FakeStore:
    """A secret store in memory that counts writes."""

    data: dict[str, dict[str, object]] = field(default_factory=dict)
    writes: list[tuple[str, str, dict[str, object]]] = field(default_factory=list)

    def read(self, path: str) -> dict[str, object] | None:
        """Return the data on a path, or None."""
        return self.data.get(path)

    def create(self, path: str, data: Mapping[str, object]) -> None:
        """Record a create."""
        self.writes.append(("create", path, dict(data)))
        self.data[path] = dict(data)

    def update(self, path: str, data: Mapping[str, object]) -> None:
        """Record an update."""
        self.writes.append(("update", path, dict(data)))
        self.data[path] = dict(data)


def test_copy_creates_missing_target() -> None:
    """Empty target gets both paths."""
    target = FakeStore()
    written = copy_secrets(FakeStore(dict(SOURCE)), target, COPIES)
    assert target.data == {TARGET_READER: {"password": "a"}, TARGET_UC3: {"db-password": "b"}}
    assert written == [TARGET_READER, TARGET_UC3]


def test_same_value_is_not_written() -> None:
    """Equal target gives no write."""
    target = FakeStore({TARGET_READER: {"password": "a"}, TARGET_UC3: {"db-password": "b"}})
    assert copy_secrets(FakeStore(dict(SOURCE)), target, COPIES) == []
    assert target.writes == []


def test_changed_source_updates_target() -> None:
    """Different target value gets an update."""
    target = FakeStore({TARGET_READER: {"password": "old"}, TARGET_UC3: {"db-password": "b"}})
    copy_secrets(FakeStore(dict(SOURCE)), target, COPIES)
    assert target.writes == [("update", TARGET_READER, {"password": "a"})]


def test_missing_source_writes_nothing() -> None:
    """Missing source path fails before any write."""
    target = FakeStore()
    with pytest.raises(ValueError, match=UC3):
        copy_secrets(FakeStore({READER: {"password": "a"}}), target, COPIES)
    assert target.writes == []


def test_missing_key_writes_nothing_and_hides_value() -> None:
    """Source without its key fails with path and key only."""
    target = FakeStore()
    with pytest.raises(ValueError, match="db-password") as err:
        copy_secrets(FakeStore({READER: {"password": "a"}, UC3: {"other": "secret-x"}}), target, COPIES)
    assert "secret-x" not in str(err.value)
    assert target.writes == []


def test_non_string_value_writes_nothing() -> None:
    """Source key with a non-string value fails with path and key only."""
    target = FakeStore()
    with pytest.raises(ValueError, match=f"{UC3}.*db-password") as err:
        copy_secrets(FakeStore({READER: {"password": "a"}, UC3: {"db-password": {"x": "secret-y"}}}), target, COPIES)
    assert "secret-y" not in str(err.value)
    assert target.writes == []


def test_copy_logs_no_value(caplog: pytest.LogCaptureFixture) -> None:
    """Log holds paths and keys, not values."""
    source = FakeStore({READER: {"password": "reader-pw-7f3k"}, UC3: {"db-password": "uc3-pw-9q2m"}})
    with caplog.at_level(logging.INFO):
        copy_secrets(source, FakeStore(), COPIES)
    assert TARGET_READER in caplog.text
    assert TARGET_UC3 in caplog.text
    assert "reader-pw-7f3k" not in caplog.text
    assert "uc3-pw-9q2m" not in caplog.text
