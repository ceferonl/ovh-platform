# SPDX-License-Identifier: MPL-2.0
"""Tests for the chain job and the run sensors."""

import dagster as dg
import pytest
from dagster._core.remote_origin import InProcessCodeLocationOrigin, RemoteJobOrigin, RemoteRepositoryOrigin
from dagster._core.types.loadable_target_origin import LoadableTargetOrigin

from srdp.orchestration.chain import (
    CHAIN_JOB_NAME,
    CHAIN_SCHEDULE_NAME,
    RUN_FAILURE_SENSOR_NAME,
    RUN_SUCCESS_SENSOR_NAME,
    make_chain_job,
    make_chain_schedule,
    run_failure_sensor,
    run_success_sensor,
)
from srdp.orchestration.freshness import make_freshness_checks


@dg.asset
def orders() -> None: ...


@dg.asset_check(asset=orders)
def orders_are_complete() -> dg.AssetCheckResult:
    return dg.AssetCheckResult(passed=True)


def test_chain_job_leaves_out_given_checks():
    """The job of the schedule selects every asset and every check except the given freshness checks."""
    checks = make_freshness_checks([orders])
    job = make_chain_job(checks)
    defs = dg.Definitions(
        assets=[orders],
        asset_checks=[orders_are_complete, *checks],
        jobs=[job],
        schedules=[make_chain_schedule(job, "hr")],
    )
    resolved = defs.resolve_job_def(CHAIN_JOB_NAME)
    assert resolved.asset_layer.selected_asset_keys == {orders.key}
    assert resolved.asset_layer.asset_graph.asset_check_keys == {orders_are_complete.check_key}


@pytest.mark.parametrize(("location", "skips"), [("hr", True), ("education", False)])
def test_schedule_looks_at_own_location(location: str, *, skips: bool) -> None:
    """An active chain_job of another code location does not hold the schedule back."""
    job = make_chain_job([])
    defs = dg.Definitions(assets=[orders], jobs=[job], schedules=[make_chain_schedule(job, "hr")])
    origin = InProcessCodeLocationOrigin(LoadableTargetOrigin(module_name="etl.definitions"), location_name=location)
    with dg.instance_for_test() as instance:
        instance.create_run_for_job(
            job_def=defs.resolve_job_def(CHAIN_JOB_NAME),
            status=dg.DagsterRunStatus.STARTED,
            remote_job_origin=RemoteJobOrigin(RemoteRepositoryOrigin(origin, "__repository__"), CHAIN_JOB_NAME),
        )
        result = defs.resolve_schedule_def(CHAIN_SCHEDULE_NAME)(dg.build_schedule_context(instance=instance))

    assert isinstance(result, dg.SkipReason) is skips


def test_sensor_logs_succeeded_run(capfd):
    """On a successful run the sensor logs the run id and the job name."""

    @dg.asset
    def synthetic_asset() -> int:
        return 1

    with dg.instance_for_test() as instance:
        result = dg.materialize([synthetic_asset], instance=instance)
        run_id = result.run_id
        record = instance.get_records_for_run(run_id, of_type=dg.DagsterEventType.RUN_SUCCESS).records[0]
        context = dg.build_run_status_sensor_context(
            sensor_name=RUN_SUCCESS_SENSOR_NAME,
            dagster_instance=instance,
            dagster_run=result.dagster_run,
            dagster_event=record.event_log_entry.dagster_event,
        )
        capfd.readouterr()
        run_success_sensor(context)
        logged = capfd.readouterr().err

    assert f"Run {run_id} of job {result.dagster_run.job_name} succeeded" in logged


def test_failure_sensor_logs_failed_run(capfd):
    """On a failed run the sensor logs the run id, the job name and the word failed."""

    @dg.asset
    def failing_asset() -> int:
        msg = "synthetic failure"
        raise ValueError(msg)

    with dg.instance_for_test() as instance:
        result = dg.materialize([failing_asset], instance=instance, raise_on_error=False)
        run_id = result.run_id
        record = instance.get_records_for_run(run_id, of_type=dg.DagsterEventType.RUN_FAILURE).records[0]
        context = dg.build_run_status_sensor_context(
            sensor_name=RUN_FAILURE_SENSOR_NAME,
            dagster_instance=instance,
            dagster_run=result.dagster_run,
            dagster_event=record.event_log_entry.dagster_event,
        ).for_run_failure()
        capfd.readouterr()
        run_failure_sensor(context)
        logged = capfd.readouterr().err

    assert f"Run {run_id} of job {result.dagster_run.job_name} failed" in logged
