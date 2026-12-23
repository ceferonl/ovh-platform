# SPDX-License-Identifier: MPL-2.0
"""Tests for scripts/orphaned_runs.py."""

import importlib.util
import json
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import dagster as dg
import pytest
from dagster._core.events import DagsterEvent, DagsterEventType
from dagster._core.test_utils import create_run_for_test, instance_for_test

REPO_ROOT = Path(__file__).resolve().parents[2]
CODE_SERVER = "srdp-dagster-code-hhs"
GRPC_INFO = json.dumps({"host": CODE_SERVER, "port": 3031})
RUN_START = datetime(2026, 12, 23, 5, 30, tzinfo=UTC)


@pytest.fixture(scope="module")
def orphans() -> ModuleType:
    """Load scripts/orphaned_runs.py as a module."""
    spec = importlib.util.spec_from_file_location("orphaned_runs", REPO_ROOT / "scripts" / "orphaned_runs.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["orphaned_runs"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def instance() -> Iterator[dg.DagsterInstance]:
    """Give an in-memory Dagster instance."""
    with instance_for_test() as test_instance:
        yield test_instance


def started_run(instance: dg.DagsterInstance, tags: dict[str, str]) -> str:
    """Create a run with `tags` and move it to STARTED."""
    run = create_run_for_test(instance, job_name="hhs_hr_chain_job", status=dg.DagsterRunStatus.STARTING, tags=tags)
    event = DagsterEvent(event_type_value=DagsterEventType.RUN_START.value, job_name="hhs_hr_chain_job")
    instance.report_dagster_event(event, run_id=run.run_id)
    return run.run_id


def status_of(instance: dg.DagsterInstance, run_id: str) -> dg.DagsterRunStatus:
    """Return the status of a run."""
    run = instance.get_run_by_id(run_id)
    assert run is not None
    return run.status


def run_of(orphans: ModuleType, started_at: datetime | None, code_server: str | None = CODE_SERVER):
    """Build a started run on the hhs code server."""
    return orphans.StartedRun(run_id="r1", started_at=started_at, code_server=code_server)


def test_run_before_container_start_is_orphan(orphans):
    """A run that started before its code server container is an orphan."""
    starts = {CODE_SERVER: RUN_START + timedelta(minutes=5)}
    assert orphans.orphaned_runs([run_of(orphans, RUN_START)], starts) == [run_of(orphans, RUN_START)]


def test_run_after_container_start_stays(orphans):
    """A run that started after its code server container still has a process."""
    starts = {CODE_SERVER: RUN_START - timedelta(seconds=1)}
    assert orphans.orphaned_runs([run_of(orphans, RUN_START)], starts) == []


def test_unknown_code_server_stays(orphans):
    """A run on a code server without a known start is not touched."""
    starts = {"srdp-dagster-code": RUN_START + timedelta(minutes=5)}
    assert orphans.orphaned_runs([run_of(orphans, RUN_START)], starts) == []


def test_run_without_start_time_stays(orphans):
    """A run without a start time is not touched."""
    starts = {CODE_SERVER: RUN_START + timedelta(minutes=5)}
    assert orphans.orphaned_runs([run_of(orphans, None)], starts) == []


def test_run_without_code_server_stays(orphans):
    """A run without a code server tag is not touched."""
    starts = {CODE_SERVER: RUN_START + timedelta(minutes=5)}
    assert orphans.orphaned_runs([run_of(orphans, RUN_START, None)], starts) == []


def test_parse_strips_name_slash(orphans):
    """Docker inspect writes the name with a leading slash and nanoseconds."""
    parsed = orphans.parse_container_starts([f"/{CODE_SERVER}=2026-12-23T05:31:02.123456789Z"])
    assert parsed == {CODE_SERVER: datetime(2026, 12, 23, 5, 31, 2, 123456, tzinfo=UTC)}


@pytest.mark.parametrize("arg", ["no-equals-sign", f"{CODE_SERVER}=not-a-time", f"{CODE_SERVER}=2026-12-23T05:31:02"])
def test_parse_refuses_bad_argument(orphans, arg):
    """An argument without a name, a time or a time zone raises ValueError."""
    with pytest.raises(ValueError, match="container start"):
        orphans.parse_container_starts([arg])


def start_of(instance: dg.DagsterInstance, run_id: str) -> datetime:
    """Return the start time of a started run."""
    record = instance.get_run_record_by_id(run_id)
    assert record is not None
    assert record.start_time is not None
    return datetime.fromtimestamp(record.start_time, UTC)


def test_fail_marks_only_orphans(orphans, instance):
    """Of two runs, only the one before the container start becomes FAILURE."""
    orphan = started_run(instance, {".dagster/grpc_info": GRPC_INFO})
    alive = started_run(instance, {".dagster/grpc_info": GRPC_INFO})
    assert start_of(instance, orphan) < start_of(instance, alive)
    restart = start_of(instance, orphan) + (start_of(instance, alive) - start_of(instance, orphan)) / 2

    failed = orphans.fail_orphaned_runs(instance, {CODE_SERVER: restart})

    assert failed == [orphan]
    assert status_of(instance, orphan) == dg.DagsterRunStatus.FAILURE
    assert status_of(instance, alive) == dg.DagsterRunStatus.STARTED


def test_fail_skips_bad_grpc_tag(orphans, instance):
    """A run with an unreadable code server tag stays STARTED."""
    run_id = started_run(instance, {".dagster/grpc_info": "not json"})
    later = datetime.now(UTC) + timedelta(minutes=5)
    assert orphans.fail_orphaned_runs(instance, {CODE_SERVER: later}) == []
    assert status_of(instance, run_id) == dg.DagsterRunStatus.STARTED
