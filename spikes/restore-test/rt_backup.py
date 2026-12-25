# SPDX-License-Identifier: MPL-2.0
"""Take a backup that the off-site CronJob makes, and lose the cluster and the data bucket."""

import hashlib
import json
import logging
import re
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict
from rt_cluster import (
    BACKUP,
    LOGIN_FILES,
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
    read_secrets,
    read_tofu,
    record_cluster,
    save,
    stamp,
)
from rt_dump import DumpError, is_complete, lake_path, require_data_path
from rt_lake import Store, error_code, wait_for_key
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
from rt_secrets import SECRETS_FILE, dump_saved, require_complete
from rt_state import Command, Phase, RunState, is_first_loss, require, write_private
from rt_values import LAKE_PREFIX

from srdp.backup.job import Manifest

logger = logging.getLogger(__name__)

T1_FILE = "stand-t1.json"
T2_FILE = "stand-t2.json"
INSTIGATORS_FILE = "instigators.json"
DUMP_FOLDER = "dump/"
LAKE_FOLDER = "lake/"
SOURCE_FOLDER = f"{LAKE_PREFIX}/"
DATA_PATH_QUERY = "SELECT value FROM public.ducklake_metadata WHERE key = 'data_path';"
# True when the seed `mutate-fte` has changed the HR source.
CHANGED_QUERY = "SELECT fte = 1.0 FROM public.contract WHERE contract_id = '100042-1';"

# The CronJob of the chart that writes a folder to the backup bucket.
OFFSITE_CRONJOB = "srdp-offsite-backup"
MANIFEST_KEY = re.compile(r"(\d{8}T\d{6}Z-[0-9a-f]{8}/)manifest\.json")
# The CronJob of the subchart postgresql, which dumps to a volume in the cluster.
CRONJOB = "db-postgresql-primary-pgdumpall"
CRONJOB_SUSPEND = "jsonpath={.spec.suspend}"
# The controller can still create a Job for a moment that it read before the change.
CRONJOB_SETTLE_SECONDS = 10
TAIL_BYTES = 4096
JOB_WATCH = Watch(timeout=1800, interval=10)
PROBE_KEY = "probe/original"
PROBE_BODY = b"original"
PROBE_REPLACEMENT = b"replacement"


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
    """Return the backup bucket with the key of its owner, once that key works."""
    store = ctx.effects.open_store(lake_settings(read_tofu(ctx, BACKUP), BACKUP))

    def probe() -> None:
        store.sizes("")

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


def _read_jobs(ctx: Context, cronjob: str) -> list[_Job]:
    """Return the Jobs of a CronJob, for a check in a poll."""
    jobs = _JobList.model_validate_json(kubectl_once(ctx, "get", "jobs", "-n", NAMESPACE, "-o", "json")).items
    return [job for job in jobs if _Owner(kind="CronJob", name=cronjob) in job.metadata.ownerReferences]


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
        jobs = _read_jobs(ctx, CRONJOB)
        active = [job.metadata.name for job in jobs if not job.has("Complete") and not job.has("Failed")]
        return not active

    ctx.effects.sleep(CRONJOB_SETTLE_SECONDS)
    if not poll(ctx, ended, JOB_WATCH):
        msg = f"Jobs of CronJob {CRONJOB} still run after {JOB_WATCH.timeout:g} s: {', '.join(active) or 'unknown'}"
        raise StepError(msg)


def _require_denied(action: str, attempt: Callable[[], object]) -> None:
    """Check that S3 refuses an action with the key of the nightly backup.

    Raises:
        StepError: The action works, or fails for another reason.
    """
    try:
        attempt()
    except Exception as err:
        code = error_code(err)
        if not code:
            raise
        if code == "AccessDenied":
            return
        msg = f"cannot prove that the key of the nightly backup cannot {action}: {code}"
        # The message of the server can hold the key ID.
        raise StepError(msg) from None
    msg = f"the key of the nightly backup can {action}"
    raise StepError(msg)


def _prove_key(ctx: Context, owner: Store) -> None:
    """Check that the key of the nightly backup cannot read, delete or replace what is in the backup bucket.

    Raises:
        StepError: The key can do more than list and write, or an overwritten object loses its old version.
    """
    state = read_tofu(ctx, BACKUP)
    key_id, secret = state.output("writer_access_key_id"), state.output("writer_secret_access_key")
    settings = replace(lake_settings(state, BACKUP), access_key_id=key_id, secret_access_key=secret)
    nightly = ctx.effects.open_store(settings)
    version = owner.write(PROBE_KEY, PROBE_BODY)
    if not version:
        msg = "the backup bucket keeps no versions"
        raise StepError(msg)
    _require_denied("delete an object", lambda: nightly.delete(PROBE_KEY))
    _require_denied("delete a version", lambda: nightly.delete(PROBE_KEY, version))
    _require_denied("read an object", lambda: nightly.read(PROBE_KEY))
    nightly.write(PROBE_KEY, PROBE_REPLACEMENT)
    if (owner.read(PROBE_KEY), owner.read(PROBE_KEY, version)) != (PROBE_REPLACEMENT, PROBE_BODY):
        msg = (
            f"{PROBE_KEY} does not hold the new object and its old version after the key of the nightly backup wrote it"
        )
        raise StepError(msg)
    logger.info(
        "The key of the nightly backup cannot read or delete an object or a version. "
        "After it overwrites an object, the owner still reads the old version."
    )


def _wait_for_offsite(ctx: Context, since: datetime) -> None:
    """Wait until a Job that the off-site CronJob created after a moment is complete.

    Raises:
        StepError: Such a Job failed, or none is complete after the timeout.
    """
    names: list[str] = []

    def completed() -> bool:
        nonlocal names
        jobs = [job for job in _read_jobs(ctx, OFFSITE_CRONJOB) if job.metadata.creationTimestamp >= since]
        names = [job.metadata.name for job in jobs]
        failed = [job.metadata.name for job in jobs if job.has("Failed")]
        if failed:
            msg = f"Job {', '.join(failed)} failed"
            raise StepError(msg)
        return any(job.has("Complete") for job in jobs)

    logger.info("Waiting for the next Job of CronJob %s.", OFFSITE_CRONJOB)
    if not poll(ctx, completed, JOB_WATCH):
        found = ", ".join(names) or "none"
        msg = f"no Job of CronJob {OFFSITE_CRONJOB} is complete after {JOB_WATCH.timeout:g} s, new Jobs: {found}"
        raise StepError(msg)


def _find_backup(store: Store, since: datetime) -> tuple[str, Manifest]:
    """Return the folder and the manifest of the newest backup that started after a moment.

    Raises:
        StepError: No folder with a manifest is that new.
    """
    folders = [found[1] for key in store.sizes("") if (found := MANIFEST_KEY.fullmatch(key))]
    manifests = {name: Manifest.model_validate_json(store.read(f"{name}manifest.json")) for name in folders}
    fresh = {name: manifest for name, manifest in manifests.items() if manifest.started_at >= since}
    if not fresh:
        msg = f"the backup bucket holds no complete backup that started since {since.isoformat()}"
        raise StepError(msg)
    newest = max(fresh, key=lambda name: fresh[name].started_at)
    return newest, fresh[newest]


def _compare_lake(lake: Store, copied: Mapping[str, int]) -> None:
    """Compare the data files of a backup with the data bucket, by key and size.

    Args:
        lake: The data bucket, which nothing writes to.
        copied: The size of each data file in the backup, by its key below the folder of the lake.

    Raises:
        StepError: The data bucket holds an object outside the folder of the lake, or a data file differs.
    """
    sizes = lake.sizes("")
    outside = sorted(key for key in sizes if not key.startswith(SOURCE_FOLDER))
    if outside:
        msg = f"{len(outside)} objects outside {SOURCE_FOLDER} are in no backup, first: {outside[0]}"
        raise StepError(msg)
    expected = {key.removeprefix(SOURCE_FOLDER): size for key, size in sizes.items()}
    wrong = sorted(key for key in expected.keys() | copied.keys() if expected.get(key) != copied.get(key))
    if wrong:
        msg = f"{len(wrong)} data files differ between the data bucket and the backup, first: {wrong[0]}"
        raise StepError(msg)


def _take_backup(ctx: Context, store: Store, lake: Store, since: datetime) -> None:
    """Check the newest backup that started after a moment, and save its folder and sizes.

    Args:
        ctx: The context.
        store: The backup bucket.
        lake: The data bucket, which nothing writes to.
        since: The moment.

    Raises:
        DumpError: The dump differs from the manifest or has no closing line.
        StepError: There is no such backup, or it differs from its manifest or from the data bucket.
    """
    folder, manifest = _find_backup(store, since)
    before = ctx.store.load()
    expected = lake_path(before.lake_bucket, LAKE_PREFIX)
    if manifest.data_path != expected:
        msg = f"backup {folder} is of {manifest.data_path} instead of {expected}"
        raise StepError(msg)
    state = before.model_copy(
        update={
            "backup_folder": folder,
            "dump_name": manifest.dump_name,
            "lake_objects": manifest.lake_objects,
            "lake_bytes": manifest.lake_bytes,
        }
    )
    body = _check_copy(store, state)
    if hashlib.sha256(body).hexdigest() != manifest.dump_sha256:
        msg = f"dump {manifest.dump_name} has another checksum than in the manifest"
        raise DumpError(msg)
    if not is_complete(body[-TAIL_BYTES:].decode(errors="replace")):
        msg = f"dump {manifest.dump_name} has no closing line"
        raise DumpError(msg)
    prefix = f"{folder}{LAKE_FOLDER}"
    _compare_lake(lake, {key.removeprefix(prefix): size for key, size in store.sizes(prefix).items()})
    ctx.store.save(state.model_copy(update={"stamps": state.stamps | {"backup_dump": manifest.started_at}}))
    logger.info(
        "Backup %s holds a dump of %d bytes and %d data files of %d bytes.",
        folder,
        len(body),
        manifest.lake_objects,
        manifest.lake_bytes,
    )


def _save_secrets(ctx: Context) -> None:
    """Save the Secrets that a restore needs in the state directory, and mask their values.

    Raises:
        SecretsError: A Secret that the restore needs is missing or not complete.
    """
    saved = read_secrets(ctx)
    require_complete(saved)
    write_private(ctx.state_dir / SECRETS_FILE, dump_saved(saved))
    logger.info("Saved %d Secrets.", len(saved))


def _back_up(ctx: Context, store: Store, lake: Store) -> None:
    """Take T1, wait for a backup of the off-site CronJob, and save the Secrets.

    Raises:
        StepError: A run started in the meantime, so the backup can differ from T1.
    """
    before = read_runs(ctx)
    # A run that started before the read ends here, and a later one is not in the list.
    wait_idle(ctx)
    stand = take_stand(ctx)
    write_private(ctx.state_dir / T1_FILE, stand.model_dump_json(indent=2))
    _wait_for_offsite(ctx, stand.taken_at)
    _take_backup(ctx, store, lake, stand.taken_at)
    late = sorted(read_runs(ctx) - before)
    if late:
        msg = f"runs started during the backup: {', '.join(late)}"
        raise StepError(msg)
    _save_secrets(ctx)


def backup(ctx: Context) -> None:
    """Take the next backup of the off-site CronJob while no schedule, sensor or run is active.

    The schedules and sensors start again at the end, also after a failure.
    The phase then stays `backup_started`, and a second call takes T1 again and waits for a new Job.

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
    store = _open_backup(ctx)
    require_data_path(query(ctx, "ducklake", DATA_PATH_QUERY), lake_path(lake.bucket, LAKE_PREFIX))
    if _is_changed(ctx):
        msg = "the HR source already holds the change of mutate-fte, so T1 would hide the data loss; start a new run"
        raise StepError(msg)
    _prove_key(ctx, store)
    running = _save_running(ctx)
    try:
        stop_all(ctx)
        quiet(ctx)
        _back_up(ctx, store, ctx.effects.open_store(lake))
    finally:
        start(ctx, running)
    stamp(ctx, "backup_ended")
    save(ctx, phase=Phase.BACKED_UP)
    logger.info(
        "The backup is complete. For a run with a video, run `just restore-test-film before`. "
        "Then run `just restore-test-lose`."
    )


# Loss


def read_dump(store: Store, state: RunState) -> bytes:
    """Return the dump of the backup.

    Raises:
        DumpError: The dump has another checksum than at the time of the backup.
    """
    key = f"{state.backup_folder}{DUMP_FOLDER}{state.dump_name}"
    body = store.read(key)
    if store.read(f"{key}.sha256") != f"{hashlib.sha256(body).hexdigest()}  {state.dump_name}\n".encode():
        msg = f"dump {key} in the backup bucket has another checksum than at the time of the backup"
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


def _check_copy(store: Store, state: RunState) -> bytes:
    """Check the dump and the size of the data files of the backup, and return the dump.

    Raises:
        DumpError: The dump has another checksum than at the time of the backup.
        StepError: The data files have another size than at the time of the backup.
    """
    body = read_dump(store, state)
    require_lake_size(state, store.sizes(f"{state.backup_folder}{LAKE_FOLDER}"))
    return body


def require_backup(ctx: Context) -> Store:
    """Check that the files and the objects of the backup are there, and return the backup bucket.

    Raises:
        DumpError: The dump has another checksum than at the time of the backup.
        StepError: A file is missing, or the copy of the lake has another size than at the time of the backup.
    """
    _require_files(ctx, T1_FILE, INSTIGATORS_FILE, SECRETS_FILE, *LOGIN_FILES)
    store = _open_backup(ctx)
    _check_copy(store, ctx.store.load())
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
