# SPDX-License-Identifier: MPL-2.0
"""Settings of the backup job."""

from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.storage import S3StorageSettings

_PLACEHOLDER = "CHANGE_ME_"


class BackupBucketSettings(S3StorageSettings):
    """The bucket that holds the backups, set with ``BACKUP_S3_*``. A ``CHANGE_ME_`` key is refused."""

    model_config = SettingsConfigDict(env_prefix="BACKUP_S3_")

    @model_validator(mode="after")
    def _refuse_placeholder_key(self) -> "BackupBucketSettings":
        if any(value.startswith(_PLACEHOLDER) for value in (self.key_id, self.secret.get_secret_value())):
            msg = "fill Secret srdp-backup-s3-writer"
            raise ValueError(msg)
        return self


class BackupSettings(BaseSettings):
    """Work folder and time limits of the backup job, set with ``BACKUP_*``."""

    model_config = SettingsConfigDict(
        env_prefix="BACKUP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
    )

    work_dir: Path = Path("/work")
    lock_timeout_seconds: int = Field(default=1800, ge=1)
    dump_timeout_seconds: int = Field(default=1800, ge=1)
