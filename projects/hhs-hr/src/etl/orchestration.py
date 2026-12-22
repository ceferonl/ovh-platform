# SPDX-License-Identifier: MPL-2.0
"""Chain job, CDC job, their schedules, run-success sensor and run-failure sensor of the hhs-hr code location."""

import dagster as dg

from etl.cdc import CDC_GROUP
from etl.freshness import FRESHNESS_CHECKS

CHAIN_JOB_NAME = "hhs_hr_chain_job"
CHAIN_SCHEDULE_NAME = "hhs_hr_chain_schedule"
CDC_JOB_NAME = "hhs_hr_cdc_job"
CDC_SCHEDULE_NAME = "hhs_hr_cdc_schedule"
EVERY_TEN_MINUTES = "*/10 * * * *"
TIMEZONE = "Europe/Amsterdam"
RUN_SUCCESS_SENSOR_NAME = "hhs_hr_run_success_sensor"
RUN_FAILURE_SENSOR_NAME = "hhs_hr_run_failure_sensor"
BACKGROUND_PRIORITY = "-1"
ACTIVE_RUN_STATUSES = [
    dg.DagsterRunStatus.QUEUED,
    dg.DagsterRunStatus.NOT_STARTED,
    dg.DagsterRunStatus.STARTING,
    dg.DagsterRunStatus.STARTED,
    dg.DagsterRunStatus.CANCELING,
]

hhs_hr_chain_job = dg.define_asset_job(
    CHAIN_JOB_NAME,
    selection=dg.AssetSelection.all()
    - dg.AssetSelection.checks(*FRESHNESS_CHECKS)
    - dg.AssetSelection.groups(CDC_GROUP),
)
hhs_hr_cdc_job = dg.define_asset_job(CDC_JOB_NAME, selection=dg.AssetSelection.groups(CDC_GROUP))


def _request_unless_active(context: dg.ScheduleEvaluationContext, job_name: str) -> dg.RunRequest | dg.SkipReason:
    """Request a background-priority run, or skip while a run of ``job_name`` is still active."""
    active = context.instance.get_run_records(dg.RunsFilter(job_name=job_name, statuses=ACTIVE_RUN_STATUSES), limit=1)
    if active:
        return dg.SkipReason(f"Job {job_name} still has active run {active[0].dagster_run.run_id}")
    return dg.RunRequest(tags={"dagster/priority": BACKGROUND_PRIORITY})


@dg.schedule(
    name=CHAIN_SCHEDULE_NAME,
    job=hhs_hr_chain_job,
    cron_schedule=EVERY_TEN_MINUTES,
    execution_timezone=TIMEZONE,
    default_status=dg.DefaultScheduleStatus.RUNNING,
)
def hhs_hr_chain_schedule(context: dg.ScheduleEvaluationContext) -> dg.RunRequest | dg.SkipReason:
    """Request a chain run, or skip while a chain run is still active.

    Args:
        context: Schedule evaluation context.

    Returns:
        A background-priority run request, or a skip reason that names the active run.
    """
    return _request_unless_active(context, CHAIN_JOB_NAME)


@dg.schedule(
    name=CDC_SCHEDULE_NAME,
    job=hhs_hr_cdc_job,
    cron_schedule=EVERY_TEN_MINUTES,
    execution_timezone=TIMEZONE,
    default_status=dg.DefaultScheduleStatus.RUNNING,
)
def hhs_hr_cdc_schedule(context: dg.ScheduleEvaluationContext) -> dg.RunRequest | dg.SkipReason:
    """Request a CDC run, or skip while a CDC run is still active.

    Args:
        context: Schedule evaluation context.

    Returns:
        A background-priority run request, or a skip reason that names the active run.
    """
    return _request_unless_active(context, CDC_JOB_NAME)


@dg.run_status_sensor(
    name=RUN_SUCCESS_SENSOR_NAME,
    run_status=dg.DagsterRunStatus.SUCCESS,
    default_status=dg.DefaultSensorStatus.RUNNING,
)
def hhs_hr_run_success_sensor(context: dg.RunStatusSensorContext) -> None:
    """Log every successful run.

    Args:
        context: Run-status sensor context of the succeeded run.
    """
    context.log.info("Run %s of job %s succeeded", context.dagster_run.run_id, context.dagster_run.job_name)


@dg.run_failure_sensor(name=RUN_FAILURE_SENSOR_NAME, default_status=dg.DefaultSensorStatus.RUNNING)
def hhs_hr_run_failure_sensor(context: dg.RunFailureSensorContext) -> None:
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
