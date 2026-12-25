# SPDX-License-Identifier: MPL-2.0
import logging
import os
from unittest.mock import MagicMock

import pytest

from srdp.backup import __main__ as entry
from srdp.backup.settings import BackupSettings
from srdp.io.lake import LakeCatalog


@pytest.fixture(autouse=True)
def _clean_backup_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("BACKUP_"):
            monkeypatch.delenv(name)


@pytest.mark.parametrize(("prefix", "expected"), [("", ""), ("/", ""), ("nightly", "nightly/"), ("/a/b/", "a/b/")])
def test_plan_has_normal_prefixes(monkeypatch, prefix, expected):
    """Both bucket prefixes are empty or end in one slash, and the data path is that of the lake."""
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
