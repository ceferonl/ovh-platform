# SPDX-License-Identifier: MPL-2.0
import importlib
import json
import logging
import urllib.error
import urllib.request
from typing import Self

import dagster as dg
import pytest
from openlineage.client.event_v2 import InputDataset, Job, OutputDataset, Run, RunEvent, RunState
from pydantic import ValidationError

from etl.lineage import LINEAGE_SENSOR_NAME
from etl.openmetadata import (
    OPENMETADATA_SENSOR_NAME,
    BatchSummary,
    OpenMetadataError,
    OpenMetadataSettings,
    batch_body,
    change_password,
    check_batch_summary,
    ducklake_datasets_only,
    login,
    make_openmetadata_sensor,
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


@pytest.mark.parametrize(
    ("value", "status"),
    [
        (None, dg.DefaultSensorStatus.RUNNING),
        ("true", dg.DefaultSensorStatus.RUNNING),
        ("false", dg.DefaultSensorStatus.STOPPED),
    ],
)
def test_autostart_sets_default_status(
    monkeypatch: pytest.MonkeyPatch, value: str | None, status: dg.DefaultSensorStatus
) -> None:
    """The sensor runs by default, and OPENMETADATA_SENSOR_AUTOSTART=false starts it stopped."""
    monkeypatch.delenv("OPENMETADATA_SENSOR_AUTOSTART", raising=False)
    if value is not None:
        monkeypatch.setenv("OPENMETADATA_SENSOR_AUTOSTART", value)
    assert make_openmetadata_sensor(OpenMetadataSettings()).default_status == status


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
    body = batch_body(build_run_events(*materialized_run, namespace="ducklake"))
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


class _Response:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self._payload


def _capture(monkeypatch, payload: bytes = b"{}") -> list[urllib.request.Request]:
    sent: list[urllib.request.Request] = []

    def fake(request: urllib.request.Request, timeout: int) -> _Response:
        sent.append(request)
        return _Response(payload)

    monkeypatch.setattr("urllib.request.urlopen", fake)
    return sent


def test_login_sends_base64_password(monkeypatch):
    """OpenMetadata 2.1.2 decodes the login password from base64 (UserResource.loginUserWithPassword)."""
    sent = _capture(monkeypatch, b'{"accessToken": "tok"}')
    assert login(URL, "a@b.invalid", "secret") == "tok"
    assert json.loads(sent[0].data) == {"email": "a@b.invalid", "password": "c2VjcmV0"}


def test_change_password_sends_plain_fields(monkeypatch):
    """OpenMetadata 2.1.2 compares changePassword fields as plain text, so they are not base64."""
    sent = _capture(monkeypatch)
    change_password(URL, "tok", "old-pw", "new-pw")
    assert sent[0].get_method() == "PUT"
    assert sent[0].get_header("Authorization") == "Bearer tok"
    assert json.loads(sent[0].data) == {
        "username": "admin",
        "oldPassword": "old-pw",
        "newPassword": "new-pw",
        "confirmPassword": "new-pw",
        "requestType": "SELF",
    }


def test_change_password_accepts_plain_text(monkeypatch):
    """OpenMetadata answers changePassword with a plain text body, which is not JSON."""
    _capture(monkeypatch, b"Password Updated Successfully")
    change_password(URL, "tok", "old-pw", "new-pw")


def test_http_error_names_method_and_path(monkeypatch):
    """An HTTP error becomes OpenMetadataError with status, method and path."""

    def fail(request: urllib.request.Request, timeout: int) -> None:
        raise urllib.error.HTTPError(request.full_url, 400, "Bad", None, None)  # ty: ignore[invalid-argument-type]

    monkeypatch.setattr("urllib.request.urlopen", fail)
    with pytest.raises(OpenMetadataError, match="HTTP 400 from POST /api/v1/users/login") as info:
        login(URL, "a@b.invalid", "x")
    assert info.value.status == 400


def test_batch_summary_reads_response_fields():
    """The 2.1.2 OpenLineageResponse holds the three lists at top level, with object items."""
    summary = BatchSummary.model_validate(
        {
            "status": "partial_success",
            "failedEvents": [{"index": 0, "reason": "boom"}],
            "unresolvedDatasets": [{"namespace": "ns", "name": "t", "reason": "notFound"}],
            "unresolvedJobs": [{"namespace": "ns", "name": "j", "reason": "pipelineNotFound"}],
        }
    )
    assert (len(summary.failed_events), len(summary.unresolved_datasets), len(summary.unresolved_jobs)) == (1, 1, 1)
    with pytest.raises(OpenMetadataError, match=r"ns:t \(notFound\)"):
        check_batch_summary(summary)


def test_openmetadata_drops_ods_dataset():
    """An event of gold_ods keeps its ducklake inputs and loses the postgres output."""
    event = RunEvent(
        eventType=RunState.COMPLETE,
        eventTime="2026-12-23T10:00:00.000Z",
        run=Run(runId="0e726332-168d-5bb2-8760-1a8de09e8ade"),
        job=Job(namespace="srdp", name="gold_ods"),
        producer="https://example.invalid/producer",
        inputs=[InputDataset(namespace="ducklake", name="ducklake.gold.hr_employee")],
        outputs=[OutputDataset(namespace="postgres://postgres:5432", name="ods.public.hr_employee")],
    )

    (kept,) = ducklake_datasets_only([event], "ducklake")

    assert [o.namespace for o in kept.outputs] == []
    assert {i.namespace for i in kept.inputs} == {"ducklake"}
    assert len(event.outputs) == 1


@pytest.mark.filterwarnings("ignore:Parameter `repository_def`")
def test_openmetadata_keeps_iceberg_datasets(monkeypatch, materialized_chain_run):
    """With LAKE_FORMAT=iceberg the sensor pushes the inputs and outputs in namespace iceberg."""
    pushed: list[RunEvent] = []
    monkeypatch.setenv("LAKE_FORMAT", "iceberg")
    monkeypatch.setattr("etl.openmetadata.push_run_events", lambda _settings, events, _log: pushed.extend(events))
    run, instance, repository_def = materialized_chain_run
    record = instance.get_records_for_run(run.run_id, of_type=dg.DagsterEventType.RUN_SUCCESS).records[0]
    context = dg.build_run_status_sensor_context(
        sensor_name=OPENMETADATA_SENSOR_NAME,
        dagster_instance=instance,
        dagster_run=run,
        dagster_event=record.event_log_entry.dagster_event,
        repository_def=repository_def,
    )
    settings = OpenMetadataSettings(enabled=True, url=URL, admin_password="x")  # noqa: S106  # throwaway test value

    make_openmetadata_sensor(settings)(context)

    (event,) = [e for e in pushed if e.job.name == "child_asset"]
    assert [(i.namespace, i.name) for i in event.inputs or []] == [("iceberg", "ducklake.main.parent_asset")]
    assert [(o.namespace, o.name) for o in event.outputs or []] == [("iceberg", "ducklake.main.child_asset")]
