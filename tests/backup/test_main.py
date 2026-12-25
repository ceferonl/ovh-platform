# SPDX-License-Identifier: MPL-2.0
import logging
import os
import subprocess
import sys
from unittest.mock import MagicMock

import pytest

from srdp.backup import __main__ as entry
from srdp.backup.settings import BackupSettings
from srdp.io.lake import LakeCatalog

# Runs the module like the CronJob does, with a backup that fails.
FAILING_RUN = """
import runpy

from srdp.backup import job


def fail(plan, now):
    raise job.BackupError("synthetic failure")


job.run_backup = fail
runpy.run_module("srdp.backup", run_name="__main__")
"""


@pytest.fixture(autouse=True)
def _clean_backup_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("BACKUP_"):
            monkeypatch.delenv(name)


def set_buckets(monkeypatch, prefix: str) -> None:
    """Set the variables of the backup bucket and of the data bucket."""
    for start, bucket in (("BACKUP_S3_", "backup"), ("DUCKLAKE_S3_", "lake")):
        values = {
            "BUCKET": bucket,
            "PREFIX": prefix,
            "ENDPOINT": "garage:3900",
            "URL_STYLE": "path",
            "REGION": "garage",
            "KEY_ID": "key",
            "SECRET": "synthetic",
        }
        for name, value in values.items():
            monkeypatch.setenv(f"{start}{name}", value)


@pytest.mark.parametrize(("prefix", "expected"), [("", ""), ("/", ""), ("nightly", "nightly/"), ("/a/b/", "a/b/")])
def test_plan_has_normal_prefixes(monkeypatch, prefix, expected):
    """Both bucket prefixes are empty or end in one slash, and the data path is that of the lake."""
    set_buckets(monkeypatch, prefix)
    monkeypatch.setattr(entry, "get_lake_catalog", lambda _settings: MagicMock(spec=LakeCatalog))
    plan = entry.build_plan(BackupSettings())
    assert (plan.source_prefix, plan.target_prefix) == (expected, expected)
    assert plan.data_path == f"s3://lake/{expected}"


def test_bad_config_exits_and_stops(monkeypatch, tmp_path, caplog):
    """Missing settings give exit code 1, one message per setting and the file `stop`."""
    monkeypatch.setenv("BACKUP_WORK_DIR", str(tmp_path))
    monkeypatch.setattr(logging, "basicConfig", lambda **_: None)
    with pytest.raises(SystemExit) as error:
        entry.main()
    assert error.value.code == 1
    assert "Invalid backup config (bucket)" in caplog.text
    assert (tmp_path / "stop").exists()


def test_failed_backup_gives_exit_code_1(monkeypatch, tmp_path):
    """A BackupError from the run ends the process with exit code 1, its message and the file `stop`."""
    set_buckets(monkeypatch, "")
    monkeypatch.setenv("BACKUP_WORK_DIR", str(tmp_path))
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "synthetic")
    result = subprocess.run([sys.executable, "-c", FAILING_RUN], capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 1, result.stderr
    assert "BackupError: synthetic failure" in result.stderr
    assert (tmp_path / "stop").exists()


def test_iceberg_lake_is_refused(monkeypatch, tmp_path):
    """With `LAKE_FORMAT=iceberg` the job ends with exit code 1 before the lock, also without `DUCKLAKE_*`."""
    monkeypatch.setenv("BACKUP_WORK_DIR", str(tmp_path))
    monkeypatch.setenv("LAKE_FORMAT", "iceberg")
    result = subprocess.run([sys.executable, "-m", "srdp.backup"], capture_output=True, text=True, check=False)
    assert result.returncode == 1, result.stderr
    assert "BackupError: the backup needs LAKE_FORMAT=ducklake, not iceberg" in result.stderr
    assert {path.name for path in tmp_path.iterdir()} == {"stop"}
