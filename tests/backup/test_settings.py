# SPDX-License-Identifier: MPL-2.0
import pytest
from pydantic import ValidationError

from srdp.backup.settings import BackupBucketSettings, BackupSettings
from srdp.io.storage import S3StorageSettings


def set_bucket(monkeypatch, prefix: str, bucket: str, key_id: str = "key", secret: str = "synthetic") -> None:  # noqa: S107
    values = {
        "BUCKET": bucket,
        "ENDPOINT": "garage:3900",
        "URL_STYLE": "path",
        "REGION": "garage",
        "KEY_ID": key_id,
        "SECRET": secret,
    }
    for name, value in values.items():
        monkeypatch.setenv(f"{prefix}{name}", value)


@pytest.mark.parametrize("field", ["key_id", "secret"])
def test_placeholder_key_is_refused(monkeypatch, field):
    """A `CHANGE_ME_` key id or secret names the Secret to fill and not the value."""
    set_bucket(monkeypatch, "BACKUP_S3_", "backup", **{field: "CHANGE_ME_value"})
    with pytest.raises(ValidationError) as error:
        BackupBucketSettings()
    assert "fill Secret srdp-backup-s3-writer" in str(error.value)
    assert "CHANGE_ME_value" not in str(error.value)


def test_backup_and_lake_read_own_variables(monkeypatch):
    """`BACKUP_S3_BUCKET` and `DUCKLAKE_S3_BUCKET` fill different settings."""
    set_bucket(monkeypatch, "BACKUP_S3_", "backup")
    set_bucket(monkeypatch, "DUCKLAKE_S3_", "lake")
    assert BackupBucketSettings().bucket == "backup"
    assert S3StorageSettings().bucket == "lake"


def test_job_settings_read_backup_variables(monkeypatch, tmp_path):
    """`BACKUP_*` variables set the work folder and the timeouts, and 0 is refused."""
    monkeypatch.setenv("BACKUP_WORK_DIR", str(tmp_path))
    monkeypatch.setenv("BACKUP_DUMP_TIMEOUT_SECONDS", "5")
    settings = BackupSettings()
    assert (settings.work_dir, settings.dump_timeout_seconds, settings.lock_timeout_seconds) == (tmp_path, 5, 1800)
    monkeypatch.setenv("BACKUP_LOCK_TIMEOUT_SECONDS", "0")
    with pytest.raises(ValidationError):
        BackupSettings()
