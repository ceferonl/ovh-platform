# SPDX-License-Identifier: MPL-2.0
"""Drive OpenTofu, kubectl and the OVHcloud API for the cluster of the recovery test."""

import logging
import re
import shutil
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx
import rt_lake
import rt_ovh
from pydantic import BaseModel, ConfigDict, JsonValue, SecretStr, TypeAdapter, ValidationError
from rt_login import VIEWER_FILE
from rt_ovh import OvhError, Region, Watch
from rt_secrets import SECRETS_FILE, SavedSecret, load_saved, names_to_save, values_of
from rt_shell import Call, Settings, Shell, ShellError, read_secret_values
from rt_state import RunState, StateStore, write_private

from srdp.setup.padc_lake import LakeSettings

logger = logging.getLogger(__name__)

NAMESPACE = "srdp"
TRAEFIK_SERVICE = "srdp-traefik"
KUBE_REGION = "GRA11"
STATE_KEY = "srdp-hhs/restore-test.tfstate"
KUBECONFIG_FILE = "kubeconfig.yaml"
BEFORE_FILE = "before.json"
DEV_NETWORKS_FILE = "dev-networks.json"
ACCOUNTS_FILE = "zitadel-service-accounts-kind.secrets"
LOGIN_FILES = (ACCOUNTS_FILE, VIEWER_FILE)
CLUSTER_ADDRESS = "ovh_cloud_project_kube.srdp"
CLUSTER_TYPE = "ovh_cloud_project_kube"
BUCKET_TYPE = "ovh_cloud_storage_object_bucket"
HELM_PREFIX = "helm_release."
NAME_IN_ROOT = re.compile(r'^resource "ovh_cloud_project_kube" "srdp" \{[^}]*?^\s*name\s*=\s*"([^"$]+)"', re.MULTILINE)
# The provider saves the ID of a new cluster only when it is READY, but names it in this error.
NAME_IN_ERROR = re.compile(r"waiting\s+kube\s+(\S+)\s+to\s+be\s+READY")
HTTP_TIMEOUT = 60
# Longer than the timeouts of the provider, because a killed tofu does not save its state.
CHANGE_TIMEOUT = 7200
READ_TIMEOUT = 900
KUBECTL_TIMEOUT = 1200
# kubectl gives these messages before a request arrives, and also when the answer on a request is lost.
LOST_CONNECTION = ("Unable to connect to the server", "connection refused", "was refused - did you specify")
DIAL_RETRIES = 4
DIAL_PAUSE = 10
TOFU_CHANGE = ("-auto-approve", "-input=false", "-no-color")

READY_WATCH = Watch(timeout=60, interval=20)
LB_IP_WATCH = Watch(timeout=900, interval=10)
LB_GONE_WATCH = Watch(timeout=300, interval=10)
VLAN_WATCH = Watch(timeout=300, interval=15)
RETRY_WATCH = Watch(timeout=300, interval=15)
CLEAN_WATCH = Watch(timeout=900, interval=15)
CLUSTER_GONE_WATCH = Watch(timeout=1800, interval=15)


class StepError(RuntimeError):
    """A step of a phase cannot run or did not reach its goal."""


def _connect(client_id: SecretStr, client_secret: SecretStr) -> rt_ovh.Api:
    """Return the OVHcloud API for a client."""
    return rt_ovh.login(httpx.Client(timeout=HTTP_TIMEOUT), client_id, client_secret)


def _http_status(url: str) -> int:
    """Return the status of an anonymous GET, or 0 when there is no answer over a trusted connection."""
    try:
        return httpx.get(url, timeout=HTTP_TIMEOUT).status_code
    except httpx.HTTPError:
        return 0


def _now() -> datetime:
    """Return the current time in UTC."""
    return datetime.now(UTC)


class Effects(BaseModel):
    """Calls that reach outside this process without a subprocess."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    connect: Callable[[SecretStr, SecretStr], rt_ovh.Api] = _connect
    status: Callable[[str], int] = _http_status
    empty: Callable[[LakeSettings], int] = rt_lake.empty_lake
    empty_versions: Callable[[LakeSettings], int] = rt_lake.empty_versions
    open_store: Callable[[LakeSettings], rt_lake.Store] = rt_lake.open_store
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], datetime] = _now
    which: Callable[[str], str | None] = shutil.which


class Context(BaseModel):
    """What every step of a phase needs."""

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    settings: Settings
    shell: Shell
    store: StateStore
    state_dir: Path
    repo_root: Path
    effects: Effects = Effects()


def hide_known(ctx: Context) -> None:
    """Mask every setting, every known load balancer address, every saved Secret and the logins in the log."""
    values = [value.get_secret_value() for _, value in ctx.settings if isinstance(value, SecretStr)]
    ctx.shell.hide(*values, *ctx.store.load().lb_ips)
    path = ctx.state_dir / SECRETS_FILE
    if path.exists():
        ctx.shell.hide(*values_of(load_saved(path.read_text(encoding="utf-8"))))
    for login in (ctx.state_dir / name for name in LOGIN_FILES):
        if login.exists():
            ctx.shell.hide(*read_secret_values(login))


def save(ctx: Context, **changes: object) -> RunState:
    """Save the state with these fields changed and return it."""
    state = ctx.store.load().model_copy(update=changes)
    ctx.store.save(state)
    return state


def stamp(ctx: Context, name: str) -> None:
    """Save the current time under a name, unless the name has a time."""
    stamps = ctx.store.load().stamps
    save(ctx, stamps={name: ctx.effects.now()} | stamps)


def _is_lost(err: ShellError) -> bool:
    """Tell whether kubectl failed because it lost the connection to the API server."""
    return any(text in str(err) for text in LOST_CONNECTION)


def poll(ctx: Context, done: Callable[[], bool], watch: Watch) -> bool:
    """Call a check until it returns True, and return False when it does not in time.

    A check that loses the connection to the API server counts as not done.
    It must use `kubectl_once`, because `kubectl` adds waits of its own.

    Raises:
        ShellError: A command of the check fails in another way.
    """

    def checked() -> bool:
        try:
            return done()
        except ShellError as err:
            if not _is_lost(err):
                raise
            logger.warning("The API server of the test cluster cannot be reached, checking again.")
            return False

    waited = 0.0
    while not checked():
        if waited >= watch.timeout:
            return False
        ctx.effects.sleep(watch.interval)
        waited += watch.interval
    return True


def demo_project(ctx: Context) -> str:
    """Return the ID of the demo project."""
    return ctx.settings.demo_project.get_secret_value()


def _client(ctx: Context) -> tuple[SecretStr, SecretStr]:
    """Return the ID and the secret of the client of the test.

    Raises:
        StepError: The client does not exist yet.
    """
    client_id, client_secret = ctx.settings.client_id, ctx.settings.client_secret
    if client_id is None or client_secret is None:
        msg = "no client of the recovery test, run restore-test-up first"
        raise StepError(msg)
    return client_id, client_secret


def demo_api(ctx: Context) -> rt_ovh.Api:
    """Return the API with a new token of the client of the test."""
    return ctx.effects.connect(*_client(ctx))


# OpenTofu


class Root(BaseModel):
    """One OpenTofu root; without `state_file` its state is in the S3 backend."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    path: str
    state_file: str = ""
    lake_outputs: tuple[str, str, str] = ("bucket", "access_key_id", "secret_access_key")


PLATFORM = Root(
    name="platform",
    path="deploy/opentofu/ovhcloud",
    lake_outputs=("ducklake_bucket", "ducklake_writer_access_key_id", "ducklake_writer_secret_access_key"),
)
BACKUP = Root(name="bucket", path="deploy/opentofu/ovhcloud/restore-test", state_file="ovhcloud-restore-test.tfstate")
ACCESS = Root(
    name="access",
    path="deploy/opentofu/ovhcloud/restore-test/access",
    state_file="ovhcloud-restore-test-access.tfstate",
)


class _Shown(BaseModel):
    """Part of the answer of `tofu show -json`; unknown keys are ignored."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)


class Resource(_Shown):
    """One resource in a tofu state."""

    address: str
    type: str
    values: dict[str, JsonValue] = {}


class _Module(_Shown):
    resources: tuple[Resource, ...] = ()
    child_modules: tuple["_Module", ...] = ()

    def all_resources(self) -> tuple[Resource, ...]:
        """Return the resources of this module and of its child modules."""
        return self.resources + tuple(item for child in self.child_modules for item in child.all_resources())


class _Output(_Shown):
    value: JsonValue = None
    sensitive: bool = False


class _Values(_Shown):
    outputs: dict[str, _Output] = {}
    root_module: _Module = _Module()


class _Show(_Shown):
    values: _Values = _Values()


class TofuState(BaseModel):
    """Resources and text outputs of one tofu state."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    resources: tuple[Resource, ...]
    outputs: dict[str, SecretStr]

    def output(self, name: str) -> str:
        """Return the value of an output.

        Raises:
            StepError: The state does not hold the output.
        """
        if name not in self.outputs:
            msg = f"the tofu state holds no output {name}"
            raise StepError(msg)
        return self.outputs[name].get_secret_value()


def _tofu(ctx: Context, root: Root, *args: str) -> str:
    """Run tofu in a root, with an own data directory and only the credentials of that root."""
    changes = args[0] in {"apply", "destroy"}
    env = {
        "OVH_ENDPOINT": "ovh-eu",
        "TF_DATA_DIR": str(ctx.state_dir / f"tofu-{root.name}"),
        "TF_VAR_service_name": demo_project(ctx),
    }
    if root == ACCESS:
        login = (ctx.settings.admin_id, ctx.settings.admin_secret)
    elif changes:
        login = _client(ctx)
    else:
        login = None
    if login:
        env |= {"OVH_CLIENT_ID": login[0].get_secret_value(), "OVH_CLIENT_SECRET": login[1].get_secret_value()}
    if root == PLATFORM:
        env |= {
            "TF_VAR_kube_region": KUBE_REGION,
            "AWS_ACCESS_KEY_ID": ctx.settings.state_key_id.get_secret_value(),
            "AWS_SECRET_ACCESS_KEY": ctx.settings.state_secret.get_secret_value(),
        }
    argv = ("tofu", f"-chdir={ctx.repo_root / root.path}", *args)
    timeout = CHANGE_TIMEOUT if changes else READ_TIMEOUT
    # The output of an apply holds new access key IDs and the client ID, which nothing masks yet.
    shown = args[0] == "destroy"
    return ctx.shell.run(Call(argv=argv, env=env, timeout=timeout, show_output=shown, hold_lock=True))


def _init(ctx: Context, root: Root) -> None:
    """Point a root at its own state."""
    config = ctx.settings.config_dir
    if root.state_file:
        backend = (f"-backend-config=path={config / root.state_file}",)
    else:
        backend = (f"-backend-config={config / 'ovhcloud-backend.hcl'}", f"-backend-config=key={STATE_KEY}")
    _tofu(ctx, root, "init", "-reconfigure", "-input=false", "-no-color", *backend)


def _no_lock(root: Root) -> tuple[str, ...]:
    """Return the arguments that ignore a lock in the S3 backend.

    A killed tofu leaves that lock behind. The lock of `run.py` lasts as long as the tofu that it started.
    """
    return () if root.state_file else ("-lock=false",)


def read_tofu(ctx: Context, root: Root) -> TofuState:
    """Return the state of a root and mask its sensitive outputs in the log.

    Raises:
        ShellError: tofu fails.
        StepError: The answer has another shape.
    """
    _init(ctx, root)
    try:
        values = _Show.model_validate_json(_tofu(ctx, root, "show", "-json")).values
    except ValidationError:
        msg = f"cannot read the tofu state of {root.name}"
        raise StepError(msg) from None
    texts = {name: item for name, item in values.outputs.items() if isinstance(item.value, str)}
    ctx.shell.hide(*(str(item.value) for item in texts.values() if item.sensitive))
    outputs = {name: SecretStr(str(item.value)) for name, item in texts.items()}
    return TofuState(resources=values.root_module.all_resources(), outputs=outputs)


def apply_root(ctx: Context, root: Root) -> None:
    """Run `tofu apply` in a root."""
    _init(ctx, root)
    _tofu(ctx, root, "apply", *TOFU_CHANGE, *_no_lock(root))


def lake_settings(state: TofuState, root: Root) -> LakeSettings:
    """Return the bucket of a root with the key of its owner."""
    bucket, key_id, secret = (state.output(name) for name in root.lake_outputs)
    return LakeSettings(bucket, f"https://{state.output('s3_host')}", state.output("s3_region"), key_id, secret)


def _empty_bucket(ctx: Context, root: Root, state: TofuState) -> str:
    """Empty the bucket of a root and return the failure, or an empty text."""
    has_bucket = any(item.type == BUCKET_TYPE for item in state.resources)
    if not has_bucket or not {*root.lake_outputs, "s3_host", "s3_region"} <= state.outputs.keys():
        return ""
    bucket = lake_settings(state, root)
    # The key of the data bucket has no right to versions, and that bucket keeps none.
    empty = ctx.effects.empty_versions if root == BACKUP else ctx.effects.empty

    def probe() -> None:
        empty(bucket)

    try:
        rt_lake.wait_for_key(probe, ctx.effects.sleep)
    except Exception as err:
        logger.exception("The bucket of root %s is not empty.", root.name)
        return f"cannot empty the bucket of root {root.name}: {type(err).__name__}: {err}"
    return ""


def destroy_root(ctx: Context, root: Root, *extra: str) -> None:
    """Empty the bucket of a root and run `tofu destroy`.

    The Helm releases leave the state first, so the destroy needs no API server.
    When the bucket cannot be emptied, only the cluster goes, because a retry needs the S3 key.

    Raises:
        ShellError: tofu fails.
        StepError: The bucket cannot be emptied.
    """
    state = read_tofu(ctx, root)
    releases = [item.address for item in state.resources if item.address.startswith(HELM_PREFIX)]
    if releases:
        _tofu(ctx, root, "state", "rm", *_no_lock(root), *releases)
    problem = _empty_bucket(ctx, root, state)
    if not problem:
        _tofu(ctx, root, "destroy", *TOFU_CHANGE, *_no_lock(root), *extra)
        return
    if root == PLATFORM:
        _tofu(ctx, root, "destroy", *TOFU_CHANGE, *_no_lock(root), *extra, f"-target={CLUSTER_ADDRESS}")
    raise StepError(problem)


# Kubernetes


class _CsiSource(_Shown):
    volumeHandle: str  # noqa: N815


class _VolumeSpec(_Shown):
    csi: _CsiSource | None = None


class _Volume(_Shown):
    spec: _VolumeSpec


class _VolumeList(_Shown):
    items: tuple[_Volume, ...]


class _Ingress(_Shown):
    ip: str = ""


class _LoadBalancerStatus(_Shown):
    ingress: tuple[_Ingress, ...] | None = None


class _ServiceStatus(_Shown):
    loadBalancer: _LoadBalancerStatus = _LoadBalancerStatus()  # noqa: N815


class _Service(_Shown):
    status: _ServiceStatus = _ServiceStatus()


def kubeconfig(ctx: Context) -> Path:
    """Return the path of the kubeconfig of the test cluster."""
    return ctx.state_dir / KUBECONFIG_FILE


def kubectl_once(ctx: Context, *args: str, stdin: bytes | None = None) -> str:
    """Run kubectl one time on the test cluster and return its stdout."""
    env = {"KUBECONFIG": str(kubeconfig(ctx))}
    call = Call(argv=("kubectl", *args), stdin=stdin, env=env, timeout=KUBECTL_TIMEOUT)
    return ctx.shell.run(call)


def redial[T](ctx: Context, run: Callable[[], T]) -> T:
    """Call a function that runs kubectl, and call it again when kubectl loses the connection.

    The server can have done the work of the lost attempt, so the command must be safe to repeat.

    Raises:
        ShellError: kubectl fails, or loses the connection in every attempt.
    """
    for _ in range(DIAL_RETRIES):
        try:
            return run()
        except ShellError as err:
            if not _is_lost(err):
                raise
            logger.warning("The API server of the test cluster cannot be reached, trying again.")
        ctx.effects.sleep(DIAL_PAUSE)
    return run()


def kubectl(ctx: Context, *args: str, stdin: bytes | None = None) -> str:
    """Run kubectl on the test cluster and return its stdout.

    A command that loses the connection runs again, so it must be safe to repeat.

    Raises:
        ShellError: kubectl fails, or loses the connection in every attempt.
    """
    return redial(ctx, lambda: kubectl_once(ctx, *args, stdin=stdin))


class _SecretName(_Shown):
    name: str


class _LiveSecret(_Shown):
    metadata: _SecretName
    type: str
    data: dict[str, SecretStr] = {}


def read_secrets(ctx: Context) -> list[SavedSecret]:
    """Return the Secrets in the cluster that a restore needs, and mask their values in the log."""
    listed = names_to_save((ctx.repo_root / "deploy" / "secrets.toml").read_text(encoding="utf-8"))
    answers = [
        kubectl(ctx, "get", "secret", name, "-n", NAMESPACE, "--ignore-not-found", "-o", "json") for name in listed
    ]
    live = [_LiveSecret.model_validate_json(text) for text in answers if text.strip()]
    found = [SavedSecret(name=item.metadata.name, type=item.type, data=item.data) for item in live]
    ctx.shell.hide(*values_of(found))
    absent = sorted(set(listed) - {item.name for item in found})
    logger.info("Read %d Secrets. Not in the cluster: %s.", len(found), ", ".join(absent) or "none")
    return found


def save_volumes(ctx: Context) -> None:
    """Add the volume of every PersistentVolume to the state."""
    volumes = _VolumeList.model_validate_json(kubectl(ctx, "get", "pv", "-o", "json"))
    handles = [item.spec.csi.volumeHandle for item in volumes.items if item.spec.csi]
    save(ctx, volume_ids=tuple(dict.fromkeys([*ctx.store.load().volume_ids, *handles])))


def _read_service(ctx: Context, run: Callable[..., str] = kubectl) -> _Service | None:
    """Return the Traefik Service, or None when it does not exist; a check in a poll passes `kubectl_once`."""
    text = run(ctx, "get", "svc", TRAEFIK_SERVICE, "-n", NAMESPACE, "--ignore-not-found", "-o", "json")
    return _Service.model_validate_json(text) if text.strip() else None


def has_service(ctx: Context) -> bool:
    """Tell whether the Traefik Service exists."""
    return _read_service(ctx) is not None


def record_lb_ip(ctx: Context, run: Callable[..., str] = kubectl) -> str:
    """Save and mask the public address of the Traefik Service and return it, or an empty text."""
    service = _read_service(ctx, run)
    ingress = (service.status.loadBalancer.ingress or ()) if service else ()
    ip = next((item.ip for item in ingress if item.ip), "")
    if ip:
        ctx.shell.hide(ip)
        save(ctx, lb_ips=tuple(dict.fromkeys([*ctx.store.load().lb_ips, ip])))
    return ip


# Cluster


class _OwnCluster(BaseModel):
    """The cluster in the tofu state of the test."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    region: str
    kubeconfig: SecretStr


def _own_cluster(state: TofuState) -> _OwnCluster | None:
    """Return the cluster in a tofu state, also one whose creation did not finish."""
    for item in state.resources:
        values = {key: value for key, value in item.values.items() if isinstance(value, str)}
        if item.type == CLUSTER_TYPE and values.get("id"):
            text = SecretStr(values.get("kubeconfig", ""))
            return _OwnCluster(id=values["id"], region=values.get("region", ""), kubeconfig=text)
    return None


def load_before(ctx: Context) -> rt_ovh.Snapshot | None:
    """Return the snapshot from before the run, or None when there is none."""
    path = ctx.state_dir / BEFORE_FILE
    return rt_ovh.Snapshot.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None


def _save_cluster_id(ctx: Context, cluster_id: str) -> None:
    """Add a cluster to the clusters of the run."""
    save(ctx, cluster_ids=tuple(dict.fromkeys([*ctx.store.load().cluster_ids, cluster_id])))


def record_cluster(ctx: Context, state: TofuState) -> str:
    """Save the ID of the cluster in the own tofu state and write its kubeconfig.

    Args:
        ctx: The context.
        state: The tofu state of the platform.

    Returns:
        The cluster ID, or an empty text without a cluster.

    Raises:
        OvhError: The cluster is in another region, or existed before the run.
    """
    path = kubeconfig(ctx)
    cluster = _own_cluster(state)
    if cluster is None:
        path.unlink(missing_ok=True)
        return ""
    # An unfinished cluster can have no region in the state, and `down` must be able to remove it.
    if cluster.region not in {"", KUBE_REGION}:
        msg = f"refuse: cluster {cluster.id} is in {cluster.region}, not in {KUBE_REGION}"
        raise OvhError(msg)
    before = load_before(ctx)
    if before and cluster.id in before.clusters:
        msg = f"refuse: cluster {cluster.id} existed before this run"
        raise OvhError(msg)
    _save_cluster_id(ctx, cluster.id)
    save(ctx, creating=False, created_id="")
    if cluster.kubeconfig.get_secret_value():
        write_private(path, cluster.kubeconfig.get_secret_value())
    else:
        path.unlink(missing_ok=True)
    return cluster.id


def cluster_name(repo_root: Path) -> str:
    """Return the name that the platform root gives its cluster.

    Raises:
        StepError: The root holds no literal name.
    """
    found = NAME_IN_ROOT.search((repo_root / PLATFORM.path / "cluster.tf").read_text(encoding="utf-8"))
    if found is None:
        msg = f"cannot read the name of the cluster in {PLATFORM.path}/cluster.tf"
        raise StepError(msg)
    return found[1]


def find_half_cluster(ctx: Context) -> str:
    """Find a cluster whose creation did not finish, so that the tofu state does not hold it, and save its ID.

    A cluster that the state already names goes first.
    After a refusal, only a cluster that the provider named is accepted.

    Returns:
        The cluster ID, or an empty text when no creation is open, when the project has no new cluster,
        or when it only has a part of the clusters that were refused before.

    Raises:
        OvhError: The new clusters are not exactly the one that the platform root creates, or cannot be read.
        StepError: The snapshot from before the run is missing.
    """
    state = ctx.store.load()
    if not state.creating:
        return ""
    before = load_before(ctx)
    if before is None:
        msg = f"cannot look for an unfinished cluster: {BEFORE_FILE} is missing"
        raise StepError(msg)
    clusters = rt_ovh.read_clusters(demo_api(ctx), demo_project(ctx))
    new = [item for item in clusters if item.id not in before.clusters]
    if not new:
        return ""
    recorded = [item.id for item in new if item.id in state.cluster_ids]
    if recorded:
        return recorded[-1]
    listed = ", ".join(f"{item.id} ({item.name} {item.region} {item.status})" for item in new)
    ids = {item.id for item in new}
    if ids < set(state.refused_ids) and state.created_id not in ids:
        logger.warning(
            "Refused before and not deleted, because they can be of somebody else: %s. "
            "Delete a cluster of this run by hand, because it costs money.",
            listed,
        )
        return ""
    name = cluster_name(ctx.repo_root)
    allowed = {state.created_id} if state.created_id or state.refused_ids else ids
    fits = [item.id for item in new if (item.name, item.region) == (name, KUBE_REGION) and item.id in allowed]
    if len(new) > 1 or not fits:
        save(ctx, refused_ids=tuple(sorted(ids | set(state.refused_ids))))
        wanted = f"one cluster {state.created_id or name} in {KUBE_REGION}"
        msg = f"refuse: expected {wanted}, but the new clusters are {listed}; delete the one of this run by hand"
        raise OvhError(msg)
    _save_cluster_id(ctx, fits[0])
    return fits[0]


def _record_failed_apply(ctx: Context, error: str) -> None:
    """Record the cluster of an apply that failed; a problem is only logged, because `down` looks again."""
    named = NAME_IN_ERROR.search(error)
    if named:
        save(ctx, created_id=named[1])
    try:
        cluster_id = record_cluster(ctx, read_tofu(ctx, PLATFORM)) or find_half_cluster(ctx)
    except (ShellError, StepError, OvhError) as err:
        logger.warning("Cannot record the cluster of the failed apply: %s", err)
        return
    if cluster_id:
        logger.warning("Cluster %s still exists and costs money. restore-test-down removes it.", cluster_id)


def build_cluster(ctx: Context) -> None:
    """Create the cluster and the data bucket, and record the cluster ID also after a failure.

    Raises:
        ShellError: tofu fails.
        StepError: The state holds no kubeconfig afterwards.
    """
    save(ctx, creating=True, created_id="", refused_ids=())
    try:
        apply_root(ctx, PLATFORM)
    except ShellError as err:
        _record_failed_apply(ctx, str(err))
        raise
    record_cluster(ctx, read_tofu(ctx, PLATFORM))
    if not kubeconfig(ctx).exists():
        msg = "the tofu state holds no kubeconfig of the cluster"
        raise StepError(msg)


def read_region(ctx: Context) -> Region:
    """Return what the region of the cluster holds."""
    return rt_ovh.read_region(demo_api(ctx), demo_project(ctx), KUBE_REGION)


def clear_region(ctx: Context, watch: Watch, kinds: Literal["all", "loadbalancers"] = "all") -> None:
    """Delete the resources of the run again and again until the region lists none.

    Args:
        ctx: The context.
        watch: The timeout and interval.
        kinds: Delete every kind, or only the load balancers.

    Raises:
        OvhError: A resource is left, or the region cannot be read, when the timeout passes.
    """
    api, project = demo_api(ctx), demo_project(ctx)
    reason = ""

    def cleared() -> bool:
        nonlocal reason
        state = ctx.store.load()
        try:
            own = rt_ovh.removable(rt_ovh.read_region(api, project, KUBE_REGION), state)
            if kinds == "loadbalancers":
                own = Region(name=own.name, loadbalancers=own.loadbalancers)
            left = rt_ovh.in_use(own)
            if not left:
                return True
            reason = ", ".join(left)
            rt_ovh.remove(api, project, own, state)
        except OvhError as err:
            reason = str(err)
        return False

    if not poll(ctx, cleared, watch):
        msg = f"resources of the run are left after {watch.timeout:g} s: {reason}"
        raise OvhError(msg)


def _service_is_gone(ctx: Context) -> bool:
    """Tell whether the Traefik Service and its load balancer are both gone; a failed read counts as no."""
    try:
        if _read_service(ctx, kubectl_once):
            return False
        return not rt_ovh.removable(read_region(ctx), ctx.store.load()).loadbalancers
    except (ShellError, OvhError) as err:
        logger.warning("Cannot check the load balancer: %s", err)
        return False


def _release_lb(ctx: Context, *, reachable: bool) -> None:
    """Remove the load balancer through its Service, and through the API when that does not work.

    A failure is only logged, because the cleanup of the region comes later and reports what is left.
    """
    try:
        if reachable:
            record_lb_ip(ctx)
            kubectl(ctx, "delete", "svc", TRAEFIK_SERVICE, "-n", NAMESPACE, "--ignore-not-found", "--wait=false")
            if poll(ctx, lambda: _service_is_gone(ctx), LB_GONE_WATCH):
                return
    except ShellError as err:
        logger.warning("Cannot delete the Service %s: %s", TRAEFIK_SERVICE, err)
    try:
        clear_region(ctx, LB_GONE_WATCH, "loadbalancers")
    except OvhError as err:
        logger.warning("The load balancer is still there: %s", err)


def _vlan_problem(ctx: Context, cluster_id: str) -> str:
    """Return why the network of the cluster cannot stay, or an empty text."""
    before = load_before(ctx)
    if before is None:
        return f"cannot check the VLAN: {BEFORE_FILE} is missing"
    stored = (ctx.state_dir / DEV_NETWORKS_FILE).read_text(encoding="utf-8")
    forbidden = rt_ovh.dev_vlans(before, TypeAdapter(tuple[rt_ovh.Network, ...]).validate_json(stored))
    problem = ""

    def checked() -> bool:
        nonlocal problem
        try:
            networks = rt_ovh.read_networks(demo_api(ctx), demo_project(ctx))
            conflict = rt_ovh.vlan_conflict(networks, cluster_id, forbidden)
        except OvhError as err:
            problem = str(err)
            return False
        problem = f"network {conflict.name} uses VLAN {conflict.vlan} of dev" if conflict else ""
        return True

    poll(ctx, checked, VLAN_WATCH)
    return problem


def guard_network(ctx: Context) -> str:
    """Wait for the load balancer address and check the VLAN of the cluster network.

    With a VLAN of dev, or one that stays unknown, the Service, the gateway and the network go at once.

    Returns:
        The public address of the load balancer.

    Raises:
        StepError: The state holds no cluster, or the address does not come.
        OvhError: The network uses a VLAN of dev, or its VLAN stays unknown.
    """
    cluster_ids = ctx.store.load().cluster_ids
    if not cluster_ids:
        msg = "the state holds no cluster"
        raise StepError(msg)
    ip = ""

    def addressed() -> bool:
        nonlocal ip
        ip = record_lb_ip(ctx, kubectl_once)
        return bool(ip)

    if not poll(ctx, addressed, LB_IP_WATCH):
        msg = f"Service {TRAEFIK_SERVICE} has no address after {LB_IP_WATCH.timeout:g} s"
        raise StepError(msg)
    problem = _vlan_problem(ctx, cluster_ids[-1])
    if problem:
        _release_lb(ctx, reachable=True)
        try:
            clear_region(ctx, CLEAN_WATCH)
        except OvhError as err:
            problem += f"; {err}"
        raise OvhError(problem)
    return ip


def _api_answers(ctx: Context) -> bool:
    """Tell whether the API server of the test cluster answers."""

    def ready() -> bool:
        try:
            kubectl_once(ctx, "get", "--raw=/readyz", "--request-timeout=20s")
        except ShellError:
            return False
        return True

    return kubeconfig(ctx).exists() and poll(ctx, ready, READY_WATCH)


def _stop_writers(ctx: Context) -> None:
    """Delete the Deployments and Jobs, so that no run writes to the data bucket while it is emptied."""
    try:
        kubectl(ctx, "delete", "deployment,job", "--all", "-n", NAMESPACE, "--ignore-not-found", "--wait=false")
    except ShellError as err:
        logger.warning("Cannot stop the workloads: %s", err)


def _destroy_platform(ctx: Context) -> list[str]:
    """Destroy the platform root in at most two attempts, and return the failures when both fail.

    The second attempt skips the refresh, which fails on a cluster that is broken or half built.
    """
    failures: list[str] = []
    for extra in ((), ("-refresh=false",)):
        try:
            destroy_root(ctx, PLATFORM, *extra)
        except (ShellError, StepError) as err:
            logger.warning("tofu destroy of the platform failed: %s", err)
            failures.append(str(err))
        else:
            return []
        if not extra:
            try:
                clear_region(ctx, RETRY_WATCH)
            except OvhError as err:
                logger.warning("The cleanup before the second attempt failed: %s", err)
                failures.append(str(err))
    return failures


def _delete_half_cluster(ctx: Context) -> None:
    """Delete a cluster of the run that the tofu state does not hold, and wait until it is gone.

    Raises:
        OvhError: The cluster is not clearly of this run, or it is still there after the timeout.
    """
    cluster_id = find_half_cluster(ctx)
    if not cluster_id:
        return
    api, project = demo_api(ctx), demo_project(ctx)
    reason = "it is being deleted"

    def gone() -> bool:
        nonlocal reason
        try:
            return rt_ovh.delete_cluster(api, project, cluster_id, ctx.store.load())
        except OvhError as err:
            reason = str(err)
            return False

    if not poll(ctx, gone, CLUSTER_GONE_WATCH):
        msg = f"cluster {cluster_id} is still there after {CLUSTER_GONE_WATCH.timeout:g} s: {reason}"
        raise OvhError(msg)
    # From here on, a new cluster with the same name is of somebody else.
    save(ctx, creating=False, created_id="")


def _unknown_balancers(ctx: Context) -> list[str]:
    """Return a line with the manual step for each load balancer that has no known address of the run."""
    try:
        region = read_region(ctx)
    except OvhError as err:
        logger.warning("Cannot list the load balancers: %s", err)
        return []
    known = rt_ovh.removable(region, ctx.store.load()).loadbalancers
    return [
        f"load balancer {item.id} in {region.name} has no address that this run saved: "
        "check it in the OVHcloud control panel, delete it there by hand and run restore-test-down again"
        for item in region.loadbalancers
        if item not in known
    ]


def destroy_cluster(ctx: Context) -> None:
    """Destroy the cluster and the data bucket of the run, with everything that MKS leaves behind.

    The cluster comes from the own state key `STATE_KEY`.
    `record_cluster` refuses one in another region, and one that is in the snapshot from before the run.

    Raises:
        OvhError: The cluster is refused, or a half created one cannot be deleted; tofu destroys nothing then.
        ShellError: The tofu state or the volumes cannot be read; nothing is destroyed then.
        StepError: Both destroy attempts failed, or the region stays in use.
    """
    cluster_id = record_cluster(ctx, read_tofu(ctx, PLATFORM))
    if not cluster_id:
        _delete_half_cluster(ctx)
    reachable = bool(cluster_id) and _api_answers(ctx)
    if reachable:
        save_volumes(ctx)
        _stop_writers(ctx)
    _release_lb(ctx, reachable=reachable)
    failures = _destroy_platform(ctx)
    try:
        clear_region(ctx, CLEAN_WATCH)
        if not failures:
            rt_ovh.wait_free(lambda: read_region(ctx), CLEAN_WATCH, ctx.effects.sleep)
    except OvhError as err:
        failures.append(str(err))
    if failures:
        raise StepError("; ".join([*failures, *_unknown_balancers(ctx)]))
    save(ctx, creating=False, created_id="")
    kubeconfig(ctx).unlink(missing_ok=True)
