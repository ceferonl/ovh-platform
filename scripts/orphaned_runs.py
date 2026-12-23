# SPDX-License-Identifier: MPL-2.0
"""Mark a STARTED Dagster run as failed when its code server container started after the run.

The run process lives in the code server container, so a container that started later proves the process is gone.
Run it in the daemon container, with one ``NAME=STARTED_AT`` argument per container::

    docker exec -i srdp-dagster-daemon python - /srdp-dagster-code-hhs=2026-12-23T05:31:02Z < scripts/orphaned_runs.py
"""

import logging
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

import dagster as dg
from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)

GRPC_INFO_TAG = ".dagster/grpc_info"


class StartedRun(BaseModel):
    """A STARTED run with the code server that runs its process."""

    run_id: str
    started_at: datetime | None
    code_server: str | None


class _GrpcInfo(BaseModel):
    host: str


def parse_container_starts(args: Sequence[str]) -> dict[str, datetime]:
    """Parse ``NAME=STARTED_AT`` arguments from ``docker inspect``.

    Args:
        args: One argument per container. A leading slash in the name is dropped.

    Returns:
        The start time per container name.

    Raises:
        ValueError: An argument has no name, no valid time or no time zone.
    """
    starts: dict[str, datetime] = {}
    for arg in args:
        name, sep, text = arg.partition("=")
        try:
            started_at = datetime.fromisoformat(text)
        except ValueError as err:
            msg = f"Bad container start {arg!r}: expected NAME=ISO-8601 time"
            raise ValueError(msg) from err
        if not sep or not name.lstrip("/") or started_at.tzinfo is None:
            msg = f"Bad container start {arg!r}: expected NAME=ISO-8601 time with a time zone"
            raise ValueError(msg)
        starts[name.lstrip("/")] = started_at
    return starts


def orphaned_runs(runs: Sequence[StartedRun], container_starts: Mapping[str, datetime]) -> list[StartedRun]:
    """Select the runs whose code server container started after the run.

    Args:
        runs: The STARTED runs.
        container_starts: The start time per container name.

    Returns:
        The runs without a process. A run without a start time or a known container is never selected.
    """
    orphans: list[StartedRun] = []
    for run in runs:
        container_start = container_starts.get(run.code_server) if run.code_server is not None else None
        if run.started_at is not None and container_start is not None and run.started_at < container_start:
            orphans.append(run)
    return orphans


def _code_server(tags: Mapping[str, str]) -> str | None:
    raw = tags.get(GRPC_INFO_TAG)
    if raw is None:
        return None
    try:
        return _GrpcInfo.model_validate_json(raw).host
    except ValidationError:
        return None


def started_runs(instance: dg.DagsterInstance) -> list[StartedRun]:
    """Read every STARTED run of the instance.

    Args:
        instance: The Dagster instance.

    Returns:
        The STARTED runs with their start time and code server.
    """
    records = instance.get_run_records(dg.RunsFilter(statuses=[dg.DagsterRunStatus.STARTED]))
    return [
        StartedRun(
            run_id=record.dagster_run.run_id,
            started_at=datetime.fromtimestamp(record.start_time, UTC) if record.start_time is not None else None,
            code_server=_code_server(record.dagster_run.tags),
        )
        for record in records
    ]


def fail_orphaned_runs(instance: dg.DagsterInstance, container_starts: Mapping[str, datetime]) -> list[str]:
    """Mark each STARTED run without a process as failed.

    Args:
        instance: The Dagster instance.
        container_starts: The start time per container name.

    Returns:
        The ids of the runs that became FAILURE.
    """
    failed: list[str] = []
    for orphan in orphaned_runs(started_runs(instance), container_starts):
        run = instance.get_run_by_id(orphan.run_id)
        if run is None or run.status != dg.DagsterRunStatus.STARTED or orphan.code_server is None:
            continue
        message = (
            f"Run process is gone: container {orphan.code_server} started at "
            f"{container_starts[orphan.code_server].isoformat()}, after the run started at {orphan.started_at}."
        )
        instance.report_run_failed(run, message)
        logger.info("Marked run %s as failed: %s", orphan.run_id, message)
        failed.append(orphan.run_id)
    return failed


def main(argv: Sequence[str]) -> int:
    """Mark the orphaned runs of the instance in ``DAGSTER_HOME`` as failed.

    Args:
        argv: One ``NAME=STARTED_AT`` argument per container.

    Returns:
        The exit code: 0 on success, 2 for a bad argument.
    """
    try:
        container_starts = parse_container_starts(argv)
    except ValueError:
        logger.exception("Bad arguments")
        return 2
    with dg.DagsterInstance.get() as instance:
        failed = fail_orphaned_runs(instance, container_starts)
    logger.info("Orphaned runs marked as failed: %d", len(failed))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(main(sys.argv[1:]))
