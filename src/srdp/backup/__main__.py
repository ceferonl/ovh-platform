# SPDX-License-Identifier: MPL-2.0
"""CLI entry point: ``python -m srdp.backup`` makes one backup and exits."""

import contextlib
import logging
import sys
from datetime import UTC, datetime

from pydantic import ValidationError

from srdp.backup.job import STOP, BackupPlan, run_backup
from srdp.backup.settings import BackupBucketSettings, BackupSettings
from srdp.backup.store import BackupError, open_store
from srdp.io.lake import LakeSettings, get_lake_catalog
from srdp.io.storage import S3StorageBackend, S3StorageSettings

logger = logging.getLogger(__name__)


def _folder_prefix(prefix: str) -> str:
    """Return ``prefix`` as ``""`` or ``"<path>/"``."""
    path = prefix.strip("/")
    return f"{path}/" if path else ""


def build_plan(settings: BackupSettings) -> BackupPlan:
    """Build the plan from ``BACKUP_S3_*``, ``DUCKLAKE_S3_*`` and the lake settings.

    Raises:
        BackupError: If the table format of the lake is not DuckLake.
        pydantic.ValidationError: If a setting is missing or wrong.
    """
    lake_settings = LakeSettings()
    if lake_settings.format != "ducklake":
        msg = f"the backup needs LAKE_FORMAT=ducklake, not {lake_settings.format}"
        raise BackupError(msg)
    bucket = BackupBucketSettings()
    lake = S3StorageSettings()
    return BackupPlan(
        catalog=get_lake_catalog(lake_settings),
        lake=open_store(lake),
        backup=open_store(bucket),
        source_prefix=_folder_prefix(lake.prefix),
        target_prefix=_folder_prefix(bucket.prefix),
        data_path=S3StorageBackend(lake).get_base_path(),
        settings=settings,
    )


def main() -> None:
    """Make one backup. A failure gives exit code 1 and the file ``stop`` in the work folder."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    work_dir = BackupSettings.model_fields["work_dir"].default
    try:
        settings = BackupSettings()
        work_dir = settings.work_dir
        run_backup(build_plan(settings), lambda: datetime.now(UTC))
    except ValidationError as exc:
        # Pydantic's default message echoes the raw input, which can hold a key.
        for error in exc.errors(include_input=False, include_url=False):
            location = ".".join(str(part) for part in error["loc"]) or "settings"
            logger.error("Invalid backup config (%s): %s", location, error["msg"])  # noqa: TRY400 -- no traceback with keys
        sys.exit(1)
    finally:
        # The `dump` container waits for this file, also when no run started.
        with contextlib.suppress(OSError):
            (work_dir / STOP).touch()


if __name__ == "__main__":
    main()
