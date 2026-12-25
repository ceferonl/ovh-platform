# SPDX-License-Identifier: MPL-2.0
import importlib

import dagster as dg
import pytest
from dagster._core.remote_origin import InProcessCodeLocationOrigin, RemoteJobOrigin, RemoteRepositoryOrigin
from dagster._core.types.loadable_target_origin import LoadableTargetOrigin

from srdp.orchestration.chain import (
    CHAIN_JOB_NAME,
    CHAIN_SCHEDULE_NAME,
    RUN_FAILURE_SENSOR_NAME,
    RUN_SUCCESS_SENSOR_NAME,
)
from srdp.orchestration.freshness import FRESHNESS_SENSOR_NAME

ACTIVE_STATUSES = [
    dg.DagsterRunStatus.QUEUED,
    dg.DagsterRunStatus.NOT_STARTED,
    dg.DagsterRunStatus.STARTING,
    dg.DagsterRunStatus.STARTED,
    dg.DagsterRunStatus.CANCELING,
]


def _load_defs() -> dg.Definitions:
    return importlib.reload(importlib.import_module("etl.definitions")).defs


def _remote_job_origin(job_name: str = CHAIN_JOB_NAME) -> RemoteJobOrigin:
    location = InProcessCodeLocationOrigin(LoadableTargetOrigin(module_name="etl.definitions"), location_name="hr")
    return RemoteJobOrigin(RemoteRepositoryOrigin(location, "__repository__"), job_name)


def test_job_selects_chain_without_freshness(minimal_env):
    """The chain job selects every asset and every asset check except the freshness checks."""
    defs = _load_defs()
    graph = defs.resolve_asset_graph()
    job = defs.resolve_job_def(CHAIN_JOB_NAME)
    freshness = {k for k in graph.asset_check_keys if k.name == "freshness_check"}
    assert freshness
    assert job.asset_layer.selected_asset_keys == set(graph.get_all_asset_keys())
    assert job.asset_layer.asset_graph.asset_check_keys == set(graph.asset_check_keys) - freshness


def test_chain_job_runs_cdc_in_pad_d(cdc_env):
    """In pad D the chain job selects every asset, also the six CDC assets."""
    defs = _load_defs()
    graph = defs.resolve_asset_graph()
    assert len({key for key in graph.get_all_asset_keys() if "hr_cdc_" in key.path[-1]}) == 6
    assert defs.resolve_job_def(CHAIN_JOB_NAME).asset_layer.selected_asset_keys == set(graph.get_all_asset_keys())


@pytest.mark.parametrize("env", ["minimal_env", "cdc_env"])
def test_one_job_and_schedule_per_path(env, request):
    """Each path has exactly the chain job and the chain schedule."""
    request.getfixturevalue(env)
    defs = _load_defs()
    assert [job.name for job in defs.jobs or []] == [CHAIN_JOB_NAME]
    assert [schedule.name for schedule in defs.schedules or []] == [CHAIN_SCHEDULE_NAME]


def test_schedule_and_sensor_run_by_default(minimal_env):
    """The daemon ticks the schedule and the sensor without a UI step."""
    defs = _load_defs()
    schedule = defs.resolve_schedule_def(CHAIN_SCHEDULE_NAME)
    sensor = defs.resolve_sensor_def(RUN_SUCCESS_SENSOR_NAME)
    assert schedule.cron_schedule == "*/10 * * * *"
    assert schedule.execution_timezone == "Europe/Amsterdam"
    assert schedule.default_status == dg.DefaultScheduleStatus.RUNNING
    assert sensor.default_status == dg.DefaultSensorStatus.RUNNING
    assert defs.resolve_sensor_def(FRESHNESS_SENSOR_NAME).default_status == dg.DefaultSensorStatus.RUNNING
    assert defs.resolve_sensor_def(RUN_FAILURE_SENSOR_NAME).default_status == dg.DefaultSensorStatus.RUNNING


def test_schedule_requests_run_when_idle(minimal_env):
    """Without an active chain run the schedule requests one with priority -1."""
    schedule = _load_defs().resolve_schedule_def(CHAIN_SCHEDULE_NAME)
    with dg.instance_for_test() as instance:
        result = schedule(dg.build_schedule_context(instance=instance))

    requests = list(result) if isinstance(result, list) else [result]
    assert len(requests) == 1
    assert isinstance(requests[0], dg.RunRequest)
    assert requests[0].tags["dagster/priority"] == "-1"


@pytest.mark.parametrize("status", ACTIVE_STATUSES)
def test_schedule_skips_while_run_active(minimal_env, status):
    """With an active chain run the schedule returns a SkipReason."""
    defs = _load_defs()
    with dg.instance_for_test() as instance:
        run = instance.create_run_for_job(
            job_def=defs.resolve_job_def(CHAIN_JOB_NAME),
            status=status,
            remote_job_origin=_remote_job_origin(),
        )
        result = defs.resolve_schedule_def(CHAIN_SCHEDULE_NAME)(dg.build_schedule_context(instance=instance))

    assert isinstance(result, dg.SkipReason)
    assert CHAIN_JOB_NAME in result.skip_message
    assert run.run_id in result.skip_message
