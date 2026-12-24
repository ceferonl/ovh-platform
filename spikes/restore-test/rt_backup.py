# SPDX-License-Identifier: MPL-2.0
"""Make the backup of the platform outside the cluster, and lose the cluster and the data bucket."""

import hashlib
import json
import logging
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import NamedTuple

from pydantic import AwareDatetime, BaseModel, ConfigDict, SecretStr
from rt_cluster import (
    BACKUP,
    NAMESPACE,
    PLATFORM,
    Context,
    StepError,
    TofuState,
    destroy_cluster,
    kubectl,
    kubectl_once,
    lake_settings,
    poll,
    read_tofu,
    record_cluster,
    save,
    stamp,
)
from rt_dump import DumpError, is_complete, lake_path, pick_dump, require_data_path
from rt_lake import Route, Store, copy_objects, wait_for_key
from rt_login import VIEWER_FILE
from rt_ovh import Watch
from rt_platform import (
    HR_EXEC,
    INSTIGATORS,
    Instigator,
    query,
    quiet,
    read_running,
    read_runs,
    run_chain,
    start,
    stop_all,
    take_stand,
    wait_idle,
)
from rt_secrets import SECRETS_FILE, SavedSecret, dump_saved, names_to_save, require_complete, values_of
from rt_shell import ShellError
from rt_state import Command, Phase, RunState, is_first_loss, require, write_private
from rt_values import LAKE_PREFIX

logger = logging.getLogger(__name__)

T1_FILE = "stand-t1.json"
T2_FILE = "stand-t2.json"
INSTIGATORS_FILE = "instigators.json"
ACCOUNTS_FILE = "zitadel-service-accounts-kind.secrets"
LOGIN_FILES = (ACCOUNTS_FILE, VIEWER_FILE)
DUMP_FILE = "dump.pgdump"
DUMP_FOLDER = "dump/"
LAKE_FOLDER = "lake/"
SOURCE_FOLDER = f"{LAKE_PREFIX}/"
DATA_PATH_QUERY = "SELECT value FROM public.ducklake_metadata WHERE key = 'data_path';"
# True when the seed `mutate-fte` has changed the HR source.
CHANGED_QUERY = "SELECT fte = 1.0 FROM public.contract WHERE contract_id = '100042-1';"
REPORTED = 5

# The CronJob of the subchart postgresql, and its PersistentVolumeClaim with the same name.
CRONJOB = "db-postgresql-primary-pgdumpall"
CRONJOB_IMAGE = "jsonpath={.spec.jobTemplate.spec.template.spec.containers[0].image}"
CRONJOB_SUSPEND = "jsonpath={.spec.suspend}"
# The controller can still create a Job for a moment that it read before the change.
CRONJOB_SETTLE_SECONDS = 10
DUMP_JOB = "restore-test-dump"
READER_POD = "restore-test-dump-reader"
READER_DIR = "/backup"
READER_SECONDS = 7200
POSTGRES_USER = 1001
TAIL_BYTES = 4096
JOB_WATCH = Watch(timeout=1800, interval=10)


class _Stores(NamedTuple):
    """The data bucket and the backup bucket."""

    lake: Store
    backup: Store


def _begin(ctx: Context, phase: Phase, forget: tuple[str, ...]) -> None:
    """Save the phase, and drop the stamps that this attempt sets again."""
    stamps = {name: moment for name, moment in ctx.store.load().stamps.items() if name not in forget}
    save(ctx, phase=phase, stamps=stamps)


def _require_files(ctx: Context, *names: str) -> None:
    """Check that files in the state directory exist and are not empty.

    Raises:
        StepError: A file is missing or empty.
    """
    paths = [ctx.state_dir / name for name in names]
    missing = [path.name for path in paths if not path.exists() or not path.stat().st_size]
    if missing:
        msg = f"the state directory lacks: {', '.join(missing)}"
        raise StepError(msg)


def _read_platform(ctx: Context) -> TofuState:
    """Return the tofu state of the platform and renew the kubeconfig from it.

    Raises:
        OvhError: The cluster existed before the run.
        StepError: The tofu state holds no cluster.
    """
    state = read_tofu(ctx, PLATFORM)
    if not record_cluster(ctx, state):
        msg = "the tofu state holds no cluster"
        raise StepError(msg)
    return state


def _open_backup(ctx: Context) -> Store:
    """Return the backup bucket, once its key works."""
    store = ctx.effects.open_store(lake_settings(read_tofu(ctx, BACKUP), BACKUP))

    def probe() -> None:
        store.sizes(DUMP_FOLDER)

    wait_for_key(probe, ctx.effects.sleep)
    return store


def _is_changed(ctx: Context) -> bool:
    """Tell whether the HR source already has the change of the seed.

    Raises:
        StepError: The source does not hold the demo contract.
    """
    rows = query(ctx, "hr", CHANGED_QUERY)
    if rows not in (["t"], ["f"]):
        msg = f"the HR source gives {rows} for the demo contract"
        raise StepError(msg)
    return rows == ["t"]


# Backup


def _save_running(ctx: Context) -> tuple[Instigator, ...]:
    """Return the schedules and sensors that ran before the first attempt of the backup, and save them once."""
    path = ctx.state_dir / INSTIGATORS_FILE
    if not path.exists():
        write_private(path, INSTIGATORS.dump_json(read_running(ctx), indent=2).decode())
    return INSTIGATORS.validate_json(path.read_text(encoding="utf-8"))


class _Answer(BaseModel):
    """Part of an answer of kubectl; unknown keys are ignored."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)


class _Owner(_Answer):
    kind: str
    name: str


class _JobMetadata(_Answer):
    name: str
    creationTimestamp: AwareDatetime  # noqa: N815
    ownerReferences: tuple[_Owner, ...] = ()  # noqa: N815


class _Condition(_Answer):
    type: str
    status: str


class _JobStatus(_Answer):
    conditions: tuple[_Condition, ...] = ()


class _Job(_Answer):
    metadata: _JobMetadata
    status: _JobStatus = _JobStatus()

    def has(self, condition: str) -> bool:
        """Tell whether a condition of the Job is true."""
        return any(item.type == condition and item.status == "True" for item in self.status.conditions)


class _JobList(_Answer):
    items: tuple[_Job, ...]


def _suspend_cronjob(ctx: Context, *, suspend: bool) -> None:
    """Set the suspend value of the CronJob."""
    patch = json.dumps({"spec": {"suspend": suspend}})
    kubectl(ctx, "patch", "cronjob", CRONJOB, "-n", NAMESPACE, "--type=merge", "-p", patch)


@contextmanager
def cronjob_off(ctx: Context) -> Generator[None]:
    """Suspend the CronJob, and give it its old value back at the end, also after a failure.

    The state keeps the old value, so an attempt after a killed one restores the right value.
    """
    before = ctx.store.load().cron_suspended
    if before is None:
        shown = kubectl(ctx, "get", "cronjob", CRONJOB, "-n", NAMESPACE, "-o", CRONJOB_SUSPEND)
        before = shown.strip() == "true"
        save(ctx, cron_suspended=before)
    try:
        _suspend_cronjob(ctx, suspend=True)
        yield
    finally:
        _suspend_cronjob(ctx, suspend=before)
        save(ctx, cron_suspended=None)


def wait_for_nightly(ctx: Context) -> None:
    """Wait until no Job of the CronJob runs.

    Raises:
        StepError: A Job still runs after the timeout.
    """
    active: list[str] = []

    def ended() -> bool:
        nonlocal active
        jobs = _JobList.model_validate_json(kubectl_once(ctx, "get", "jobs", "-n", NAMESPACE, "-o", "json")).items
        owned = [job for job in jobs if _Owner(kind="CronJob", name=CRONJOB) in job.metadata.ownerReferences]
        active = [job.metadata.name for job in owned if not job.has("Complete") and not job.has("Failed")]
        return not active

    ctx.effects.sleep(CRONJOB_SETTLE_SECONDS)
    if not poll(ctx, ended, JOB_WATCH):
        msg = f"Jobs of CronJob {CRONJOB} still run after {JOB_WATCH.timeout:g} s: {', '.join(active) or 'unknown'}"
        raise StepError(msg)


def _create_dump_job(ctx: Context) -> None:
    """Create the Job from the CronJob; a Job that exists is the own one, because the old one is deleted."""
    try:
        kubectl(ctx, "create", "job", DUMP_JOB, f"--from=cronjob/{CRONJOB}", "-n", NAMESPACE)
    except ShellError as err:
        if "already exists" not in str(err):
            raise
        logger.warning("Job %s exists after a lost answer.", DUMP_JOB)


def _delete_reader(ctx: Context) -> None:
    """Delete the pod that reads the dump and wait until it is gone."""
    kubectl(ctx, "delete", "pod", READER_POD, "-n", NAMESPACE, "--ignore-not-found", "--wait", "--timeout=300s")


def _run_dump_job(ctx: Context) -> datetime:
    """Run the Job of the CronJob once and return the time of the cluster when it began.

    Raises:
        StepError: The Job fails or does not end in time, or a Job of the CronJob keeps running.
    """
    # The Job and the reader need the same volume, which only one node can hold.
    _delete_reader(ctx)
    clean = ("--ignore-not-found", "--cascade=foreground", "--wait", "--timeout=300s")
    kubectl(ctx, "delete", "job", DUMP_JOB, "-n", NAMESPACE, *clean)
    # Two Jobs in the same minute write to the same file.
    wait_for_nightly(ctx)
    stamp(ctx, "backup_dump")
    _create_dump_job(ctx)
    created: datetime | None = None

    def succeeded() -> bool:
        nonlocal created
        job = _Job.model_validate_json(kubectl_once(ctx, "get", "job", DUMP_JOB, "-n", NAMESPACE, "-o", "json"))
        if job.has("Failed"):
            msg = f"Job {DUMP_JOB} failed"
            raise StepError(msg)
        created = job.metadata.creationTimestamp
        return job.has("Complete")

    if not poll(ctx, succeeded, JOB_WATCH) or created is None:
        msg = f"Job {DUMP_JOB} is not complete after {JOB_WATCH.timeout:g} s"
        raise StepError(msg)
    return created


def _reader_manifest(image: str) -> str:
    """Return the manifest of a pod that mounts the volume with the dumps."""
    container = {
        "name": "reader",
        "image": image,
        "command": ["sleep", str(READER_SECONDS)],
        "securityContext": {
            "allowPrivilegeEscalation": False,
            "capabilities": {"drop": ["ALL"]},
            "readOnlyRootFilesystem": True,
        },
        "volumeMounts": [{"name": "dumps", "mountPath": READER_DIR, "readOnly": True}],
    }
    spec = {
        "restartPolicy": "Never",
        "activeDeadlineSeconds": READER_SECONDS,
        "terminationGracePeriodSeconds": 0,
        "automountServiceAccountToken": False,
        "securityContext": {
            "runAsNonRoot": True,
            "runAsUser": POSTGRES_USER,
            "runAsGroup": POSTGRES_USER,
            "fsGroup": POSTGRES_USER,
            "seccompProfile": {"type": "RuntimeDefault"},
        },
        "containers": [container],
        "volumes": [{"name": "dumps", "persistentVolumeClaim": {"claimName": CRONJOB}}],
    }
    return json.dumps({"apiVersion": "v1", "kind": "Pod", "metadata": {"name": READER_POD}, "spec": spec})


@contextmanager
def _dump_reader(ctx: Context) -> Generator[None]:
    """Run a pod that can read the dumps, and delete it at the end, also after a failure."""
    image = kubectl(ctx, "get", "cronjob", CRONJOB, "-n", NAMESPACE, "-o", CRONJOB_IMAGE).strip()
    try:
        kubectl(ctx, "apply", "-n", NAMESPACE, "-f", "-", stdin=_reader_manifest(image).encode())
        kubectl(ctx, "wait", "--for=condition=Ready", f"pod/{READER_POD}", "-n", NAMESPACE, "--timeout=900s")
        yield
    finally:
        _delete_reader(ctx)


def _list_dumps(ctx: Context) -> dict[str, datetime]:
    """Return the modification time of each dump on the volume."""
    find = ("find", READER_DIR, "-maxdepth", "1", "-type", "f", "-name", "*.pgdump", "-printf", "%T@ %f\\n")
    lines = kubectl(ctx, "exec", "-n", NAMESPACE, READER_POD, "--", *find).splitlines()
    pairs = [line.split(" ", maxsplit=1) for line in lines]
    return {name: datetime.fromtimestamp(float(written), UTC) for written, name in pairs}


def _fetch_dump(ctx: Context, name: str) -> bytes:
    """Copy a dump from the volume to a private file on this host and return its content.

    Raises:
        DumpError: The copy has another checksum, or the dump has no closing line.
    """
    reader = ("exec", "-n", NAMESPACE, READER_POD, "--")
    source = f"{READER_DIR}/{name}"
    expected = kubectl(ctx, *reader, "sha256sum", source).partition(" ")[0]
    target = ctx.state_dir / DUMP_FILE
    kubectl(ctx, *reader, "cat", source, stdout_path=target)
    body = target.read_bytes()
    if hashlib.sha256(body).hexdigest() != expected:
        msg = f"dump {name} has another checksum on this host than in the cluster"
        raise DumpError(msg)
    if not is_complete(body[-TAIL_BYTES:].decode(errors="replace")):
        msg = f"dump {name} has no closing line"
        raise DumpError(msg)
    return body


def _upload(store: Store, key: str, body: bytes) -> None:
    """Store an object and read it back.

    Raises:
        DumpError: The object differs from what was stored.
    """
    store.write(key, body)
    if store.read(key) != body:
        msg = f"object {key} reads back with another content"
        raise DumpError(msg)


def _checksum_line(name: str, body: bytes) -> bytes:
    """Return the line that `sha256sum` writes for a dump."""
    return f"{hashlib.sha256(body).hexdigest()}  {name}\n".encode()


def _back_up_databases(ctx: Context, backup: Store) -> None:
    """Dump every database with the CronJob of the chart and store the dump with its checksum.

    Raises:
        DumpError: There is no complete dump of this Job, or a copy differs.
        StepError: The Job fails.
    """
    try:
        with cronjob_off(ctx):
            started = _run_dump_job(ctx)
            with _dump_reader(ctx):
                name = pick_dump(_list_dumps(ctx), started)
                body = _fetch_dump(ctx, name)
        _upload(backup, f"{DUMP_FOLDER}{name}", body)
        _upload(backup, f"{DUMP_FOLDER}{name}.sha256", _checksum_line(name, body))
    finally:
        (ctx.state_dir / DUMP_FILE).unlink(missing_ok=True)
    save(ctx, dump_name=name)
    logger.info("The dump %s of %d bytes is in the backup bucket.", name, len(body))


def _back_up_lake(ctx: Context, stores: _Stores) -> None:
    """Copy every object of the data bucket to an empty folder of the backup bucket.

    Raises:
        CopyError: The copy differs from the data bucket.
        StepError: The data bucket holds an object outside the folder of the lake.
    """
    outside = sorted(stores.lake.sizes("").keys() - stores.lake.sizes(SOURCE_FOLDER).keys())
    if outside:
        msg = f"{len(outside)} objects outside {SOURCE_FOLDER} would be lost, first: {outside[:REPORTED]}"
        raise StepError(msg)
    ctx.effects.empty(lake_settings(read_tofu(ctx, BACKUP), BACKUP), LAKE_FOLDER)
    copied = copy_objects(stores.lake, stores.backup, Route(source_prefix=SOURCE_FOLDER, target_prefix=LAKE_FOLDER))
    save(ctx, lake_objects=len(copied), lake_bytes=sum(copied.values()))
    logger.info("The backup bucket holds %d objects of the lake, %d bytes.", len(copied), sum(copied.values()))


class _Metadata(_Answer):
    name: str


class _LiveSecret(_Answer):
    metadata: _Metadata
    type: str
    data: dict[str, SecretStr] = {}


def _save_secrets(ctx: Context) -> None:
    """Save the Secrets that a restore needs in the state directory, and mask their values.

    Raises:
        SecretsError: A Secret that the restore needs is missing or not complete.
    """
    listed = names_to_save((ctx.repo_root / "deploy" / "secrets.toml").read_text(encoding="utf-8"))
    answers = [
        kubectl(ctx, "get", "secret", name, "-n", NAMESPACE, "--ignore-not-found", "-o", "json") for name in listed
    ]
    live = [_LiveSecret.model_validate_json(text) for text in answers if text.strip()]
    saved = [SavedSecret(name=item.metadata.name, type=item.type, data=item.data) for item in live]
    ctx.shell.hide(*values_of(saved))
    require_complete(saved)
    write_private(ctx.state_dir / SECRETS_FILE, dump_saved(saved))
    absent = sorted(set(listed) - {item.name for item in saved})
    logger.info("Saved %d Secrets. The cluster does not have: %s.", len(saved), ", ".join(absent) or "none")


def _copy_platform(ctx: Context, stores: _Stores) -> None:
    """Take T1, and copy the databases, then the lake, then the Secrets.

    Raises:
        StepError: A run started in the meantime, so the copy can differ from T1.
    """
    before = read_runs(ctx)
    # A run that started before the read ends here, and a later one is not in the list.
    wait_idle(ctx)
    write_private(ctx.state_dir / T1_FILE, take_stand(ctx).model_dump_json(indent=2))
    _back_up_databases(ctx, stores.backup)
    _back_up_lake(ctx, stores)
    late = sorted(read_runs(ctx) - before)
    if late:
        msg = f"runs started during the backup: {', '.join(late)}"
        raise StepError(msg)
    _save_secrets(ctx)


def backup(ctx: Context) -> None:
    """Make a backup outside the cluster while no schedule, sensor or run is active.

    The schedules and sensors start again at the end, also after a failure.
    The phase then stays `backup_started`, and a second call makes the whole backup again.

    Raises:
        PhaseError: The phase does not allow a backup.
        RuntimeError: A step failed.
    """
    require(Command.BACKUP, ctx.store.load())
    _begin(ctx, Phase.BACKUP_STARTED, ("backup_dump", "backup_ended"))
    stamp(ctx, "backup_started")
    _require_files(ctx, *LOGIN_FILES)
    platform = _read_platform(ctx)
    lake = lake_settings(platform, PLATFORM)
    save(ctx, lake_bucket=lake.bucket)
    stores = _Stores(ctx.effects.open_store(lake), _open_backup(ctx))
    require_data_path(query(ctx, "ducklake", DATA_PATH_QUERY), lake_path(lake.bucket, LAKE_PREFIX))
    if _is_changed(ctx):
        msg = "the HR source already holds the change of mutate-fte, so T1 would hide the data loss; start a new run"
        raise StepError(msg)
    running = _save_running(ctx)
    try:
        stop_all(ctx)
        quiet(ctx)
        _copy_platform(ctx, stores)
    finally:
        start(ctx, running)
    stamp(ctx, "backup_ended")
    save(ctx, phase=Phase.BACKED_UP)
    logger.info("The backup is complete.")


# Loss


def read_dump(store: Store, name: str) -> bytes:
    """Return a dump from the backup bucket.

    Raises:
        DumpError: The dump has another checksum than at the time of the backup.
    """
    body = store.read(f"{DUMP_FOLDER}{name}")
    if store.read(f"{DUMP_FOLDER}{name}.sha256") != _checksum_line(name, body):
        msg = f"dump {name} in the backup bucket has another checksum than at the time of the backup"
        raise DumpError(msg)
    return body


def require_lake_size(state: RunState, sizes: Mapping[str, int]) -> None:
    """Check that a copy of the lake has as many objects and bytes as at the time of the backup.

    Raises:
        StepError: The number of objects or bytes differs, or there is no object.
    """
    found, expected = (len(sizes), sum(sizes.values())), (state.lake_objects, state.lake_bytes)
    if not sizes or found != expected:
        msg = f"the copy of the lake holds (objects, bytes) {found} instead of {expected}"
        raise StepError(msg)


def require_backup(ctx: Context) -> Store:
    """Check that the files and the objects of the backup are there, and return the backup bucket.

    Raises:
        DumpError: The dump has another checksum than at the time of the backup.
        StepError: A file is missing, or the copy of the lake has another size than at the time of the backup.
    """
    state = ctx.store.load()
    _require_files(ctx, T1_FILE, INSTIGATORS_FILE, SECRETS_FILE, *LOGIN_FILES)
    store = _open_backup(ctx)
    read_dump(store, state.dump_name)
    require_lake_size(state, store.sizes(LAKE_FOLDER))
    return store


def _change_data(ctx: Context) -> None:
    """Add data that the backup does not have, and take T2."""
    _read_platform(ctx)
    stop_all(ctx)
    quiet(ctx)
    if not ctx.store.load().mutated:
        # An earlier attempt can have lost the answer of the seed, which refuses a second run.
        if not _is_changed(ctx):
            kubectl_once(ctx, *HR_EXEC, "--", "python", "-m", "seed", "mutate-fte")
        save(ctx, mutated=True)
    run_chain(ctx)
    write_private(ctx.state_dir / T2_FILE, take_stand(ctx).model_dump_json(indent=2))
    stamp(ctx, "lost_at")


def lose(ctx: Context) -> None:
    """Destroy the cluster and the data bucket. The first loss changes data before that and takes T2.

    Raises:
        PhaseError: The phase does not allow a loss.
        RuntimeError: The backup is not usable, a step failed, or the region stays in use.
    """
    state = ctx.store.load()
    require(Command.LOSE, state)
    require_backup(ctx)
    again = state.phase == Phase.LOSE_STARTED
    _begin(ctx, Phase.LOSE_STARTED, () if again else ("cleanup_started", "cleanup_ended"))
    # The next restore needs its own comparison with T1.
    save(ctx, compared=False)
    if is_first_loss(ctx.store.load()):
        _change_data(ctx)
    stamp(ctx, "cleanup_started")
    destroy_cluster(ctx)
    stamp(ctx, "cleanup_ended")
    save(ctx, phase=Phase.LOST)
    logger.info("The cluster and the data bucket are gone.")
