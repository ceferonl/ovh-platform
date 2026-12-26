# SPDX-License-Identifier: MPL-2.0
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import dagster as dg
import pytest
from dagster._core.remote_origin import InProcessCodeLocationOrigin, RemoteJobOrigin, RemoteRepositoryOrigin
from dagster._core.types.loadable_target_origin import LoadableTargetOrigin
from pydantic import ValidationError

from srdp.io.lake import LakeCatalog, LakeLockedError, TableVersion
from srdp.maintenance import (
    MAINTENANCE_JOB_NAME,
    MAINTENANCE_SCHEDULE_NAME,
    KeepVersions,
    LakeMaintenanceSettings,
    make_lake_maintenance_job,
    make_lake_maintenance_schedule,
)

OP_ORDER = ["merge_small_files", "expire_snapshots", "delete_old_files", "delete_orphaned_files"]


@pytest.fixture
def catalog() -> MagicMock:
    mock = MagicMock(spec=LakeCatalog, format="ducklake", has_maintenance=True)
    for name in OP_ORDER:
        getattr(mock, name).return_value = 0
    mock.table_versions.return_value = []
    return mock


def _remote_job_origin(job_name: str) -> RemoteJobOrigin:
    location = InProcessCodeLocationOrigin(LoadableTargetOrigin(module_name="etl.definitions"))
    return RemoteJobOrigin(RemoteRepositoryOrigin(location, "__repository__"), job_name)


def test_job_runs_each_step_in_order(catalog):
    """The job has four ops, and they call the catalog in the fixed order."""
    job = make_lake_maintenance_job(catalog, LakeMaintenanceSettings(), [])
    result = job.execute_in_process()
    assert {event.node_name for event in result.all_node_events if event.is_step_success} == set(OP_ORDER)
    assert [call[0] for call in catalog.method_calls if call[0] in OP_ORDER] == OP_ORDER
    assert [call.kwargs for call in catalog.connect.call_args_list] == [{"writer": True}] * len(OP_ORDER)


def test_expiry_uses_retention_and_keep(catalog):
    """Expiry gets now minus the retention, and the snapshot ids of the kept versions."""
    catalog.table_versions.return_value = [TableVersion(snapshot_id=7, snapshot_time=datetime.now(UTC))]
    keep = [KeepVersions(schema_name="platinum", table="fte_per_ou", versions=145)]
    make_lake_maintenance_job(catalog, LakeMaintenanceSettings(retention_days=3), keep).execute_in_process()
    _, schema, table, limit = catalog.table_versions.call_args.args
    assert (schema, table, limit) == ("platinum", "fte_per_ou", 145)
    _, older_than, kept = catalog.expire_snapshots.call_args.args
    assert set(kept) == {7}
    assert abs(datetime.now(UTC) - timedelta(days=3) - older_than) < timedelta(minutes=1)


@pytest.mark.parametrize("step", ["delete_old_files", "delete_orphaned_files"])
def test_file_steps_use_grace_and_timeout(catalog, step):
    """A file step gets now minus two days and the configured lock timeout."""
    settings = LakeMaintenanceSettings(lock_timeout_seconds=5)
    make_lake_maintenance_job(catalog, settings, []).execute_in_process()
    _, older_than, lock_timeout = getattr(catalog, step).call_args.args
    assert abs(datetime.now(UTC) - timedelta(days=2) - older_than) < timedelta(minutes=1)
    assert lock_timeout == timedelta(seconds=5)


def test_only_commit_steps_retry(catalog):
    """The steps that commit retry twice, and the file steps do not retry."""
    job = make_lake_maintenance_job(catalog, LakeMaintenanceSettings(), [])
    policies = {name: job.graph.node_named(name).definition.retry_policy for name in OP_ORDER}
    retry = dg.RetryPolicy(max_retries=2, delay=60)
    assert policies == dict(zip(OP_ORDER, [retry, retry, None, None], strict=True))


def test_locked_files_fail_the_run(catalog):
    """A held lock fails the run before the orphan step."""
    catalog.delete_old_files.side_effect = LakeLockedError("held")
    job = make_lake_maintenance_job(catalog, LakeMaintenanceSettings(), [])
    assert not job.execute_in_process(raise_on_error=False).success
    catalog.delete_orphaned_files.assert_not_called()


def test_schedule_skips_active_run(catalog):
    """The schedule requests a background run, and skips only while a maintenance run is active."""
    job = make_lake_maintenance_job(catalog, LakeMaintenanceSettings(), [])
    schedule = make_lake_maintenance_schedule(job, catalog)
    assert schedule.name == MAINTENANCE_SCHEDULE_NAME
    assert schedule.cron_schedule == "30 4 * * *"
    assert schedule.execution_timezone == "Europe/Amsterdam"
    assert schedule.default_status == dg.DefaultScheduleStatus.RUNNING

    with dg.instance_for_test() as instance:
        instance.create_run_for_job(
            job_def=dg.GraphDefinition(name="other_job", node_defs=job.graph.node_defs).to_job(),
            status=dg.DagsterRunStatus.STARTED,
            remote_job_origin=_remote_job_origin("other_job"),
        )
        idle = schedule(dg.build_schedule_context(instance=instance))
        run = instance.create_run_for_job(
            job_def=job,
            status=dg.DagsterRunStatus.STARTED,
            remote_job_origin=_remote_job_origin(MAINTENANCE_JOB_NAME),
        )
        busy = schedule(dg.build_schedule_context(instance=instance))

    assert isinstance(idle, dg.RunRequest)
    assert idle.tags["dagster/priority"] == "-1"
    assert isinstance(busy, dg.SkipReason)
    assert run.run_id in busy.skip_message


def test_schedule_skips_format_without_care(catalog):
    """On a format without maintenance the schedule skips, and says which format and where to read more."""
    catalog.format, catalog.has_maintenance = "iceberg", False
    job = make_lake_maintenance_job(catalog, LakeMaintenanceSettings(), [])
    with dg.instance_for_test() as instance:
        result = make_lake_maintenance_schedule(job, catalog)(dg.build_schedule_context(instance=instance))

    assert isinstance(result, dg.SkipReason)
    assert "iceberg" in result.skip_message
    assert "docs/04-architecture.md" in result.skip_message


@pytest.mark.parametrize(("value", "days"), [(None, 7), ("", 7), ("30", 30)])
def test_retention_from_env(monkeypatch, value, days):
    """An unset or empty variable gives 7 days."""
    monkeypatch.delenv("LAKE_MAINTENANCE_RETENTION_DAYS", raising=False)
    if value is not None:
        monkeypatch.setenv("LAKE_MAINTENANCE_RETENTION_DAYS", value)
    assert LakeMaintenanceSettings().retention_days == days


@pytest.mark.parametrize("value", ["0", "-1", "week"])
def test_bad_retention_is_refused(monkeypatch, value):
    """A retention below one day or without a number fails when the settings load."""
    monkeypatch.setenv("LAKE_MAINTENANCE_RETENTION_DAYS", value)
    with pytest.raises(ValidationError, match="retention_days"):
        LakeMaintenanceSettings()
