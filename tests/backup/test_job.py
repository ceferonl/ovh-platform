# SPDX-License-Identifier: MPL-2.0
import hashlib
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import psycopg2
import pytest

from srdp.backup import job
from srdp.backup.job import BackupError, BackupPlan, Manifest, run_backup
from srdp.backup.settings import BackupSettings
from srdp.io.lake import LakeCatalog, LakeLockedError

DUMP = b"CREATE TABLE synthetic ();\n--\n-- PostgreSQL database cluster dump complete\n--\n\n"


def now() -> datetime:
    return datetime(2026, 12, 25, 2, 0, 5, tzinfo=UTC)


class MemoryStore:
    """An ObjectStore in memory that records each upload."""

    def __init__(self, events: list[str], objects: dict[str, bytes] | None = None) -> None:
        """Start with ``objects``, and record uploads in ``events``."""
        self.events = events
        self.objects = objects or {}

    def sizes(self, prefix: str) -> dict[str, int]:
        """Return the sizes under ``prefix``."""
        return {key: len(value) for key, value in self.objects.items() if key.startswith(prefix)}

    def download(self, key: str, target: Path) -> None:
        """Write an object to ``target``."""
        if key not in self.objects:
            raise BackupError(key)
        target.write_bytes(self.objects[key])

    def upload(self, key: str, source: Path) -> None:
        """Keep the file and record the key."""
        self.events.append(key)
        self.objects[key] = source.read_bytes()


class DumpContainer:
    """The `dump` container, which acts when the job sleeps and `locked` exists."""

    def __init__(self, work: Path) -> None:
        """Write a complete dump into ``work`` by default."""
        self.work = work
        self.content: bytes | None = DUMP
        self.failed = False

    def act(self, _seconds: float) -> None:
        """Write the dump or the failure file."""
        if not (self.work / "locked").exists():
            return
        if self.failed:
            (self.work / "dump.failed").touch()
        elif self.content is not None:
            (self.work / "dump.pgdump").write_bytes(self.content)


@pytest.fixture
def events() -> list[str]:
    return []


@pytest.fixture
def work(tmp_path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def dumper(work, monkeypatch) -> DumpContainer:
    container = DumpContainer(work)
    monkeypatch.setattr(job.time, "sleep", container.act)
    return container


@pytest.fixture
def plan(events, work, dumper) -> BackupPlan:
    @contextmanager
    def file_lock(_timeout):
        assert not (work / "locked").exists()
        events.append("lock")
        yield
        events.append("unlock")

    catalog = MagicMock(spec=LakeCatalog)
    catalog.file_lock.side_effect = file_lock
    lake = MemoryStore([], {"ducklake/a.parquet": b"aaa", "ducklake/hr/b.parquet": b"bbbbb", "other/c": b"c"})
    return BackupPlan(
        catalog=catalog,
        lake=lake,
        backup=MemoryStore(events),
        source_prefix="ducklake/",
        target_prefix="nightly/",
        data_path="s3://lake/ducklake/",
        settings=BackupSettings(work_dir=work, dump_timeout_seconds=1),
    )


def manifests(plan: BackupPlan) -> list[str]:
    return [key for key in plan.backup.objects if key.endswith("manifest.json")]


def test_order_is_dump_then_lake_then_manifest(plan, events):
    """Every copy falls inside the lock and the manifest comes after it."""
    folder = run_backup(plan, now)
    names = [event.removeprefix(f"{folder}/") for event in events]
    assert names[0] == "lock"
    assert names[1].startswith("dump/")
    assert names[2] == f"{names[1]}.sha256"
    assert names[3:5] == ["lake/a.parquet", "lake/hr/b.parquet"]
    assert names[5:] == ["unlock", "manifest.json"]


def test_pair_and_manifest_describe_the_run(plan, work):
    """The folder holds the dump, its checksum and a manifest, and no temporary file stays."""
    folder = run_backup(plan, now)
    stamp, suffix = folder.removeprefix("nightly/").split("-")
    assert (stamp, len(suffix)) == ("20261225T020005Z", 8)
    name = "pg_dumpall-20261225T020005Z.pgdump"
    digest = hashlib.sha256(DUMP).hexdigest()
    stored = plan.backup.objects
    assert stored[f"{folder}/dump/{name}"] == DUMP
    assert stored[f"{folder}/dump/{name}.sha256"] == f"{digest}  {name}\n".encode()
    assert stored[f"{folder}/lake/hr/b.parquet"] == b"bbbbb"
    assert Manifest.model_validate_json(stored[f"{folder}/manifest.json"]) == Manifest(
        started_at=now(),
        finished_at=now(),
        data_path="s3://lake/ducklake/",
        dump_name=name,
        dump_sha256=digest,
        lake_objects=2,
        lake_bytes=8,
    )
    assert sorted(path.name for path in work.iterdir()) == ["locked", "stop"]


def test_dump_starts_after_the_lock(plan, work, events, dumper, monkeypatch):
    """The file `locked` exists when the dump container looks, and `stop` exists at the end."""
    seen: list[list[str]] = []

    def act(seconds: float) -> None:
        seen.append([*events, *(path.name for path in work.iterdir())])
        dumper.act(seconds)

    monkeypatch.setattr(job.time, "sleep", act)
    run_backup(plan, now)
    assert seen[0] == ["lock", "locked"]
    assert (work / "stop").exists()


def test_old_dump_is_not_uploaded(plan, work):
    """A dump that is in the work folder before the lock does not end up in the pair."""
    (work / "dump.pgdump").write_bytes(b"old\n-- PostgreSQL database cluster dump complete\n")
    folder = run_backup(plan, now)
    assert plan.backup.objects[f"{folder}/dump/pg_dumpall-20261225T020005Z.pgdump"] == DUMP


def test_file_added_during_copy_is_no_error(plan, monkeypatch):
    """A data file that appears after the listing does not fail the backup and is not in the manifest."""
    download = plan.lake.download

    def download_and_add(key: str, target: Path) -> None:
        plan.lake.objects["ducklake/new.parquet"] = b"new"
        download(key, target)

    monkeypatch.setattr(plan.lake, "download", download_and_add)
    folder = run_backup(plan, now)
    assert Manifest.model_validate_json(plan.backup.objects[f"{folder}/manifest.json"]).lake_objects == 2


def test_vanished_file_fails(plan, work, monkeypatch):
    """A listed data file that is gone raises BackupError and leaves no manifest."""
    monkeypatch.setattr(plan.lake, "sizes", lambda _prefix: {"ducklake/gone.parquet": 1})
    with pytest.raises(BackupError, match="gone"):
        run_backup(plan, now)
    assert manifests(plan) == []
    assert (work / "stop").exists()


@pytest.mark.parametrize(("damage", "message"), [("failed", "failed"), ("cut", "closing line"), ("timeout", "no dump")])
def test_bad_dump_fails_without_manifest(plan, work, dumper, damage, message):
    """A failed, cut or missing dump raises BackupError, uploads nothing and writes `stop`."""
    dumper.failed = damage == "failed"
    dumper.content = {"failed": None, "cut": DUMP[:20], "timeout": None}[damage]
    with pytest.raises(BackupError, match=message):
        run_backup(plan, now)
    assert plan.backup.objects == {}
    assert (work / "stop").exists()


def test_held_lock_writes_stop(plan, work):
    """A lock that another session holds gives no upload and writes `stop`, without `locked`."""
    plan.catalog.file_lock.side_effect = LakeLockedError("held")
    with pytest.raises(LakeLockedError):
        run_backup(plan, now)
    assert [path.name for path in work.iterdir()] == ["stop"]
    assert plan.backup.objects == {}


def test_lost_lock_leaves_no_manifest(plan, work):
    """An error at the end of the lock block leaves the folder without a manifest."""

    @contextmanager
    def lost_lock(_timeout):
        yield
        msg = "session lost"
        raise psycopg2.OperationalError(msg)

    plan.catalog.file_lock.side_effect = lost_lock
    with pytest.raises(psycopg2.OperationalError):
        run_backup(plan, now)
    assert plan.backup.objects
    assert manifests(plan) == []
    assert (work / "stop").exists()


def test_wrong_size_in_bucket_fails(plan, monkeypatch):
    """A copy with another size in the listing of the backup bucket raises BackupError."""
    sizes = plan.backup.sizes
    monkeypatch.setattr(plan.backup, "sizes", lambda prefix: {key: size - 1 for key, size in sizes(prefix).items()})
    with pytest.raises(BackupError, match="size"):
        run_backup(plan, now)
    assert manifests(plan) == []


def test_empty_lake_fails(plan):
    """No object under the source prefix raises BackupError."""
    del plan.lake.objects["ducklake/a.parquet"], plan.lake.objects["ducklake/hr/b.parquet"]
    with pytest.raises(BackupError, match="ducklake/"):
        run_backup(plan, now)
    assert manifests(plan) == []


def test_two_runs_have_their_own_folder(plan, work):
    """Two runs with the same clock give two folders."""
    first = run_backup(plan, now)
    (work / "locked").unlink()
    assert run_backup(plan, now) != first
