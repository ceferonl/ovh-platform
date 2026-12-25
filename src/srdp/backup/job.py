# SPDX-License-Identifier: MPL-2.0
"""Copy a Postgres dump and the DuckLake data files to the backup bucket as one pair."""

import hashlib
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict

from srdp.backup.settings import BackupSettings
from srdp.backup.store import BackupError, ObjectStore
from srdp.io.lake import LakeCatalog

logger = logging.getLogger(__name__)

# The names that the `backup` and `dump` containers share in the work folder.
LOCKED = "locked"
STOP = "stop"
DUMP = "dump.pgdump"
DUMP_FAILED = "dump.failed"

COMPLETE_LINE = "-- PostgreSQL database cluster dump complete"
_TAIL_BYTES = 4096


class Manifest(BaseModel):
    """What one backup folder holds. A folder without a manifest is no backup."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1] = 1
    started_at: AwareDatetime
    finished_at: AwareDatetime
    data_path: str
    dump_name: str
    dump_sha256: str
    lake_objects: int
    lake_bytes: int


class BackupPlan(BaseModel):
    """What one backup run reads, writes and locks."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    catalog: LakeCatalog
    lake: ObjectStore
    backup: ObjectStore
    source_prefix: str
    target_prefix: str
    data_path: str
    settings: BackupSettings


def is_complete(tail: str) -> bool:
    """Return True when the end of a dump holds the closing line."""
    return COMPLETE_LINE in tail.splitlines()


def run_backup(plan: BackupPlan, now: Callable[[], datetime]) -> str:
    """Back up one dump and the data files under the file lock, and write the manifest last.

    The file ``stop`` is written in the work folder on every exit.

    Args:
        plan: The catalog, the stores and the settings of the run.
        now: Returns the current time, with a time zone.

    Returns:
        The key prefix of the backup folder, without a closing slash.

    Raises:
        BackupError: If the dump or a copy cannot be used.
        LakeLockedError: If the file lock stays held.
        psycopg2.OperationalError: If the session of the file lock is lost.
    """
    settings = plan.settings
    try:
        started_at = now()
        stamp = started_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        folder = f"{plan.target_prefix}{stamp}-{uuid4().hex[:8]}"
        dump_name = f"pg_dumpall-{stamp}.pgdump"
        with plan.catalog.file_lock(timedelta(seconds=settings.lock_timeout_seconds)):
            dump = _request_dump(settings)
            dump_sha256, dump_sizes = _upload_dump(plan, f"{folder}/dump/{dump_name}", dump)
            lake_sizes = _copy_lake(plan, f"{folder}/lake/")
        _check_sizes(plan.backup, f"{folder}/", dump_sizes | lake_sizes)
        manifest = Manifest(
            started_at=started_at,
            finished_at=now(),
            data_path=plan.data_path,
            dump_name=dump_name,
            dump_sha256=dump_sha256,
            lake_objects=len(lake_sizes),
            lake_bytes=sum(lake_sizes.values()),
        )
        manifest_file = settings.work_dir / "manifest.json"
        manifest_file.write_text(manifest.model_dump_json())
        _send(plan.backup, f"{folder}/manifest.json", manifest_file)
        logger.info(
            "Backup %s is complete: %s data files, %s bytes.", folder, manifest.lake_objects, manifest.lake_bytes
        )
        return folder
    finally:
        (settings.work_dir / STOP).touch()


def _request_dump(settings: BackupSettings) -> Path:
    """Write ``locked`` and wait for a complete dump from the ``dump`` container."""
    dump = settings.work_dir / DUMP
    failed = settings.work_dir / DUMP_FAILED
    dump.unlink(missing_ok=True)
    failed.unlink(missing_ok=True)
    (settings.work_dir / LOCKED).touch()
    deadline = time.monotonic() + settings.dump_timeout_seconds
    while not dump.exists():
        if failed.exists():
            msg = "the dump failed, see the log of the dump container"
            raise BackupError(msg)
        if time.monotonic() >= deadline:
            msg = f"no dump after {settings.dump_timeout_seconds} seconds"
            raise BackupError(msg)
        time.sleep(1)
    with dump.open("rb") as handle:
        handle.seek(max(0, dump.stat().st_size - _TAIL_BYTES))
        tail = handle.read().decode(errors="replace")
    if not is_complete(tail):
        msg = "the dump has no closing line"
        raise BackupError(msg)
    return dump


def _send(store: ObjectStore, key: str, source: Path) -> int:
    """Upload a temporary file, remove it and return its size."""
    size = source.stat().st_size
    store.upload(key, source)
    source.unlink()
    return size


def _upload_dump(plan: BackupPlan, key: str, dump: Path) -> tuple[str, dict[str, int]]:
    """Upload the dump and its checksum file, and return the SHA-256 and the sent sizes."""
    with dump.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    checksum = dump.with_name("dump.sha256")
    checksum.write_text(f"{digest}  {key.rsplit('/', 1)[-1]}\n")
    sizes = {key: _send(plan.backup, key, dump)}
    sizes[f"{key}.sha256"] = _send(plan.backup, f"{key}.sha256", checksum)
    return digest, sizes


def _copy_lake(plan: BackupPlan, target: str) -> dict[str, int]:
    """Copy the data files of one listing to ``target``, and return the sent sizes."""
    keys = sorted(plan.lake.sizes(plan.source_prefix))
    if not keys:
        msg = f"no data files under the prefix {plan.source_prefix!r} of the lake bucket"
        raise BackupError(msg)
    local = plan.settings.work_dir / "lake-object"
    sizes: dict[str, int] = {}
    for key in keys:
        plan.lake.download(key, local)
        copy = f"{target}{key.removeprefix(plan.source_prefix)}"
        sizes[copy] = _send(plan.backup, copy, local)
    return sizes


def _check_sizes(backup: ObjectStore, prefix: str, sent: dict[str, int]) -> None:
    """Compare the listing of the backup folder with the sent sizes."""
    stored = backup.sizes(prefix)
    wrong = sorted(key for key, size in sent.items() if stored.get(key) != size)
    if wrong:
        msg = f"{len(wrong)} objects are missing or have another size in the backup bucket, first {wrong[0]}"
        raise BackupError(msg)
