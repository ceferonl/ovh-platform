"""Tests for the copy of the old lake bucket to the new one."""

from dataclasses import dataclass, field

import pytest

from srdp.setup.padc_lake_switch import CopyReport, copy_all


@dataclass
class FakeStore:
    """In-memory object store."""

    objects: dict[str, bytes] = field(default_factory=dict)

    def keys(self) -> list[str]:
        """Return the sorted keys."""
        return sorted(self.objects)

    def read(self, key: str) -> bytes:
        """Return the bytes of one object."""
        return self.objects[key]

    def write(self, key: str, body: bytes) -> None:
        """Store one object."""
        self.objects[key] = body


class CorruptStore(FakeStore):
    """A store that returns other bytes than it got."""

    def read(self, key: str) -> bytes:
        """Return the bytes with one byte added."""
        return self.objects[key] + b"!"


class LossyStore(FakeStore):
    """A store that does not list what it got."""

    def keys(self) -> list[str]:
        """Return no key."""
        return []


def test_copy_all_copies_and_counts() -> None:
    source, target = FakeStore({"dev/main/a": b"abc", "dev/gold/b": b"de"}), FakeStore({})
    assert copy_all(source, target) == CopyReport(objects=2, size=5)
    assert target.objects == source.objects


def test_copy_all_finishes_partial_copy() -> None:
    source = FakeStore({"a": b"1", "b": b"2"})
    target = FakeStore({"a": b"broken"})
    copy_all(source, target)
    assert target.objects == source.objects


def test_copy_all_refuses_extra_objects() -> None:
    target = FakeStore({"dev/main/_s3_key_check/x": b"t"})
    with pytest.raises(ValueError, match="_s3_key_check/x"):
        copy_all(FakeStore({"a": b"1"}), target)
    assert "a" not in target.objects


def test_copy_all_detects_changed_bytes() -> None:
    """The target returns other bytes than it got."""
    with pytest.raises(RuntimeError, match="checksum"):
        copy_all(FakeStore({"a": b"1"}), CorruptStore({}))


def test_copy_all_compares_key_lists() -> None:
    """The listing of the target misses a key after the copy."""
    with pytest.raises(RuntimeError, match="key lists"):
        copy_all(FakeStore({"a": b"1"}), LossyStore({}))
