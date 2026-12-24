"""Tests for copying the role passwords to the integration OKMS domain."""

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field

import pytest

from srdp.setup.okms_integration import COPIES, Copy, copy_secrets

READER = "srdp/srdp-ods-pg-reader"
UC3 = "srdp/srdp-uc3"
TARGET_READER = "integration/srdp-ods-pg-reader"
TARGET_UC3 = "integration/srdp-uc3"
DHI = "srdp/srdp-dhi-pull"
WRITE = "srdp/srdp-monitoring-write"
TARGET_DHI = "integration/dhi-pull"
TARGET_WRITE = "integration/monitoring-write"
SOURCE: dict[str, dict[str, object]] = {
    READER: {"password": "a"},
    UC3: {"db-password": "b"},
    DHI: {"username": "robot", "token": "t"},
    WRITE: {"password": "w"},
}
TARGET: dict[str, dict[str, object]] = {
    TARGET_READER: {"password": "a"},
    TARGET_UC3: {"db-password": "b"},
    TARGET_DHI: {"username": "robot", "token": "t"},
    TARGET_WRITE: {"password": "w"},
}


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
    assert target.data == TARGET
    assert written == [TARGET_READER, TARGET_UC3, TARGET_DHI, TARGET_WRITE]


def test_same_value_is_not_written() -> None:
    """Equal target gives no write."""
    target = FakeStore(dict(TARGET))
    assert copy_secrets(FakeStore(dict(SOURCE)), target, COPIES) == []
    assert target.writes == []


def test_changed_source_updates_target() -> None:
    """Different target value gets an update."""
    target = FakeStore({**TARGET, TARGET_READER: {"password": "old"}})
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
    with pytest.raises(TypeError, match=f"{UC3}.*db-password") as err:
        copy_secrets(FakeStore({READER: {"password": "a"}, UC3: {"db-password": {"x": "secret-y"}}}), target, COPIES)
    assert "secret-y" not in str(err.value)
    assert target.writes == []


def test_copy_logs_no_value(caplog: pytest.LogCaptureFixture) -> None:
    """Log holds paths and keys, not values."""
    secrets = ("reader-pw-7f3k", "uc3-pw-9q2m", "dhi-user-4k8d", "dhi-token-2x6v", "write-pw-5n1c")
    reader, uc3, user, token, write = secrets
    source = FakeStore(
        {
            READER: {"password": reader},
            UC3: {"db-password": uc3},
            DHI: {"username": user, "token": token},
            WRITE: {"password": write},
        }
    )
    with caplog.at_level(logging.INFO):
        copy_secrets(source, FakeStore(), COPIES)
    assert TARGET_READER in caplog.text
    assert TARGET_UC3 in caplog.text
    assert not [value for value in secrets if value in caplog.text]


def test_shared_target_gets_one_write() -> None:
    """Two copies with one target give one write with both keys."""
    copies = (Copy(source=DHI, key="username", target=TARGET_DHI), Copy(source=DHI, key="token", target=TARGET_DHI))
    target = FakeStore()
    assert copy_secrets(FakeStore(dict(SOURCE)), target, copies) == [TARGET_DHI]
    assert target.writes == [("create", TARGET_DHI, {"username": "robot", "token": "t"})]


def test_shared_target_replaces_path() -> None:
    """One changed key rewrites the target with every copied key and drops the others."""
    target = FakeStore({**TARGET, TARGET_DHI: {"username": "robot", "token": "old", "extra": "x"}})
    copy_secrets(FakeStore(dict(SOURCE)), target, COPIES)
    assert target.writes == [("update", TARGET_DHI, {"username": "robot", "token": "t"})]
