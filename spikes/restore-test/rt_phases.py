# SPDX-License-Identifier: MPL-2.0
"""Run the phases of the recovery test."""

import base64
import json
import logging
import re
import secrets
import shlex
import shutil
import string
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Literal

import rt_ovh
import rt_values
from pydantic import BaseModel, ConfigDict, SecretStr, TypeAdapter
from rt_cluster import (
    ACCESS,
    BACKUP,
    BEFORE_FILE,
    DEV_NETWORKS_FILE,
    KUBE_REGION,
    NAMESPACE,
    PLATFORM,
    Context,
    StepError,
    TofuState,
    apply_root,
    build_cluster,
    demo_api,
    demo_project,
    destroy_cluster,
    destroy_root,
    find_half_cluster,
    guard_network,
    has_service,
    hide_known,
    kubeconfig,
    kubectl,
    load_before,
    poll,
    read_region,
    read_secrets,
    read_tofu,
    record_cluster,
    record_lb_ip,
    save,
    save_volumes,
    stamp,
)
from rt_ovh import OvhError, Watch
from rt_platform import run_chain, run_just
from rt_secrets import SavedSecret, manifests
from rt_shell import Call, ShellError, load_settings
from rt_state import Command, Phase, domain, new_run_id, require, write_private

logger = logging.getLogger(__name__)

VERSION = re.compile(r"\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?")
# The images of these releases hold the module names from before #467, which the recipes no longer use.
OLD_MODULES = re.compile(r"0\.1\.0-rc\.[1-7]")
PROGRAMS = ("tofu", "kubectl", "helm", "dig", "just", "uv", "jq", "curl")
CLIENT_FILE = "ovhcloud-restore-test.secrets"
RELEASE = "srdp"
CHART_NAME = "srdp-chart"
VALUES_FILE = "values.yaml"
HELM_TIMEOUT = "15m"
CRD_TIMEOUT = "120s"
# Helm waits up to HELM_TIMEOUT for each of the five hook Jobs of the chart, one after the other.
HELM_CALL_TIMEOUT = 6 * 15 * 60
ROLLOUT_TIMEOUT = "900s"
PASSWORD_LENGTH = 24
LOGIN_EXTRAS = ("--group", "recording", "--extra", "api", "--extra", "ducklake", "--extra", "platform")
LOGIN_SCRIPT = "spikes/restore-test/rt_login.py"
OK = 200
NOT_FOUND = 404
SERVER_ERROR = 500
DENIED = frozenset({401, 403})
CLIENT_REFUSED = frozenset({400, 401, 403})

ACCESS_WATCH = Watch(timeout=120, interval=10)
PRIVATE_WATCH = Watch(timeout=120, interval=10)
DNS_WATCH = Watch(timeout=600, interval=10)
HTTPS_WATCH = Watch(timeout=900, interval=10)
SNAPSHOT_WATCH = Watch(timeout=600, interval=15)


# Access


def open_access(ctx: Context) -> Context:
    """Create the client of the test and return a context that uses it.

    Raises:
        ShellError: tofu fails.
        StepError: The client cannot read the project in time.
    """
    apply_root(ctx, ACCESS)
    state = read_tofu(ctx, ACCESS)
    config = ctx.settings.config_dir
    lines = (
        f"RESTORE_TEST_CLIENT_ID={shlex.quote(state.output('client_id'))}",
        f"RESTORE_TEST_CLIENT_SECRET={shlex.quote(state.output('client_secret'))}",
    )
    write_private(config / CLIENT_FILE, "\n".join(lines) + "\n")
    opened = ctx.model_copy(update={"settings": load_settings(config)})
    hide_known(opened)
    reason = ""

    def ready() -> bool:
        nonlocal reason
        try:
            demo_api(opened).call("GET", f"/v1/cloud/project/{demo_project(opened)}/quota")
        except OvhError as err:
            reason = str(err)
            return False
        return True

    if not poll(opened, ready, ACCESS_WATCH):
        msg = f"the client of the test cannot read the quota after {ACCESS_WATCH.timeout:g} s: {reason}"
        raise StepError(msg)
    return opened


def _dns_api(ctx: Context) -> rt_ovh.Api:
    """Return the API with the key of the stage zone."""
    return ctx.effects.connect(ctx.settings.dns_id, ctx.settings.dns_secret)


# Up


def _begin(ctx: Context, version: str) -> None:
    """Check the phase, the version, the programs and the chart, and save the run ID and the phase.

    Raises:
        PhaseError: The phase does not allow `up`.
        ShellError: The registry does not have the chart version, or cannot be read.
        StepError: The version cannot be used, a program is missing, or the chart has no nightly backup.
    """
    state = ctx.store.load()
    require(Command.UP, state)
    if not VERSION.fullmatch(version):
        msg = f"the chart version must look like X.Y.Z or X.Y.Z-rc.N, not {version!r}"
        raise StepError(msg)
    if OLD_MODULES.fullmatch(version):
        msg = f"chart {version} holds the module names from before #467, use a newer version"
        raise StepError(msg)
    missing = [name for name in PROGRAMS if ctx.effects.which(name) is None]
    if missing:
        msg = f"programs not found: {', '.join(missing)}"
        raise StepError(msg)
    show = ("helm", "show", "values", rt_values.chart_ref(_srdp_toml(ctx)), "--version", version)
    if not rt_values.has_offsite_backup(ctx.shell.run(Call(argv=show, hold_lock=True))):
        msg = f"chart {version} has no offsiteBackup, use a version that contains #422"
        raise StepError(msg)
    run_id = state.run_id or new_run_id(ctx.effects.now())
    save(ctx, phase=Phase.UP_STARTED, run_id=run_id, version=version)
    stamp(ctx, "up_started")
    logger.info("Run %s starts with chart %s.", run_id, version)


def _refuse_leftovers(ctx: Context, platform: TofuState) -> None:
    """Refuse tofu states with resources when the snapshot from before the run is missing.

    Raises:
        StepError: Another run left resources behind.
    """
    backup = (ctx.settings.config_dir / BACKUP.state_file).exists()
    if load_before(ctx) is None and (platform.resources or backup):
        msg = f"the tofu state holds resources but {BEFORE_FILE} is missing, run restore-test-down first"
        raise StepError(msg)


def _refuse_busy_project(ctx: Context, before: rt_ovh.Snapshot, now: rt_ovh.Snapshot) -> None:
    """Refuse a new cluster that is not in the tofu state, and a region in use.

    Raises:
        OvhError: The project is not free, or cannot be read.
    """
    unknown = sorted(now.clusters.keys() - before.clusters.keys())
    if unknown:
        msg = f"refuse: cluster {', '.join(unknown)} is new and not in the tofu state"
        raise OvhError(msg)
    used = rt_ovh.in_use(read_region(ctx))
    if used:
        msg = f"refuse: {KUBE_REGION} is in use: {', '.join(used)}"
        raise OvhError(msg)


def save_dev_networks(ctx: Context) -> None:
    """Save the private networks of the dev project for the VLAN check."""
    api = ctx.effects.connect(ctx.settings.dev_plan_id, ctx.settings.dev_plan_secret)
    networks = rt_ovh.read_networks(api, ctx.settings.dev_project.get_secret_value())
    stored = TypeAdapter(tuple[rt_ovh.Network, ...]).dump_json(networks).decode()
    write_private(ctx.state_dir / DEV_NETWORKS_FILE, stored)


def check_start(ctx: Context) -> None:
    """Refuse a project or a zone that is not free, then save the snapshot from before the run.

    Raises:
        OvhError: The project or the zone is not free, or cannot be read.
        StepError: Another run left resources behind, or an earlier `up` left a cluster that did not finish.
    """
    platform = read_tofu(ctx, PLATFORM)
    _refuse_leftovers(ctx, platform)
    now = rt_ovh.read_snapshot(demo_api(ctx), demo_project(ctx))
    before = load_before(ctx) or now
    if not record_cluster(ctx, platform):
        half = find_half_cluster(ctx)
        if half:
            msg = f"the creation of cluster {half} did not finish, run restore-test-down first"
            raise StepError(msg)
        _refuse_busy_project(ctx, before, now)
    foreign = rt_ovh.foreign_records(rt_ovh.read_records(_dns_api(ctx)), ctx.store.load().run_id)
    if foreign:
        msg = f"refuse: zone {rt_ovh.DNS_ZONE} holds other records: {', '.join(foreign)}"
        raise OvhError(msg)
    save_dev_networks(ctx)
    # Last, because this file says that the project was free when the run began.
    write_private(ctx.state_dir / BEFORE_FILE, before.model_dump_json(indent=2))


def create_bucket(ctx: Context) -> None:
    """Create the backup bucket and check that it refuses an anonymous request.

    Raises:
        ShellError: tofu fails.
        StepError: The bucket is public, or no answer proves that it is private.
    """
    apply_root(ctx, BACKUP)
    state = read_tofu(ctx, BACKUP)
    url = f"https://{state.output('bucket')}.{state.output('s3_host')}/"
    status = 0

    def denied() -> bool:
        nonlocal status
        status = ctx.effects.status(url)
        if status == OK:
            msg = "the backup bucket is public: an anonymous request gets status 200"
            raise StepError(msg)
        return status in DENIED

    if not poll(ctx, denied, PRIVATE_WATCH):
        msg = f"cannot confirm that the backup bucket is private: an anonymous request gets status {status}"
        raise StepError(msg)


def _apply(ctx: Context, manifest: str) -> None:
    """Apply manifests on the server, which keeps the values out of an annotation."""
    args = ("--server-side", "--force-conflicts", "--field-manager=restore-test", "-n", NAMESPACE)
    kubectl(ctx, "apply", *args, "-f", "-", stdin=manifest.encode())


def create_namespace(ctx: Context) -> None:
    """Create the namespace of the platform when it is missing."""
    _apply(ctx, json.dumps({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NAMESPACE}}))


def _opaque(name: str, data: dict[str, str]) -> SavedSecret:
    """Return an Opaque Secret with plain values."""
    encoded = {key: SecretStr(base64.b64encode(value.encode()).decode()) for key, value in data.items()}
    return SavedSecret(name=name, type="Opaque", data=encoded)


def apply_secrets(ctx: Context, saved: Sequence[SavedSecret], omit: frozenset[str] = frozenset()) -> None:
    """Apply Secrets in the namespace of the platform, without the names in `omit`."""
    _apply(ctx, manifests(saved, omit))


def s3_secrets(platform: TofuState, backup: TofuState) -> list[SavedSecret]:
    """Return the two Secrets with the S3 keys of the data bucket, and the one that only writes backups."""
    writer = {"key-id": backup.output("writer_access_key_id"), "secret": backup.output("writer_secret_access_key")}
    data = [
        _opaque(
            f"srdp-ducklake-s3-{role}",
            {
                "key-id": platform.output(f"ducklake_{role}_access_key_id"),
                "secret": platform.output(f"ducklake_{role}_secret_access_key"),
            },
        )
        for role in ("writer", "reader")
    ]
    return [*data, _opaque("srdp-backup-s3-writer", writer)]


class _SecretData(BaseModel):
    """The data of a Secret in the answer of kubectl."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    data: dict[str, SecretStr] = {}


def _secret_value(ctx: Context, name: str, key: str) -> str:
    """Return and mask one value of a Secret, or an empty text when it is missing."""
    text = kubectl(ctx, "get", "secret", name, "-n", NAMESPACE, "--ignore-not-found", "-o", "json")
    data = _SecretData.model_validate_json(text).data if text.strip() else {}
    value = base64.b64decode(data[key].get_secret_value()).decode().strip() if key in data else ""
    ctx.shell.hide(value)
    return value


def _local_secrets(ctx: Context, *args: str) -> None:
    """Run a step of `local_secrets.py` on the test cluster."""
    script = str(ctx.repo_root / "src" / "srdp" / "setup" / "local_secrets.py")
    env = {"KUBECONFIG": str(kubeconfig(ctx))}
    ctx.shell.run(Call(argv=("uv", "run", "--no-project", "python", script, *args), env=env))


def create_secrets(ctx: Context) -> None:
    """Create the namespace and every Secret that the platform needs, and mask their values in the log.

    Generated values that exist stay.
    """
    create_namespace(ctx)
    apply_secrets(ctx, s3_secrets(read_tofu(ctx, PLATFORM), read_tofu(ctx, BACKUP)))
    _local_secrets(ctx, "kind", NAMESPACE)
    if not _secret_value(ctx, "srdp-postgres", "replication-password"):
        letters = string.ascii_letters + string.digits
        password = "".join(secrets.choice(letters) for _ in range(PASSWORD_LENGTH))
        ctx.shell.hide(password)
        apply_secrets(ctx, [_opaque("srdp-postgres", {"replication-password": password})])
    read_secrets(ctx)


def _srdp_toml(ctx: Context) -> str:
    """Return the content of `srdp.toml`."""
    return (ctx.repo_root / "srdp.toml").read_text(encoding="utf-8")


def prepare_chart(ctx: Context) -> None:
    """Pull the chart of the run and write its values file."""
    state = ctx.store.load()
    chart = ctx.state_dir / f"chart-{state.version}"
    shutil.rmtree(chart, ignore_errors=True)
    ref = rt_values.chart_ref(_srdp_toml(ctx))
    pull = ("helm", "pull", ref, "--version", state.version, "--untar", "--untardir", str(chart))
    ctx.shell.run(Call(argv=pull, show_output=True, hold_lock=True))
    platform, backup = read_tofu(ctx, PLATFORM), read_tofu(ctx, BACKUP)
    params = rt_values.ValuesParams(
        domain=domain(state.run_id),
        version=state.version,
        bucket=platform.output("ducklake_bucket"),
        s3_host=platform.output("s3_host"),
        s3_region=platform.output("s3_region"),
        backup_bucket=backup.output("bucket"),
        backup_s3_host=backup.output("s3_host"),
        backup_s3_region=backup.output("s3_region"),
    )
    example = (chart / CHART_NAME / "values-prod.example.yaml").read_text(encoding="utf-8")
    write_private(ctx.state_dir / VALUES_FILE, rt_values.render_values(example, params))


def _helm(ctx: Context, *args: str, show_output: bool = True, limit: float = HELM_CALL_TIMEOUT) -> str:
    """Run helm on the namespace of the platform for at most `limit` seconds and return its stdout."""
    argv = ("helm", *args, "--namespace", NAMESPACE)
    env = {"KUBECONFIG": str(kubeconfig(ctx))}
    call = Call(argv=argv, env=env, timeout=limit, show_output=show_output, hold_lock=True)
    return ctx.shell.run(call)


class _Revision(BaseModel):
    """One revision of the release in an answer of helm."""

    model_config = ConfigDict(frozen=True)

    revision: int
    status: str


def _read_revisions(ctx: Context, *args: str) -> list[_Revision]:
    """Return the revisions that a helm command lists."""
    return TypeAdapter(list[_Revision]).validate_json(_helm(ctx, *args, "-o", "json", show_output=False))


def clear_release(ctx: Context) -> None:
    """Undo a change of the release that a killed helm left unfinished, because helm refuses an upgrade then.

    The release goes back to its deployed revision, or away when it has none.
    Its PersistentVolumeClaims and the Secrets of the platform stay.
    """
    unfinished = ("--pending", "--uninstalling", "--filter", f"^{RELEASE}$")
    if not TypeAdapter(list[object]).validate_json(_helm(ctx, "list", *unfinished, "-o", "json", show_output=False)):
        return
    deployed = [item.revision for item in _read_revisions(ctx, "history", RELEASE) if item.status == "deployed"]
    # Without the hooks, because the post-delete hook of Zitadel deletes the Secrets of its setup.
    if deployed:
        logger.warning("An earlier helm did not finish; the release goes back to revision %s.", max(deployed))
        _helm(ctx, "rollback", RELEASE, str(max(deployed)), "--no-hooks", "--timeout", HELM_TIMEOUT)
        return
    logger.warning("An earlier helm did not finish and no revision is deployed; the release is removed.")
    record_lb_ip(ctx)
    _helm(ctx, "uninstall", RELEASE, "--no-hooks", "--wait", "--timeout", HELM_TIMEOUT)


def _apply_crds(ctx: Context, chart: Path) -> None:
    """Apply the custom resource definitions of Traefik and wait until the API server serves them."""
    crds = str(chart / "charts" / "traefik" / "crds")
    kubectl(ctx, "apply", "--server-side", "--force-conflicts", "-f", crds)
    kubectl(ctx, "wait", "--for=condition=Established", "-f", crds, f"--timeout={CRD_TIMEOUT}")


def install(ctx: Context, layer: rt_values.Layer, limit: float = HELM_CALL_TIMEOUT) -> None:
    """Install or upgrade the release with the switches of a layer, in at most `limit` seconds of helm."""
    chart = ctx.state_dir / f"chart-{ctx.store.load().version}" / CHART_NAME
    # Helm 4.3 does not wait until the API server serves the definitions that it creates.
    _apply_crds(ctx, chart)
    _helm(
        ctx,
        *("upgrade", "--install", RELEASE, str(chart), "--reset-values"),
        *("--timeout", HELM_TIMEOUT, "-f", str(ctx.state_dir / VALUES_FILE)),
        *rt_values.layer_args(layer, chart),
        *rt_values.registry_args(_srdp_toml(ctx)),
        limit=limit,
    )


def _dig(ctx: Context, *args: str) -> list[str]:
    """Return the lines of a short dig answer, or nothing when dig fails."""
    try:
        return ctx.shell.run(Call(argv=("dig", "+short", "+time=5", "+tries=1", *args), timeout=60)).split()
    except ShellError:
        return []


def set_dns(ctx: Context, ip: str) -> None:
    """Point the records of the run at an address and wait until every name server of the zone gives it.

    Raises:
        OvhError: The records cannot be set.
        StepError: A name server does not give the address in time.
    """
    run_id = ctx.store.load().run_id
    rt_ovh.set_records(_dns_api(ctx), run_id, ip)
    name = f"auth.{domain(run_id)}"

    def answered() -> bool:
        servers = _dig(ctx, rt_ovh.DNS_ZONE, "NS")
        return bool(servers) and all(_dig(ctx, f"@{server}", name, "A") == [ip] for server in servers)

    if not poll(ctx, answered, DNS_WATCH):
        msg = f"the name servers of {rt_ovh.DNS_ZONE} do not give the new address after {DNS_WATCH.timeout:g} s"
        raise StepError(msg)


def wait_https(ctx: Context, url: str) -> None:
    """Wait until a route answers with a trusted certificate.

    Raises:
        StepError: There is no answer, a 404 of Traefik or a server error until the timeout.
    """
    status = 0

    def answers() -> bool:
        nonlocal status
        status = ctx.effects.status(url)
        return OK <= status < SERVER_ERROR and status != NOT_FOUND

    if not poll(ctx, answers, HTTPS_WATCH):
        msg = f"{url} does not work after {HTTPS_WATCH.timeout:g} s, last status {status}"
        raise StepError(msg)


def set_accounts(ctx: Context) -> None:
    """Create the roles, the service accounts and the project ID of the platform."""
    run_just(ctx, "prod-demo-accounts", str(ctx.state_dir))


def wait_rollouts(ctx: Context) -> None:
    """Wait until every Deployment of the platform is rolled out."""
    for name in kubectl(ctx, "get", "deployment", "-n", NAMESPACE, "-o", "name").split():
        kubectl(ctx, "rollout", "status", name, "-n", NAMESPACE, f"--timeout={ROLLOUT_TIMEOUT}")


def _install_platform(ctx: Context) -> None:
    """Install the login layer and the full platform, with the login client and the accounts."""
    name = domain(ctx.store.load().run_id)
    install(ctx, "auth")
    wait_https(ctx, f"https://auth.{name}/debug/healthz")
    _local_secrets(ctx, "oidc-kind", NAMESPACE, name)
    install(ctx, "full")
    set_accounts(ctx)
    _local_secrets(ctx, "oidc-kind", NAMESPACE, name)
    wait_rollouts(ctx)
    save_volumes(ctx)


def run_recorder(ctx: Context, *command: str, env: Mapping[str, str]) -> str:
    """Run a command in the environment of the recording, with the domain and the state directory of the run.

    Args:
        ctx: The context.
        command: The program and its arguments.
        env: More environment variables for the command.

    Returns:
        The stderr of the command.

    Raises:
        ShellError: The command fails.
    """
    settings = {
        "PYTHONPATH": f"{ctx.repo_root / 'projects/hr/src'}:{ctx.repo_root / 'e2e'}",
        "RESTORE_TEST_DOMAIN": domain(ctx.store.load().run_id),
        "RESTORE_TEST_STATE_DIR": str(ctx.state_dir),
    }
    uv = ("uv", "run", "--project", str(ctx.repo_root), *LOGIN_EXTRAS, "--extra", "openlineage")
    return ctx.shell.run_split(Call(argv=(*uv, *command), env=settings | dict(env)))[1]


def ensure_viewer(ctx: Context) -> None:
    """Create the test user in Zitadel and save its login in the state directory.

    Raises:
        StepError: The cluster holds no admin token of Zitadel.
    """
    pat = _secret_value(ctx, "iam-admin-pat", "pat")
    if not pat:
        msg = "Secret iam-admin-pat holds no pat"
        raise StepError(msg)
    run_recorder(ctx, "python", str(ctx.repo_root / LOGIN_SCRIPT), "ensure", env={"RESTORE_TEST_ADMIN_PAT": pat})


def check_login(ctx: Context) -> None:
    """Log in on Dagster in a browser with the test user."""
    run_recorder(ctx, "playwright", "install", "chromium", env={})
    run_recorder(ctx, "python", str(ctx.repo_root / LOGIN_SCRIPT), "login", env={})


def check_oeapi(ctx: Context) -> None:
    """Check the status codes of the OEAPI without a token, without the role and with it."""
    logger.info("OEAPI: %s", run_just(ctx, "prod-oeapi-check", str(ctx.state_dir)).strip())


def _fill_and_check(ctx: Context) -> None:
    """Create the test user, run the HR chain, and check the OEAPI and the login."""
    name = domain(ctx.store.load().run_id)
    for url in (f"https://api.{name}/persons", f"https://dagster.{name}/"):
        wait_https(ctx, url)
    ensure_viewer(ctx)
    # The login files are new.
    hide_known(ctx)
    run_chain(ctx)
    check_oeapi(ctx)
    check_login(ctx)


def up(ctx: Context, version: str, stop_after: Literal["", "network"]) -> None:
    """Build the platform on a new cluster, fill it and check it. A second call goes on where the first stopped.

    Args:
        ctx: The context.
        version: The version of the published chart.
        stop_after: `network` stops after the check of the cluster network.

    Raises:
        PhaseError: The phase does not allow `up`.
        RuntimeError: A step failed.
    """
    _begin(ctx, version)
    ctx = open_access(ctx)
    check_start(ctx)
    create_bucket(ctx)
    build_cluster(ctx)
    stamp(ctx, "cluster_built")
    create_secrets(ctx)
    prepare_chart(ctx)
    clear_release(ctx)
    # This layer switches off everything else, also what an earlier `up` installed.
    if not has_service(ctx):
        install(ctx, "traefik")
    ip = guard_network(ctx)
    save_volumes(ctx)
    stamp(ctx, "network_checked")
    if stop_after == "network":
        logger.info("The network is checked. Run restore-test-up again to go on, or restore-test-down.")
        return
    set_dns(ctx, ip)
    _install_platform(ctx)
    _fill_and_check(ctx)
    stamp(ctx, "up_ended")
    save(ctx, phase=Phase.UP)
    logger.info("The platform is up.")


# Down


def _attempt(name: str, step: Callable[[], None]) -> list[str]:
    """Run a step and return its failure, if any, so that the next steps still run."""
    try:
        step()
    except Exception as err:
        logger.exception("Step failed: %s", name)
        return [f"{name}: {type(err).__name__}: {err}"]
    logger.info("Step done: %s", name)
    return []


def _platform_used(ctx: Context) -> bool:
    """Tell whether the run has or had platform resources; an unreadable tofu state counts as yes."""
    state = ctx.store.load()
    if state.cluster_ids or state.creating:
        return True
    try:
        return bool(read_tofu(ctx, PLATFORM).resources)
    except (ShellError, StepError) as err:
        logger.warning("Cannot read the tofu state of the platform: %s", err)
        return True


def _delete_state(ctx: Context, state_file: str) -> None:
    """Delete a local tofu state and its backup copy."""
    for name in (state_file, f"{state_file}.backup"):
        (ctx.settings.config_dir / name).unlink(missing_ok=True)


def _remove_backup(ctx: Context) -> None:
    """Destroy the backup bucket and delete its local tofu state."""
    destroy_root(ctx, BACKUP)
    _delete_state(ctx, BACKUP.state_file)


def _check_region(ctx: Context) -> None:
    """Check that nothing is left in the region of the cluster.

    Raises:
        OvhError: Something is left, or the region cannot be read.
    """
    left = rt_ovh.in_use(read_region(ctx))
    if left:
        msg = f"{KUBE_REGION} still holds: {', '.join(left)}"
        raise OvhError(msg)


def _check_snapshot(ctx: Context, before: rt_ovh.Snapshot) -> None:
    """Check that the project has the same clusters, networks, users and buckets as before the run.

    Raises:
        OvhError: Something differs, or the project cannot be read, until the timeout.
    """
    changes: list[str] = []

    def equal() -> bool:
        nonlocal changes
        try:
            changes = rt_ovh.snapshot_changes(before, rt_ovh.read_snapshot(demo_api(ctx), demo_project(ctx)))
        except OvhError as err:
            changes = [str(err)]
        return not changes

    if not poll(ctx, equal, SNAPSHOT_WATCH):
        msg = f"the project differs from {BEFORE_FILE}: {'; '.join(changes)}"
        raise OvhError(msg)


def _remove_access(ctx: Context) -> None:
    """Remove the client, check that it cannot log in and delete the state directory.

    Raises:
        ShellError: tofu fails.
        StepError: The old client still gets a token, or the login cannot be checked.
    """
    client_id, client_secret = ctx.settings.client_id, ctx.settings.client_secret
    destroy_root(ctx, ACCESS)
    (ctx.settings.config_dir / CLIENT_FILE).unlink(missing_ok=True)

    def refused() -> bool:
        if client_id is None or client_secret is None:
            return True
        try:
            ctx.effects.connect(client_id, client_secret)
        except OvhError as err:
            return err.status in CLIENT_REFUSED
        return False

    if not poll(ctx, refused, ACCESS_WATCH):
        msg = "the old client still works, or its login cannot be checked"
        raise StepError(msg)
    _delete_state(ctx, ACCESS.state_file)
    shutil.rmtree(ctx.state_dir)


def down(ctx: Context) -> None:
    """Remove everything of the run, from every phase, and the client and the state directory last.

    Every step runs, also after a failure of an earlier one.

    Raises:
        StepError: A step failed or something is left. The client and the state directory stay.
    """
    state = ctx.store.load()
    require(Command.DOWN, state)
    save(ctx, phase=Phase.DOWN_STARTED)
    before = load_before(ctx)
    has_backup = (ctx.settings.config_dir / BACKUP.state_file).exists()
    has_platform = _platform_used(ctx)
    failures: list[str] = []
    if before or has_backup or has_platform:
        # Also with a client file, because an earlier `down` can have removed the policy or the client.
        try:
            ctx = open_access(ctx)
        except (ShellError, StepError) as err:
            logger.warning("Cannot renew the client: %s", err)
            failures.append(f"access: {err}")
    if has_platform:
        failures += _attempt("cluster", partial(destroy_cluster, ctx))
    if state.run_id:
        failures += _attempt("DNS records", lambda: rt_ovh.remove_records(_dns_api(ctx), state.run_id))
    if has_backup:
        failures += _attempt("backup bucket", partial(_remove_backup, ctx))
    if before or has_platform:
        failures += _attempt("region", partial(_check_region, ctx))
    if before:
        failures += _attempt("project", partial(_check_snapshot, ctx, before))
    elif has_platform or has_backup:
        logger.warning("%s is missing, so users and buckets are not compared.", BEFORE_FILE)
    if failures:
        raise StepError("; ".join(failures))
    _remove_access(ctx)
    logger.info("Everything of the run is gone.")
