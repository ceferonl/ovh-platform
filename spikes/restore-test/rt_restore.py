# SPDX-License-Identifier: MPL-2.0
"""Restore the platform in an empty environment from the backup bucket, the state directory and new tofu outputs."""

import logging
from collections.abc import Callable
from functools import partial

from rt_backup import (
    DATA_PATH_QUERY,
    LAKE_FOLDER,
    SOURCE_FOLDER,
    cronjob_off,
    read_dump,
    require_backup,
    require_lake_size,
    wait_for_nightly,
)
from rt_cluster import (
    ACCOUNTS_FILE,
    BACKUP,
    NAMESPACE,
    PLATFORM,
    Context,
    StepError,
    TofuState,
    build_cluster,
    guard_network,
    kubectl,
    kubectl_once,
    lake_settings,
    poll,
    read_tofu,
    save,
    save_volumes,
    stamp,
)
from rt_compare import compare_dump
from rt_diagnose import (
    job_problems,
    pod_problems,
    read_pods,
    read_workloads,
    secret_presence,
    secret_usage,
    unhealthy_pods,
)
from rt_dump import (
    LOADED_LINE,
    UPDATE_DATA_PATH,
    DumpError,
    lake_path,
    load_script,
    require_data_path,
    unexpected_errors,
)
from rt_findings import Mode, findings_file, record, run_step, start_attempt, try_step
from rt_lake import Route, Store, copy_objects, wait_for_key
from rt_ovh import Watch
from rt_phases import (
    HELM_CALL_TIMEOUT,
    apply_secrets,
    check_login,
    create_namespace,
    install,
    prepare_chart,
    s3_secrets,
    save_dev_networks,
    set_accounts,
    set_dns,
    wait_https,
)
from rt_platform import psql, query
from rt_secrets import S3_SECRETS, SECRETS_FILE, ZITADEL_SECRETS, load_saved
from rt_shell import ShellError
from rt_state import Command, Phase, domain, require, write_private
from rt_values import LAKE_PREFIX

logger = logging.getLogger(__name__)

DATABASES = ("zitadel", "dagster", "marquez", "ducklake", "ods", "hr")
DATABASES_QUERY = "SELECT datname FROM pg_database;"
PRIMARY = "statefulset/db-postgresql-primary"
PRIMARY_TIMEOUT = "900s"
# The only pods of the layer `database`; every other pod can use a database.
DATABASE_PODS = ("db-postgresql-primary-0", "db-postgresql-read-", "srdp-traefik-", "create-certs")
CONNECT_WATCH = Watch(timeout=300, interval=5)
SETTLE_WATCH = Watch(timeout=600, interval=15)
EXPLORE_HELM_TIMEOUT = 15 * 60
SHOWN_ERRORS = 10
# Stamps of an earlier restore and its check start with these texts.
RESTORE_STAMPS = ("restore_", "check_", "usable_")
FAILED_NOTE = (
    "The phase stays restore_started, and a cluster can exist that costs money. "
    "Run restore-test-lose to clean up and then restore-test-restore again, or run restore-test-down."
)


def _begin(ctx: Context, mode: Mode) -> None:
    """Save the start of the restore and the phase, and put the findings and the times of an earlier one away."""
    started = ctx.effects.now()
    state = ctx.store.load()
    require(Command.RESTORE, state)
    start_attempt(ctx, mode)
    kept = {name: moment for name, moment in state.stamps.items() if not name.startswith(RESTORE_STAMPS)}
    save(ctx, phase=Phase.RESTORE_STARTED, stamps=kept | {"restore_started": started}, compared=False)


# Up to the load of the dump


def _restore_secrets(ctx: Context, platform: TofuState, mode: Mode) -> None:
    """Apply the saved Secrets, the S3 keys of the new data bucket and the key that writes backups."""
    saved = load_saved((ctx.state_dir / SECRETS_FILE).read_text(encoding="utf-8"))
    omit = frozenset(S3_SECRETS) | (frozenset(ZITADEL_SECRETS) if mode != "full" else frozenset())
    create_namespace(ctx)
    apply_secrets(ctx, saved, omit)
    apply_secrets(ctx, s3_secrets(platform, read_tofu(ctx, BACKUP)))


def _restore_lake(ctx: Context, backup: Store, platform: TofuState) -> None:
    """Copy the lake from the folder of the backup to the new data bucket.

    Raises:
        CopyError: The copy differs from the backup bucket, or the new key does not start to work.
        StepError: The new bucket is not empty, or the copy has another size than at the time of the backup.
    """
    state = ctx.store.load()
    route = Route(source_prefix=f"{state.backup_folder}{LAKE_FOLDER}", target_prefix=SOURCE_FOLDER)
    lake = ctx.effects.open_store(lake_settings(platform, PLATFORM))
    present: dict[str, int] = {}
    copied: dict[str, int] = {}

    def look() -> None:
        present.update(lake.sizes(""))

    def copy() -> None:
        copied.update(copy_objects(backup, lake, route))

    wait_for_key(look, ctx.effects.sleep)
    if present:
        msg = f"the new data bucket already holds {len(present)} objects"
        raise StepError(msg)
    wait_for_key(copy, ctx.effects.sleep)
    require_lake_size(state, copied)
    logger.info("The new data bucket holds %d objects of the lake, %d bytes.", len(copied), sum(copied.values()))


def _wait_database(ctx: Context) -> None:
    """Wait until the primary is rolled out and accepts a connection.

    Raises:
        ShellError: The rollout fails or takes too long.
        StepError: The primary accepts no connection in time.
    """
    kubectl(ctx, "rollout", "status", PRIMARY, "-n", NAMESPACE, f"--timeout={PRIMARY_TIMEOUT}")
    reason = ""

    def connects() -> bool:
        nonlocal reason
        try:
            return query(ctx, "postgres", "SELECT 1;") == ["1"]
        except (ShellError, StepError) as err:
            reason = str(err)
            return False

    if not poll(ctx, connects, CONNECT_WATCH):
        msg = f"PostgreSQL accepts no connection after {CONNECT_WATCH.timeout:g} s: {reason}"
        raise StepError(msg)


def _require_only_database(ctx: Context) -> None:
    """Check that no pod runs that can use a database.

    Raises:
        StepError: Another pod than those of the layer `database` runs.
    """
    others = [pod.metadata.name for pod in read_pods(ctx) if pod.active]
    others = [name for name in others if not name.startswith(DATABASE_PODS)]
    if others:
        msg = f"these pods must not run while the dump loads: {', '.join(others)}"
        raise StepError(msg)


def _load_dump(ctx: Context, dump: bytes) -> None:
    """Load the dump as the superuser and check that every database exists.

    Raises:
        DumpError: psql gives an error that is not allowed, stops early, or a database is missing.
        ShellError: psql ends with another exit code than 0.
    """
    stdout, stderr = psql(ctx, "postgres", load_script(dump))
    errors = unexpected_errors(stderr)
    if errors:
        shown = ctx.shell.clean("\n".join(errors[:SHOWN_ERRORS]))
        msg = f"the dump gives {len(errors)} unexpected errors, first:\n{shown}"
        raise DumpError(msg)
    if LOADED_LINE not in stdout.splitlines():
        msg = "psql did not reach the end of the dump"
        raise DumpError(msg)
    missing = sorted(set(DATABASES) - set(query(ctx, "postgres", DATABASES_QUERY)))
    if missing:
        msg = f"databases missing after the load: {', '.join(missing)}"
        raise DumpError(msg)


def _restore_databases(ctx: Context, backup: Store) -> None:
    """Load the dump while nothing else uses PostgreSQL."""
    _wait_database(ctx)
    # A nightly dump keeps the databases open, and the load has to drop them.
    with cronjob_off(ctx):
        wait_for_nightly(ctx)
        _require_only_database(ctx)
        _load_dump(ctx, read_dump(backup, ctx.store.load()))


def _build(ctx: Context, mode: Mode) -> str:
    """Build an empty environment and put the Secrets, the lake and the databases back."""
    # Dev can have a new network since `up`.
    save_dev_networks(ctx)
    backup = require_backup(ctx)
    build_cluster(ctx)
    stamp(ctx, "restore_cluster")
    platform = read_tofu(ctx, PLATFORM)
    _restore_secrets(ctx, platform, mode)
    stamp(ctx, "restore_secrets")
    _restore_lake(ctx, backup, platform)
    stamp(ctx, "restore_lake")
    prepare_chart(ctx)
    install(ctx, "database")
    ip = guard_network(ctx)
    save_volumes(ctx)
    set_dns(ctx, ip)
    stamp(ctx, "restore_dns")
    _restore_databases(ctx, backup)
    stamp(ctx, "restore_dump")
    return "cluster, geheimen, databestanden en dump staan terug"


# After the load of the dump


def _compare_tables(ctx: Context, mode: Mode) -> str:
    """Compare `hr` and `ods` with T1; the Job hr-source-seed of the layer `full` fills an empty `hr` again."""
    detail = compare_dump(ctx, findings_file(ctx, mode))
    stamp(ctx, "restore_tables")
    return detail


def _move_data_path(ctx: Context) -> str:
    """Point the catalog of DuckLake to the new data bucket and read the path back.

    Raises:
        DumpError: The catalog does not hold exactly the old path before, or exactly the new path after the change.
        StepError: The change gives an error.
    """
    old = lake_path(ctx.store.load().lake_bucket, LAKE_PREFIX)
    new = lake_path(lake_settings(read_tofu(ctx, PLATFORM), PLATFORM).bucket, LAKE_PREFIX)
    require_data_path(query(ctx, "ducklake", DATA_PATH_QUERY), old)
    _, stderr = psql(ctx, "ducklake", UPDATE_DATA_PATH.encode(), new=new, old=old)
    errors = unexpected_errors(stderr)
    if errors:
        msg = f"the change of data_path failed: {'; '.join(errors)}"
        raise StepError(msg)
    require_data_path(query(ctx, "ducklake", DATA_PATH_QUERY), new)
    stamp(ctx, "restore_data_path")
    return "data_path wijst naar de nieuwe databucket"


def _install_rest(ctx: Context, limit: float) -> str:
    """Install the whole platform."""
    install(ctx, "full", limit)
    stamp(ctx, "restore_full")
    return "helm is klaar"


def _wait_login_server(ctx: Context) -> str:
    """Wait until Zitadel answers over HTTPS."""
    wait_https(ctx, f"https://auth.{domain(ctx.store.load().run_id)}/debug/healthz")
    return "Zitadel antwoordt over HTTPS"


def _restore_accounts(ctx: Context) -> str:
    """Set the project ID of the OEAPI with the saved service accounts.

    Raises:
        ShellError: The recipe fails.
        StepError: Zitadel did not know a saved service account; the saved file stays.
    """
    path = ctx.state_dir / ACCOUNTS_FILE
    before = path.read_text(encoding="utf-8")
    try:
        set_accounts(ctx)
    finally:
        changed = path.read_text(encoding="utf-8") != before
        if changed:
            write_private(path, before)
    if changed:
        msg = "Zitadel made a new secret for a service account, so the old account is not back"
        raise StepError(msg)
    return "Zitadel kent de serviceaccounts van voor het verlies"


def _save_volumes(ctx: Context) -> str:
    """Save the volumes of the cluster for the cleanup."""
    save_volumes(ctx)
    return "de volumes van het cluster zijn bekend"


def _steps_after_dump(ctx: Context, mode: Mode, limit: float) -> tuple[tuple[str, Callable[[], str]], ...]:
    """Return the steps after the load of the dump, in their order."""
    return (
        ("hr en ods uit de dump", partial(_compare_tables, ctx, mode)),
        ("data_path", partial(_move_data_path, ctx)),
        ("laag full", partial(_install_rest, ctx, limit)),
        ("Zitadel over HTTPS", partial(_wait_login_server, ctx)),
        ("prod-demo-accounts", partial(_restore_accounts, ctx)),
    )


def _finish(ctx: Context) -> None:
    """Install the rest of the platform; the first failure stops the restore."""
    path = findings_file(ctx, "full")
    steps = (*_steps_after_dump(ctx, "full", HELM_CALL_TIMEOUT), ("volumes", partial(_save_volumes, ctx)))
    for name, step in steps:
        run_step(ctx, path, name, step)
    stamp(ctx, "restore_ended")
    save(ctx, phase=Phase.RESTORED)
    logger.info("The platform is restored. Run restore-test-check.")


def _wait_pods(ctx: Context) -> str:
    """Wait until every pod is healthy.

    Raises:
        StepError: A pod is not healthy after the timeout.
    """
    broken: list[str] = []

    def healthy() -> bool:
        nonlocal broken
        pods = unhealthy_pods(read_pods(ctx, kubectl_once), read_workloads(ctx, kubectl_once))
        broken = [pod.metadata.name for pod in pods]
        return not broken

    if not poll(ctx, healthy, SETTLE_WATCH):
        msg = f"not ready after {SETTLE_WATCH.timeout:g} s: {', '.join(broken)}"
        raise StepError(msg)
    return "elke pod is klaar"


def _log_in(ctx: Context) -> str:
    """Log in on Dagster with the test user from before the loss."""
    check_login(ctx)
    return "de testgebruiker komt op Dagster uit"


def _look_for_secrets(ctx: Context) -> str:
    """Record which Zitadel Secrets exist."""
    found = secret_presence(ctx)
    for finding in found:
        record(ctx, findings_file(ctx, "omit-zitadel-secrets"), finding)
    return f"{sum(item.ok for item in found)} van de {len(found)} aanwezig"


def _diagnose(ctx: Context) -> str:
    """Record what uses the Zitadel Secrets, and every pod and Job that failed."""
    path = findings_file(ctx, "omit-zitadel-secrets")
    workloads = read_workloads(ctx)
    problems = [*job_problems(workloads), *pod_problems(ctx, workloads)]
    for finding in (*secret_usage(ctx, workloads), *problems):
        record(ctx, path, finding)
    return f"{len(problems)} pods en Jobs met een probleem"


def _explore(ctx: Context) -> None:
    """Install the rest of the platform without the Zitadel Secrets and record what fails."""
    path = findings_file(ctx, "omit-zitadel-secrets")
    steps = (
        *_steps_after_dump(ctx, "omit-zitadel-secrets", EXPLORE_HELM_TIMEOUT),
        ("pods", partial(_wait_pods, ctx)),
        ("inloggen", partial(_log_in, ctx)),
        ("geheimen van Zitadel", partial(_look_for_secrets, ctx)),
        ("diagnose", partial(_diagnose, ctx)),
    )
    for name, step in steps:
        try_step(ctx, path, name, step)
    save(ctx, phase=Phase.EXPLORED)
    logger.info("The exploration is done, see %s. Run restore-test-lose before the next restore.", path)


def restore(ctx: Context, mode: Mode) -> None:
    """Restore the platform in an empty environment.

    Args:
        ctx: The context.
        mode: `omit-zitadel-secrets` leaves out the Secrets that Zitadel makes, and records each failure
            after the load of the dump instead of stopping.

    Raises:
        PhaseError: The phase does not allow a restore.
        RuntimeError: A step failed. The phase stays `restore_started`.
    """
    _begin(ctx, mode)
    try:
        run_step(ctx, findings_file(ctx, mode), "herstel tot en met de dump", partial(_build, ctx, mode))
        if mode == "full":
            _finish(ctx)
        else:
            _explore(ctx)
    except Exception as err:
        err.add_note(FAILED_NOTE)
        raise
