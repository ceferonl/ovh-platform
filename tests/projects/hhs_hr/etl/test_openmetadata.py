# SPDX-License-Identifier: MPL-2.0
import importlib
import logging

import dagster as dg
import pytest
from pydantic import ValidationError

from etl.lineage import LINEAGE_SENSOR_NAME
from etl.openmetadata import (
    OPENMETADATA_SENSOR_NAME,
    BatchSummary,
    OpenMetadataError,
    OpenMetadataSettings,
    batch_body,
    check_batch_summary,
    push_run_events,
)
from srdp.lineage.openlineage_bridge import build_run_events

URL = "http://openmetadata.invalid:8585"


def _load_defs() -> dg.Definitions:
    return importlib.reload(importlib.import_module("etl.definitions")).defs


def test_disabled_without_variables():
    """Without OPENMETADATA_* the settings load and are off."""
    assert OpenMetadataSettings().enabled is False


def test_enabled_needs_password(monkeypatch):
    """With OPENMETADATA_ENABLED=true an empty password fails and names the variable."""
    monkeypatch.setenv("OPENMETADATA_ENABLED", "true")
    monkeypatch.setenv("OPENMETADATA_URL", URL)
    monkeypatch.setenv("OPENMETADATA_ADMIN_PASSWORD", "")
    with pytest.raises(ValidationError, match="OPENMETADATA_ADMIN_PASSWORD"):
        OpenMetadataSettings()


def test_enabled_needs_url(monkeypatch):
    """With OPENMETADATA_ENABLED=true a missing URL fails and names the variable."""
    monkeypatch.setenv("OPENMETADATA_ENABLED", "true")
    monkeypatch.setenv("OPENMETADATA_ADMIN_PASSWORD", "synthetic")
    with pytest.raises(ValidationError, match="OPENMETADATA_URL"):
        OpenMetadataSettings()


def test_defs_lack_sensor_when_off(minimal_env):
    """AC1: the definitions hold no OpenMetadata sensor by default."""
    names = {s.name for s in _load_defs().sensors}
    assert OPENMETADATA_SENSOR_NAME not in names
    assert LINEAGE_SENSOR_NAME in names


def test_defs_hold_sensor_when_on(minimal_env, monkeypatch):
    """With OPENMETADATA_ENABLED=true both lineage sensors are in the definitions."""
    monkeypatch.setenv("OPENMETADATA_ENABLED", "true")
    monkeypatch.setenv("OPENMETADATA_URL", URL)
    monkeypatch.setenv("OPENMETADATA_ADMIN_PASSWORD", "synthetic")
    names = {s.name for s in _load_defs().sensors}
    assert {OPENMETADATA_SENSOR_NAME, LINEAGE_SENSOR_NAME} <= names


def test_failed_events_fail_the_tick():
    """Any failed event fails the tick."""
    with pytest.raises(OpenMetadataError, match="failed"):
        check_batch_summary(BatchSummary.model_validate({"failedEvents": [{"event": "x"}]}))


def test_unresolved_datasets_fail_the_tick():
    """The message names each unresolved dataset."""
    summary = BatchSummary.model_validate({"unresolvedDatasets": ["ducklake.silver.hr_person"]})
    with pytest.raises(OpenMetadataError, match=r"ducklake\.silver\.hr_person"):
        check_batch_summary(summary)


def test_unresolved_jobs_alone_pass():
    """OpenMetadata never makes pipelines, so unresolvedJobs is no failure."""
    check_batch_summary(BatchSummary.model_validate({"unresolvedJobs": ["srdp:gold/hr_contract"]}))


def test_batch_body_wraps_events(materialized_run):
    """The batch body is {"events": [...]} with one event per materialization, eventTime ending in Z."""
    body = batch_body(build_run_events(*materialized_run))
    assert isinstance(body, dict)
    assert set(body) == {"events"}
    assert isinstance(body["events"], list)
    assert len(body["events"]) == 1
    assert body["events"][0]["eventTime"].endswith("Z")


def test_push_skips_run_without_events(monkeypatch):
    """A run without materializations, such as a freshness-check run, sends nothing."""

    def refuse(*_args):
        message = "login called"
        raise AssertionError(message)

    monkeypatch.setattr("etl.openmetadata.login", refuse)
    settings = OpenMetadataSettings(enabled=True, url=URL, admin_password="x")  # noqa: S106  # throwaway test value
    push_run_events(settings, [], logging.getLogger("test"))
