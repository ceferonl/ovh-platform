# SPDX-License-Identifier: MPL-2.0
import pytest
from pydantic import ValidationError

from etl.cdc import HR_CDC, cdc_settings


def test_hr_source_keeps_its_names():
    """Topics, consumer group, pipeline, tables and load order of the HR source stay as deployed."""
    assert HR_CDC.topic_name("employee") == "hr-cdc.public.employee"
    assert (HR_CDC.consumer_group, HR_CDC.pipeline_name, HR_CDC.table_prefix) == ("hr-cdc-bronze", "hr_cdc", "hr_cdc")
    assert list(HR_CDC.keys) == ["organisation_unit", "employee", "contract"]


def test_settings_ignore_bare_variables(monkeypatch):
    """A USERNAME of the shell never becomes the Kafka user."""
    for name in ("BOOTSTRAP_SERVERS", "USERNAME", "PASSWORD"):
        monkeypatch.setenv(name, "shell-value")
        monkeypatch.delenv(f"HR_CDC_{name}", raising=False)

    with pytest.raises(ValidationError):
        cdc_settings()


def test_settings_read_the_hr_variables(monkeypatch):
    """The HR_CDC_* variables give the broker and the user of the CDC reader."""
    monkeypatch.setenv("HR_CDC_BOOTSTRAP_SERVERS", "127.0.0.1:1")
    monkeypatch.setenv("HR_CDC_USERNAME", "cdc-reader")
    monkeypatch.setenv("HR_CDC_PASSWORD", "synthetic")
    monkeypatch.setenv("USERNAME", "shell-value")

    settings = cdc_settings()

    assert (settings.bootstrap_servers, settings.username) == ("127.0.0.1:1", "cdc-reader")
