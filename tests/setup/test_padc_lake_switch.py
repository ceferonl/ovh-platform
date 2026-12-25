"""Tests for the copy of the old lake bucket to the new one."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from io import BytesIO

import pytest

from srdp.setup.padc_lake import LakeSettings, Page
from srdp.setup.padc_lake_switch import CopyReport, GetResponse, copy_all, main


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


class FailingStore(FakeStore):
    """A store whose reads and writes raise an error that holds a secret."""

    def read(self, key: str) -> bytes:
        """Fail."""
        msg = f"secret-value for {key}"
        raise OSError(msg)

    def write(self, key: str, body: bytes) -> None:
        """Fail."""
        msg = f"secret-value for {key}, {len(body)} bytes"
        raise OSError(msg)


@pytest.mark.parametrize(
    ("source", "target"),
    [(FailingStore({"dev/gold/b": b"1"}), FakeStore({})), (FakeStore({"dev/gold/b": b"1"}), FailingStore({}))],
    ids=["get", "put"],
)
def test_copy_all_names_failed_object(source: FakeStore, target: FakeStore) -> None:
    """A failed get or put names the object key, without the text of the error."""
    with pytest.raises(RuntimeError, match=r"'dev/gold/b'.*OSError") as raised:
        copy_all(source, target)
    assert "secret-value" not in str(raised.value)


class UnlistableStore(FakeStore):
    """A store whose listing raises an error that holds a secret."""

    def keys(self) -> list[str]:
        """Fail."""
        msg = "secret-value"
        raise OSError(msg)


@pytest.mark.parametrize(
    ("source", "target", "side"),
    [(UnlistableStore({}), FakeStore({}), "source"), (FakeStore({"a": b"1"}), UnlistableStore({}), "target")],
    ids=["source", "target"],
)
def test_copy_all_names_failed_listing(source: FakeStore, target: FakeStore, side: str) -> None:
    """A failed listing names the side of the bucket, without the text of the error."""
    with pytest.raises(RuntimeError, match=rf"listing of the {side} bucket failed: OSError$") as raised:
        copy_all(source, target)
    assert "secret-value" not in str(raised.value)


class FakeClient:
    """An S3 client that opens only the bucket of its settings."""

    def __init__(self, settings: LakeSettings, buckets: dict[str, dict[str, bytes]]) -> None:
        """Store the bucket that the access key opens."""
        self._name = settings.access_key_id.removesuffix("-key")
        self._objects = buckets[self._name]

    def get_paginator(self, _operation: str) -> "FakeClient":
        """Return the paginator."""
        return self

    def paginate(self, *, Bucket: str) -> Iterator[Page]:  # noqa: N803
        """Yield one page with every key."""
        assert Bucket == self._name
        yield {"Contents": [{"Key": key} for key in sorted(self._objects)]}

    def get_object(self, *, Bucket: str, Key: str) -> GetResponse:  # noqa: N803
        """Return one object."""
        assert Bucket == self._name
        return {"Body": BytesIO(self._objects[Key])}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes) -> None:  # noqa: N803
        """Store one object."""
        assert Bucket == self._name
        self._objects[Key] = Body


def test_main_copies_old_to_new(monkeypatch: pytest.MonkeyPatch) -> None:
    """``main`` reads the bucket of ``PADC_OLD_LAKE_*`` and writes the one of ``PADC_LAKE_*``."""
    buckets: dict[str, dict[str, bytes]] = {"old": {"dev/main/a": b"abc"}, "new": {}}
    for prefix, name in (("PADC_OLD_LAKE_", "old"), ("PADC_LAKE_", "new")):
        monkeypatch.setenv(f"{prefix}BUCKET", name)
        monkeypatch.setenv(f"{prefix}ENDPOINT", "https://s3.example.test")
        monkeypatch.setenv(f"{prefix}REGION", "gra")
        monkeypatch.setenv(f"{prefix}ACCESS_KEY_ID", f"{name}-key")
        monkeypatch.setenv(f"{prefix}SECRET_ACCESS_KEY", f"{name}-secret")
    monkeypatch.setattr("srdp.setup.padc_lake_switch.make_client", lambda settings: FakeClient(settings, buckets))

    main()

    assert buckets == {"old": {"dev/main/a": b"abc"}, "new": {"dev/main/a": b"abc"}}
