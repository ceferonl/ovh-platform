# SPDX-License-Identifier: MPL-2.0
"""Read and drive the running platform: PostgreSQL, the schedules of Dagster, the HR chain and the stand."""

import json
import logging
import re
from collections.abc import Callable, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter
from rt_cluster import NAMESPACE, Context, StepError, kubeconfig, kubectl, kubectl_once, poll, redial
from rt_dump import ERROR_LINE, unexpected_errors
from rt_ovh import Watch
from rt_shell import Call
from rt_stand import Stand, TableStand, require_layers

logger = logging.getLogger(__name__)

PSQL_TIMEOUT = 3600
DATABASE_POD = "db-postgresql-primary-0"
# The password stays in the pod, and psql gets the database and the variables as arguments.
PSQL = 'PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")" exec psql -X -q -A -t -h 127.0.0.1 -U postgres -d "$1" "${@:2}"'
# The errors of psql and of kubectl itself. Other lines, such as CONTEXT and DETAIL, can hold rows of a table.
PSQL_STDERR = re.compile(
    rf"{ERROR_LINE.pattern}|^(?:error: |Error from server|Unable to connect|The connection to|command terminated)"
)
HR_EXEC = ("exec", "-i", "-n", NAMESPACE, "deploy/srdp-dagster-user-deployments-hr", "-c", "dagster-user-deployments")
PROBE_DIR = "spikes/restore-test"
STAND_PROBE = "probe_stand.py"
DAGSTER_PROBE = "probe_dagster.py"
# The daemon can still start a run for a tick that it evaluated before the stop.
SETTLE_SECONDS = 30
IDLE_WATCH = Watch(timeout=1800, interval=10)
SERVICE_QUERIES = {
    "zitadel_users": ("zitadel", "SELECT DISTINCT aggregate_id FROM eventstore.events2 WHERE aggregate_type = 'user';"),
    "dagster_runs": ("dagster", "SELECT run_id FROM runs;"),
    "marquez_jobs": ("marquez", "SELECT namespace_name || '/' || name FROM jobs;"),
}


class Instigator(BaseModel):
    """One schedule or sensor, as `probe_dagster.py` lists it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["schedule", "sensor"]
    location: str
    name: str
    id: str
    status: Literal["RUNNING", "STOPPED"]


INSTIGATORS = TypeAdapter(tuple[Instigator, ...])


class _Tables(BaseModel):
    """The answer of `probe_stand.py`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tables: dict[str, TableStand]


def psql(ctx: Context, database: str, script: bytes, **variables: str) -> tuple[str, str]:
    """Run a script as the superuser in the PostgreSQL pod.

    psql goes on after an SQL error, so the caller has to judge stderr.
    A script that loses the connection runs again, so it must be safe to repeat.

    Args:
        ctx: The context.
        database: The database to connect to.
        script: The SQL, which goes through stdin.
        variables: The psql variables that the script uses.

    Returns:
        The rows as unaligned text without headers, and stderr.

    Raises:
        ShellError: psql cannot connect or cannot run the script.
    """
    pod = ("exec", "-i", "-n", NAMESPACE, DATABASE_POD, "-c", "postgresql", "--")
    options = [arg for name, value in variables.items() for arg in ("-v", f"{name}={value}")]
    argv = ("kubectl", *pod, "bash", "-c", PSQL, "psql", database, *options)
    env = {"KUBECONFIG": str(kubeconfig(ctx))}
    call = Call(argv=argv, stdin=script, env=env, timeout=PSQL_TIMEOUT, stderr_lines=PSQL_STDERR)
    return redial(ctx, lambda: ctx.shell.run_split(call))


def query(ctx: Context, database: str, sql: str) -> list[str]:
    """Return the rows of a query with one column.

    Raises:
        ShellError: psql cannot connect.
        StepError: The query fails.
    """
    rows, stderr = psql(ctx, database, sql.encode())
    errors = unexpected_errors(stderr)
    if errors:
        msg = f"the query on database {database} failed: {'; '.join(errors)}"
        raise StepError(msg)
    return [row for row in rows.splitlines() if row]


def run_just(ctx: Context, recipe: str, *args: str) -> str:
    """Run a recipe of the Justfile on the test cluster and return its stdout."""
    justfile = str(ctx.repo_root / "Justfile")
    argv = ("just", "--justfile", justfile, f"kubeconfig={kubeconfig(ctx)}", recipe, *args)
    return ctx.shell.run(Call(argv=argv))


def _probe(ctx: Context, script: str, *args: str, run: Callable[..., str] = kubectl) -> str:
    """Run a probe script in the pod of the hr code location and return its stdout."""
    body = (ctx.repo_root / PROBE_DIR / script).read_bytes()
    return run(ctx, *HR_EXEC, "--", "python", "-", *args, stdin=body)


def read_running(ctx: Context) -> tuple[Instigator, ...]:
    """Return the schedules and sensors that are on."""
    listed = INSTIGATORS.validate_json(_probe(ctx, DAGSTER_PROBE, "list"))
    return tuple(item for item in listed if item.status == "RUNNING")


def _switch(ctx: Context, command: Literal["start", "stop"], items: Sequence[Instigator]) -> None:
    """Turn schedules and sensors on or off."""
    if items:
        _probe(ctx, DAGSTER_PROBE, command, json.dumps([item.model_dump() for item in items]))


def start(ctx: Context, items: Sequence[Instigator]) -> None:
    """Turn these schedules and sensors on."""
    _switch(ctx, "start", items)


def stop_all(ctx: Context) -> None:
    """Turn off every schedule and sensor that is on.

    Raises:
        StepError: One is still on afterwards.
    """
    _switch(ctx, "stop", read_running(ctx))
    left = [item.name for item in read_running(ctx)]
    if left:
        msg = f"still on after the stop: {', '.join(left)}"
        raise StepError(msg)


def wait_idle(ctx: Context) -> None:
    """Wait until Dagster has no active run.

    Raises:
        StepError: A run is still active after the timeout.
    """
    count = 0

    def idle() -> bool:
        nonlocal count
        count = int(_probe(ctx, DAGSTER_PROBE, "active", run=kubectl_once))
        return count == 0

    if not poll(ctx, idle, IDLE_WATCH):
        msg = f"Dagster still has {count} active runs after {IDLE_WATCH.timeout:g} s"
        raise StepError(msg)


def quiet(ctx: Context) -> None:
    """Wait after a stop until no run is active and the daemon starts no new one.

    Raises:
        StepError: A run is still active after the timeout.
    """
    ctx.effects.sleep(SETTLE_SECONDS)
    wait_idle(ctx)


def run_chain(ctx: Context) -> None:
    """Run the HR chain once, after every active run has ended.

    Raises:
        ShellError: The chain fails.
        StepError: A run is still active after the timeout.
    """
    wait_idle(ctx)
    run_just(ctx, "prod-hr-chain")


def read_run_status(ctx: Context, run_id: str) -> str:
    """Return the status of a run, as the webserver of Dagster gives it.

    Raises:
        ShellError: The webserver does not know the run.
    """
    return _probe(ctx, DAGSTER_PROBE, "run", run_id).strip()


def read_runs(ctx: Context) -> frozenset[str]:
    """Return the ID of every run in the database of Dagster."""
    return frozenset(query(ctx, *SERVICE_QUERIES["dagster_runs"]))


def take_stand(ctx: Context) -> Stand:
    """Read every table of the lake, the ODS and the HR source, and the IDs of the services.

    Raises:
        ShellError: A table or a database cannot be read.
        StandError: A layer or a service is empty.
        StepError: A query fails.
    """
    tables = _Tables.model_validate_json(_probe(ctx, STAND_PROBE)).tables
    services = {name: frozenset(query(ctx, *source)) for name, source in SERVICE_QUERIES.items()}
    stand = Stand(taken_at=ctx.effects.now(), tables=tables, services=services)
    require_layers(stand)
    logger.info("The stand holds %d tables with %d rows.", len(tables), sum(item.rows for item in tables.values()))
    return stand
