# SPDX-License-Identifier: MPL-2.0
"""Chain job, its schedule, run-success sensor and run-failure sensor of a code location."""

from collections.abc import Sequence

import dagster as dg
from dagster._core.definitions.unresolved_asset_job_definition import UnresolvedAssetJobDefinition

CHAIN_JOB_NAME = "hr_chain_job"
CHAIN_SCHEDULE_NAME = "hr_chain_schedule"
EVERY_TEN_MINUTES = "*/10 * * * *"
TIMEZONE = "Europe/Amsterdam"
RUN_SUCCESS_SENSOR_NAME = "hr_run_success_sensor"
RUN_FAILURE_SENSOR_NAME = "hr_run_failure_sensor"
BACKGROUND_PRIORITY = "-1"
ACTIVE_RUN_STATUSES = [
    dg.DagsterRunStatus.QUEUED,
    dg.DagsterRunStatus.NOT_STARTED,
    dg.DagsterRunStatus.STARTING,
    dg.DagsterRunStatus.STARTED,
    dg.DagsterRunStatus.CANCELING,
]


def make_chain_job(freshness_checks: Sequence[dg.AssetChecksDefinition]) -> UnresolvedAssetJobDefinition:
    """Build the job that runs every asset and every asset check except the freshness checks.

    Args:
        freshness_checks: The checks that the freshness sensor runs.

    Returns:
        The chain job.
    """
    return dg.define_asset_job(
        CHAIN_JOB_NAME, selection=dg.AssetSelection.all() - dg.AssetSelection.checks(*freshness_checks)
    )


def make_chain_schedule(job: UnresolvedAssetJobDefinition) -> dg.ScheduleDefinition:
    """Build the running schedule of the chain job.

    Args:
        job: The chain job.

    Returns:
        The schedule.
    """

    @dg.schedule(
        name=CHAIN_SCHEDULE_NAME,
        job=job,
        cron_schedule=EVERY_TEN_MINUTES,
        execution_timezone=TIMEZONE,
        default_status=dg.DefaultScheduleStatus.RUNNING,
    )
    def hr_chain_schedule(context: dg.ScheduleEvaluationContext) -> dg.RunRequest | dg.SkipReason:
        """Request a chain run, or skip while a chain run is still active.

        Args:
            context: Schedule evaluation context.

        Returns:
            A background-priority run request, or a skip reason that names the active run.
        """
        active_runs = dg.RunsFilter(job_name=CHAIN_JOB_NAME, statuses=ACTIVE_RUN_STATUSES)
        active = context.instance.get_run_records(active_runs, limit=1)
        if active:
            return dg.SkipReason(f"Job {CHAIN_JOB_NAME} still has active run {active[0].dagster_run.run_id}")
        return dg.RunRequest(tags={"dagster/priority": BACKGROUND_PRIORITY})

    return hr_chain_schedule


@dg.run_status_sensor(
    name=RUN_SUCCESS_SENSOR_NAME,
    run_status=dg.DagsterRunStatus.SUCCESS,
    default_status=dg.DefaultSensorStatus.RUNNING,
)
def hr_run_success_sensor(context: dg.RunStatusSensorContext) -> None:
    """Log every successful run.

    Args:
        context: Run-status sensor context of the succeeded run.
    """
    context.log.info("Run %s of job %s succeeded", context.dagster_run.run_id, context.dagster_run.job_name)


@dg.run_failure_sensor(name=RUN_FAILURE_SENSOR_NAME, default_status=dg.DefaultSensorStatus.RUNNING)
def hr_run_failure_sensor(context: dg.RunFailureSensorContext) -> None:
    """Log every failed run.

    Args:
        context: Run-failure sensor context of the failed run.
    """
    context.log.error(
        "Run %s of job %s failed: %s",
        context.dagster_run.run_id,
        context.dagster_run.job_name,
        context.failure_event.message,
    )
