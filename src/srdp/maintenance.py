# SPDX-License-Identifier: MPL-2.0
"""Maintenance job of the lake, its schedule and its settings."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import dagster as dg
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.lake import LakeCatalog, no_maintenance_message
from srdp.orchestration.chain import ACTIVE_RUN_STATUSES, BACKGROUND_PRIORITY, TIMEZONE

MAINTENANCE_JOB_NAME = "lake_maintenance_job"
MAINTENANCE_SCHEDULE_NAME = "lake_maintenance_schedule"
FILE_GRACE = timedelta(days=2)
DAILY_AT_0430 = "30 4 * * *"
COMMIT_RETRY = dg.RetryPolicy(max_retries=2, delay=60)


class LakeMaintenanceSettings(BaseSettings):
    """Maintenance settings, set with ``LAKE_MAINTENANCE_*``. An empty variable counts as unset."""

    model_config = SettingsConfigDict(
        env_prefix="LAKE_MAINTENANCE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
    )

    retention_days: int = Field(default=7, ge=1)
    lock_timeout_seconds: int = Field(default=1800, ge=1)


class KeepVersions(BaseModel):
    """The newest ``versions`` versions of a table, which expiry keeps."""

    schema_name: str
    table: str
    versions: int = Field(ge=1)


def make_lake_maintenance_job(
    catalog: LakeCatalog, settings: LakeMaintenanceSettings, keep: Sequence[KeepVersions]
) -> dg.JobDefinition:
    """Build the job that merges files, expires snapshots and deletes files, one step after the other.

    Args:
        catalog: Catalog of the lake.
        settings: Retention and lock timeout.
        keep: Table versions that expiry keeps.

    Returns:
        The maintenance job.
    """
    lock_timeout = timedelta(seconds=settings.lock_timeout_seconds)

    @dg.op(out=dg.Out(dg.Nothing), retry_policy=COMMIT_RETRY)
    def merge_small_files(context: dg.OpExecutionContext) -> None:
        with catalog.connect(writer=True) as conn:
            context.add_output_metadata({"merged_files": catalog.merge_small_files(conn)})

    @dg.op(ins={"start": dg.In(dg.Nothing)}, out=dg.Out(dg.Nothing), retry_policy=COMMIT_RETRY)
    def expire_snapshots(context: dg.OpExecutionContext) -> None:
        older_than = datetime.now(UTC) - timedelta(days=settings.retention_days)
        with catalog.connect(writer=True) as conn:
            kept = {
                version.snapshot_id
                for item in keep
                for version in catalog.table_versions(conn, item.schema_name, item.table, item.versions)
            }
            context.add_output_metadata({"expired_snapshots": catalog.expire_snapshots(conn, older_than, kept)})

    @dg.op(ins={"start": dg.In(dg.Nothing)}, out=dg.Out(dg.Nothing))
    def delete_old_files(context: dg.OpExecutionContext) -> None:
        with catalog.connect(writer=True) as conn:
            deleted = catalog.delete_old_files(conn, datetime.now(UTC) - FILE_GRACE, lock_timeout)
            context.add_output_metadata({"deleted_files": deleted})

    @dg.op(ins={"start": dg.In(dg.Nothing)}, out=dg.Out(dg.Nothing))
    def delete_orphaned_files(context: dg.OpExecutionContext) -> None:
        with catalog.connect(writer=True) as conn:
            deleted = catalog.delete_orphaned_files(conn, datetime.now(UTC) - FILE_GRACE, lock_timeout)
            context.add_output_metadata({"deleted_files": deleted})

    @dg.job(name=MAINTENANCE_JOB_NAME)
    def lake_maintenance() -> None:
        delete_orphaned_files(start=delete_old_files(start=expire_snapshots(start=merge_small_files())))

    return lake_maintenance


def make_lake_maintenance_schedule(job: dg.JobDefinition, catalog: LakeCatalog) -> dg.ScheduleDefinition:
    """Build the daily schedule of the maintenance job, at 04:30 in Europe/Amsterdam.

    Args:
        job: The maintenance job.
        catalog: Catalog of the lake, which tells whether its format has maintenance.

    Returns:
        A running schedule. It requests a background-priority run, or skips while a run of ``job`` is active.
        On a format without maintenance it always skips.
    """

    @dg.schedule(
        name=MAINTENANCE_SCHEDULE_NAME,
        job=job,
        cron_schedule=DAILY_AT_0430,
        execution_timezone=TIMEZONE,
        default_status=dg.DefaultScheduleStatus.RUNNING,
    )
    def lake_maintenance_schedule(context: dg.ScheduleEvaluationContext) -> dg.RunRequest | dg.SkipReason:
        if not catalog.has_maintenance:
            return dg.SkipReason(no_maintenance_message(catalog.format))
        active_runs = dg.RunsFilter(job_name=job.name, statuses=ACTIVE_RUN_STATUSES)
        active = context.instance.get_run_records(active_runs, limit=1)
        if active:
            return dg.SkipReason(f"Job {job.name} still has active run {active[0].dagster_run.run_id}")
        return dg.RunRequest(tags={"dagster/priority": BACKGROUND_PRIORITY})

    return lake_maintenance_schedule
