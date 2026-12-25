"""Tests for the copy and the emptying of the lake bucket."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from srdp.setup.padc_lake import (
    DELETE_BATCH,
    DeleteRequest,
    DeleteResponse,
    LakeSettings,
    Page,
    S3Bucket,
    archive,
    empty,
    make_client,
    read_settings,
)

PAGE_SIZE = 1000


@dataclass
class FakeBucket:
    """In-memory bucket that records every download."""

    objects: dict[str, bytes] = field(default_factory=dict)
    stuck: set[str] = field(default_factory=set)
    downloads: list[str] = field(default_factory=list)

    def keys(self) -> list[str]:
        """Return the sorted keys."""
        return sorted(self.objects)

    def download(self, key: str, target: Path) -> None:
        """Record the download and write the content."""
        self.downloads.append(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.objects[key])

    def delete(self, keys: list[str]) -> list[str]:
        """Remove the keys that are not stuck and return the stuck ones."""
        failed = [key for key in keys if key in self.stuck]
        for key in keys:
            if key not in self.stuck:
                self.objects.pop(key, None)
        return failed


class FakePaginator:
    """Paginator double that serves pages of at most 1000 keys."""

    def __init__(self, keys: list[str]) -> None:
        """Store the keys to serve."""
        self.keys = keys
        self.pages_served = 0

    def paginate(self, *, Bucket: str) -> Iterator[Page]:  # noqa: N803
        """Yield one page per 1000 keys."""
        assert Bucket == "lake"
        for start in range(0, max(len(self.keys), 1), PAGE_SIZE):
            self.pages_served += 1
            yield {"Contents": [{"Key": key} for key in self.keys[start : start + PAGE_SIZE]]}


class FakeS3Client:
    """Client double that pages the keys and logs every delete batch."""

    def __init__(self, keys: list[str]) -> None:
        """Store the keys of the bucket."""
        self.keys = list(keys)
        self.paginator = FakePaginator(self.keys)
        self.batches: list[list[str]] = []

    def get_paginator(self, operation_name: str) -> FakePaginator:
        """Return a paginator over the current keys."""
        assert operation_name == "list_objects_v2"
        self.paginator = FakePaginator(self.keys)
        return self.paginator

    def download_file(self, Bucket: str, Key: str, Filename: str) -> None:  # noqa: N803
        """Write the key as the file content."""
        assert Bucket == "lake"
        Path(Filename).write_bytes(Key.encode())

    def delete_objects(self, *, Bucket: str, Delete: DeleteRequest) -> DeleteResponse:  # noqa: N803
        """Log the batch and remove its keys."""
        assert Bucket == "lake"
        batch = [entry["Key"] for entry in Delete["Objects"]]
        self.batches.append(batch)
        self.keys = [key for key in self.keys if key not in batch]
        return {}


def test_archive_copies_every_key(tmp_path: Path) -> None:
    """Each key lands under the root at its own path; the count is the file count."""
    bucket = FakeBucket({"a/b.parquet": b"one", "c.txt": b"two"})
    root = tmp_path / "lake"

    count = archive(bucket, root)

    assert count == 2
    assert (root / "a" / "b.parquet").read_bytes() == b"one"
    assert (root / "c.txt").read_bytes() == b"two"


def test_archive_needs_new_root(tmp_path: Path) -> None:
    """An existing root stops the copy before any download."""
    bucket = FakeBucket({"a": b"one"})

    with pytest.raises(FileExistsError):
        archive(bucket, tmp_path)

    assert bucket.downloads == []


@pytest.mark.parametrize("key", ["../escape", "/abs/path", "a/../../b", ""])
def test_archive_refuses_unsafe_key(tmp_path: Path, key: str) -> None:
    """A key outside the root stops the copy before the first download."""
    bucket = FakeBucket({"fine.txt": b"x", key: b"y"})

    with pytest.raises(ValueError, match="key"):
        archive(bucket, tmp_path / "lake")

    assert bucket.downloads == []
    assert not (tmp_path / "escape").exists()


@pytest.mark.parametrize("key", ["a/../b", "./a/b", "a/./b", "a//b", "a/.."])
def test_archive_refuses_dot_part(tmp_path: Path, key: str) -> None:
    """A key with an empty, . or .. part stops the copy before the first download."""
    bucket = FakeBucket({"fine.txt": b"x", key: b"y"})

    with pytest.raises(ValueError, match="key"):
        archive(bucket, tmp_path / "lake")

    assert bucket.downloads == []
    assert not (tmp_path / "lake").exists()


@pytest.mark.parametrize("keys", [{"a", "a/"}, {"a", "a/b"}, {"x/a", "x/a/b/c"}])
def test_archive_refuses_path_collision(tmp_path: Path, keys: set[str]) -> None:
    """Keys that share a path or need a file as directory stop the copy before the first download."""
    bucket = FakeBucket(dict.fromkeys(keys, b"x") | {"fine.txt": b"x"})

    with pytest.raises(ValueError, match="key"):
        archive(bucket, tmp_path / "lake")

    assert bucket.downloads == []
    assert not (tmp_path / "lake").exists()


def test_archive_folder_key_makes_dir(tmp_path: Path) -> None:
    """A key that ends in / gives a directory and no file."""
    bucket = FakeBucket({"empty-dir/": b""})
    root = tmp_path / "lake"

    count = archive(bucket, root)

    assert (root / "empty-dir").is_dir()
    assert bucket.downloads == []
    assert count == 0


def test_empty_deletes_every_key() -> None:
    """After empty, the bucket has no key, and the count matches."""
    bucket = FakeBucket({"a": b"1", "b/c": b"2"})

    assert empty(bucket) == 2
    assert bucket.keys() == []


def test_empty_reports_failed_keys() -> None:
    """A key that does not go away raises RuntimeError that names it."""
    bucket = FakeBucket({"a": b"1", "stays": b"2"}, stuck={"stays"})

    with pytest.raises(RuntimeError, match="stays"):
        empty(bucket)


def test_empty_of_empty_bucket() -> None:
    """A second empty succeeds with 0."""
    bucket = FakeBucket({"a": b"1"})
    empty(bucket)

    assert empty(bucket) == 0


def test_s3_bucket_pages_and_batches() -> None:
    """2500 keys come from three pages and go in batches of at most 1000."""
    client = FakeS3Client([f"k/{index:05d}" for index in range(2500)])
    bucket = S3Bucket(client, "lake")

    assert len(bucket.keys()) == 2500
    assert client.paginator.pages_served == 3

    assert empty(bucket) == 2500
    assert [len(batch) for batch in client.batches] == [DELETE_BATCH, DELETE_BATCH, 500]
    assert client.keys == []


def test_make_client_limits_attempts() -> None:
    """A value for attempts is the total number of attempts of each request."""
    configs: list[dict[str, object]] = []

    def fake_config(**kwargs: object) -> None:
        configs.append(kwargs)

    module = SimpleNamespace(Config=fake_config, client=lambda _service, **_settings: None)

    def fake_import(_name: str) -> ModuleType:
        # The fake module is a SimpleNamespace object, not a ModuleType.
        return module  # ty: ignore[invalid-return-type]

    make_client(LakeSettings("lake", "https://s3.example.test", "gra", "id", "secret"), fake_import, attempts=1)

    assert configs == [
        {
            "request_checksum_calculation": "when_required",
            "response_checksum_validation": "when_required",
            "retries": {"total_max_attempts": 1},
        }
    ]


def test_make_client_sets_checksum_when_required() -> None:
    """The client gets the endpoint, the keys and a Config with both checksum options on when_required."""
    calls: dict[str, dict[str, object]] = {}

    def fake_config(**kwargs: object) -> str:
        calls["config"] = kwargs
        return "config-object"

    def fake_client(service: str, **kwargs: object) -> str:
        calls["client"] = {"service": service, **kwargs}
        return "client-object"

    modules = {
        "boto3": SimpleNamespace(client=fake_client),
        "botocore.config": SimpleNamespace(Config=fake_config),
    }

    def fake_import(name: str) -> ModuleType:
        # The fake modules are SimpleNamespace objects, not ModuleType.
        return modules[name]  # ty: ignore[invalid-return-type]

    settings = LakeSettings("lake", "https://s3.example.test", "gra", "id-value", "secret-value")

    assert make_client(settings, fake_import) == "client-object"
    assert calls["config"] == {
        "request_checksum_calculation": "when_required",
        "response_checksum_validation": "when_required",
    }
    assert calls["client"] == {
        "service": "s3",
        "endpoint_url": "https://s3.example.test",
        "region_name": "gra",
        "aws_access_key_id": "id-value",
        "aws_secret_access_key": "secret-value",
        "config": "config-object",
    }


def test_read_settings_names_missing() -> None:
    """A missing variable raises KeyError with its name and no value."""
    with pytest.raises(KeyError, match="PADC_LAKE_SECRET_ACCESS_KEY") as err:
        read_settings({"PADC_LAKE_ACCESS_KEY_ID": "id-value"})
    assert "id-value" not in str(err.value)
