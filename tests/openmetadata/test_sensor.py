# SPDX-License-Identifier: MPL-2.0
import logging

import dagster as dg
import pytest
from openlineage.client.event_v2 import InputDataset, Job, OutputDataset, Run, RunEvent, RunState

from srdp.lineage.openlineage_bridge import build_run_events
from srdp.openmetadata.client import OpenMetadataError, OpenMetadataSettings
from srdp.openmetadata.sensor import (
    OPENMETADATA_SENSOR_NAME,
    BatchSummary,
    batch_body,
    check_batch_summary,
    ducklake_datasets_only,
    make_openmetadata_sensor,
    push_run_events,
)

URL = "http://openmetadata.invalid:8585"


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
    assert make_openmetadata_sensor(OpenMetadataSettings(), "ducklake").default_status == status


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

    monkeypatch.setattr("srdp.openmetadata.sensor.login", refuse)
    settings = OpenMetadataSettings(enabled=True, url=URL, admin_password="x")  # noqa: S106  # throwaway test value
    push_run_events(settings, [], logging.getLogger("test"))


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
    """With namespace iceberg the sensor pushes the inputs and outputs in namespace iceberg."""
    pushed: list[RunEvent] = []
    monkeypatch.setattr(
        "srdp.openmetadata.sensor.push_run_events", lambda _settings, events, _log: pushed.extend(events)
    )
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

    make_openmetadata_sensor(settings, "iceberg")(context)

    (event,) = [e for e in pushed if e.job.name == "child_asset"]
    assert [(i.namespace, i.name) for i in event.inputs or []] == [("iceberg", "ducklake.main.parent_asset")]
    assert [(o.namespace, o.name) for o in event.outputs or []] == [("iceberg", "ducklake.main.child_asset")]
