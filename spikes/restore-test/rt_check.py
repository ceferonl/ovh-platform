# SPDX-License-Identifier: MPL-2.0
"""Compare the restored platform with T1, use it again, and write the report."""

import logging
from collections.abc import Callable
from functools import partial

from pydantic import BaseModel, ConfigDict
from rt_backup import INSTIGATORS_FILE, SOURCE_FOLDER, T1_FILE, T2_FILE
from rt_cluster import (
    KUBE_REGION,
    NAMESPACE,
    PLATFORM,
    Context,
    StepError,
    kubectl,
    lake_settings,
    read_tofu,
    save,
    stamp,
)
from rt_compare import load_stand, require_equal
from rt_findings import findings_file, load, report_file, run_step
from rt_phases import check_login, check_oeapi, wait_https, wait_rollouts
from rt_platform import (
    HR_EXEC,
    INSTIGATORS,
    Instigator,
    query,
    read_run_status,
    read_running,
    run_chain,
    start,
    take_stand,
    wait_idle,
)
from rt_report import Report, check_attempts, render
from rt_secrets import SECRETS_FILE, load_saved
from rt_stand import differences
from rt_state import Command, Phase, domain, require, write_private

logger = logging.getLogger(__name__)

NOW_FILE = "stand-restored.json"
UNKNOWN = "onbekend"
PACKAGES = {"Dagster": "dagster", "DuckDB": "duckdb", "dlt": "dlt"}
PACKAGE_SCRIPT = "import importlib.metadata, sys; print(importlib.metadata.version(sys.argv[1]))"
ZITADEL_IMAGE = "jsonpath={.spec.template.spec.containers[0].image}"


# Steps


def _roll_out(ctx: Context) -> str:
    """Wait until every Deployment is rolled out."""
    wait_rollouts(ctx)
    return "elke Deployment draait"


def _compare(ctx: Context) -> str:
    """Compare the restored platform with T1 and save that it is equal.

    Raises:
        ShellError: A table or a database cannot be read.
        StandError: A layer or a service is empty.
        StepError: Something differs from T1. There is a finding for each difference, and nothing starts.
    """
    t1 = load_stand(ctx.state_dir / T1_FILE)
    now = take_stand(ctx)
    write_private(ctx.state_dir / NOW_FILE, now.model_dump_json(indent=2))
    require_equal(ctx, findings_file(ctx, "full"), differences(t1, now))
    save(ctx, compared=True)
    return f"{len(t1.tables)} tabellen met {sum(item.rows for item in t1.tables.values())} rijen zijn gelijk aan T1"


def _names(items: tuple[Instigator, ...]) -> set[str]:
    """Return a name for each schedule and sensor that is unique over the code locations."""
    return {f"{item.location}/{item.kind}/{item.name}" for item in items}


def _start_schedules(ctx: Context) -> str:
    """Start the schedules and sensors that ran before the backup, and check that exactly these run.

    Raises:
        StepError: Another set runs.
    """
    items = INSTIGATORS.validate_json((ctx.state_dir / INSTIGATORS_FILE).read_text(encoding="utf-8"))
    start(ctx, items)
    expected, found = _names(items), _names(read_running(ctx))
    if found != expected:
        missing, extra = sorted(expected - found), sorted(found - expected)
        msg = f"other schedules and sensors run: missing {missing}, extra {extra}"
        raise StepError(msg)
    return f"precies deze staan aan: {', '.join(sorted(expected)) or 'geen'}"


def _show_old_run(ctx: Context) -> str:
    """Read the status of a run of T1 from Dagster."""
    run_id = min(load_stand(ctx.state_dir / T1_FILE).services["dagster_runs"])
    return f"run {run_id} van voor de back-up heeft status {read_run_status(ctx, run_id)}"


def _run_again(ctx: Context) -> str:
    """Run the HR chain and check that it wrote to the new data bucket.

    Raises:
        ShellError: The chain fails.
        StepError: A run is still active after the timeout, or the bucket holds no more objects than before the chain.
    """
    lake = ctx.effects.open_store(lake_settings(read_tofu(ctx, PLATFORM), PLATFORM))
    # A run of a schedule that just started can still write.
    wait_idle(ctx)
    before = len(lake.sizes(SOURCE_FOLDER))
    run_chain(ctx)
    after = len(lake.sizes(SOURCE_FOLDER))
    if after <= before:
        msg = f"the new data bucket holds {before} objects before and {after} after the chain"
        raise StepError(msg)
    return f"de keten is geslaagd, en de nieuwe databucket ging van {before} naar {after} objecten"


def _use_api(ctx: Context) -> str:
    """Check the OEAPI with the service accounts from before the loss."""
    name = domain(ctx.store.load().run_id)
    for url in (f"https://api.{name}/persons", f"https://dagster.{name}/"):
        wait_https(ctx, url)
    check_oeapi(ctx)
    return "401 zonder token, 403 zonder rol en 200 met de rol"


def _log_in(ctx: Context) -> str:
    """Log in on Dagster with the user and the password from before the loss."""
    check_login(ctx)
    return "de testgebruiker komt met het oude wachtwoord op Dagster uit"


def _verify(ctx: Context) -> None:
    """Run every step; the first failure stops the check."""
    path = findings_file(ctx, "full")
    run_step(ctx, path, "uitrol", partial(_roll_out, ctx))
    if ctx.store.load().compared:
        logger.info("An earlier check found no difference with T1. Data can have changed since then.")
    else:
        run_step(ctx, path, "vergelijking met T1", partial(_compare, ctx))
    run_step(ctx, path, "schedules en sensors", partial(_start_schedules, ctx))
    run_step(ctx, path, "oude run", partial(_show_old_run, ctx))
    run_step(ctx, path, "nieuwe run", partial(_run_again, ctx))
    run_step(ctx, path, "OEAPI", partial(_use_api, ctx))
    run_step(ctx, path, "inloggen", partial(_log_in, ctx))


# Report


class _ServerVersion(BaseModel):
    model_config = ConfigDict(frozen=True)

    gitVersion: str  # noqa: N815


class _KubeVersion(BaseModel):
    model_config = ConfigDict(frozen=True)

    serverVersion: _ServerVersion  # noqa: N815


def _read_version(name: str, read: Callable[[], str]) -> str:
    """Return a version, or that it is unknown."""
    try:
        return read().strip() or UNKNOWN
    except Exception:
        logger.exception("Cannot read the version of %s.", name)
        return UNKNOWN


def _read_versions(ctx: Context) -> dict[str, str]:
    """Return the versions on the cluster, as far as they can be read."""

    def kubernetes() -> str:
        return _KubeVersion.model_validate_json(kubectl(ctx, "version", "-o", "json")).serverVersion.gitVersion

    def zitadel() -> str:
        image = kubectl(ctx, "get", "deployment", "srdp-zitadel", "-n", NAMESPACE, "-o", ZITADEL_IMAGE)
        return image.partition("@")[0].rpartition(":")[2]

    def package(name: str) -> str:
        return kubectl(ctx, *HR_EXEC, "--", "python", "-c", PACKAGE_SCRIPT, name)

    return {
        "Regio": KUBE_REGION,
        "Kubernetes": _read_version("Kubernetes", kubernetes),
        "PostgreSQL": _read_version("PostgreSQL", lambda: query(ctx, "postgres", "SHOW server_version;")[0]),
        "Zitadel": _read_version("Zitadel", zitadel),
        **{f"{name} (image hr)": _read_version(name, partial(package, key)) for name, key in PACKAGES.items()},
    }


def _write_report(ctx: Context) -> None:
    """Write the masked report to the log directory."""
    now = ctx.state_dir / NOW_FILE
    saved = load_saved((ctx.state_dir / SECRETS_FILE).read_text(encoding="utf-8"))
    report = Report(
        state=ctx.store.load(),
        t1=load_stand(ctx.state_dir / T1_FILE),
        t2=load_stand(ctx.state_dir / T2_FILE),
        now=load_stand(now) if now.exists() else None,
        findings=load(findings_file(ctx, "full")),
        explored=load(findings_file(ctx, "omit-zitadel-secrets")),
        versions=_read_versions(ctx),
        secrets=tuple(sorted(item.name for item in saved)),
    )
    write_private(report_file(ctx), ctx.shell.clean(render(report)))
    logger.info("The report is in %s.", report_file(ctx))


def check(ctx: Context) -> None:
    """Compare the restored platform with T1, use it, and write the report, also after a failure.

    Raises:
        PhaseError: The phase does not allow a check.
        RuntimeError: Something differs from T1, or a step failed. A second call goes on after the comparison.
    """
    started = ctx.effects.now()
    state = ctx.store.load()
    require(Command.CHECK, state)
    kept = {name: moment for name, moment in state.stamps.items() if name != "usable_at"}
    attempt = {f"check_{check_attempts(state) + 1}_started": started}
    save(ctx, phase=Phase.CHECK_STARTED, stamps={"check_started": started} | kept | attempt)
    if not state.compared:
        (ctx.state_dir / NOW_FILE).unlink(missing_ok=True)
    try:
        _verify(ctx)
    except Exception:
        try:
            _write_report(ctx)
        except Exception:
            logger.exception("Cannot write the report.")
        raise
    stamp(ctx, "usable_at")
    _write_report(ctx)
    save(ctx, phase=Phase.CHECKED)
    logger.info("The restored platform is usable.")
