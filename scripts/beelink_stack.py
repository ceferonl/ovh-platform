# SPDX-License-Identifier: MPL-2.0
"""Lease logic for the shared Compose stack on the Beelink.

One lease file names the worktree that may change the stack.
This module holds the pure functions that decide who gets the lease.
"""

import argparse
import fcntl
import json
import logging
import os
import re
import subprocess
import sys
import time
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

EXIT_BUSY = 75
EXIT_REFUSED = 1
EXIT_USAGE = 2
LEASE_MINUTES = 60
MAX_CLAIM_MINUTES = 480
RETRY_SECONDS = 15
LOCK_WAIT_SECONDS = 30
LOCK_POLL_SECONDS = 0.5
UP_ARGS = ("--force-recreate", "--remove-orphans")
# Recipes that beelink-run may call. A recipe that starts, stops or provisions the stack has its own beelink recipe.
ALLOWED_RECIPES = frozenset(
    {
        "check-kafka-access",
        "check-lake-access",
        "check-lineage",
        "check-openmetadata",
        "check-orchestration",
        "check-uc3",
        "demo-presentation",
        "demo-record",
        "demo-record-full",
        "demo-record-viewer",
        "entra-check",
        "events",
        "hr-cdc-drop-slot",
        "hr-contract-events",
        "hr-seed",
        "kafka",
        "lake-parity",
        "openmetadata-env",
        "openmetadata-remove",
        "openmetadata-setup",
        "openmetadata-start",
        "openmetadata-stop",
        "platform-demo",
        "soap-send",
        "testset",
        "uc3",
        "uc3-chain",
        "uc3-dlt",
        "uc3-files",
        "uc3-replay",
        "uc3-reset",
        "uc3-schedule",
    }
)

# Variables that `up --env` may set for the owner recipes, with the form of each value.
ALLOWED_ENV = {
    "LAKE_FORMAT": re.compile(r"ducklake|iceberg"),
    "COMPOSE_PROFILES": re.compile(r"[a-z0-9][a-z0-9_-]*(,[a-z0-9][a-z0-9_-]*)*"),
    "LAKEKEEPER_AUTHZ_BACKEND": re.compile(r"openfga|allowall"),
    "SETUP_GARAGE_ENABLED": re.compile(r"true|false"),
}
COMPOSE_DIR = "deploy/docker"
# Files that `up --compose-file` may add after the files of the Beelink stack.
ALLOWED_COMPOSE_FILES = ("docker-compose.lake-compare.yml",)
# The Justfile adds this file to beelink_compose_files, the list of the private _beelink-* recipes.
EXTRA_FILE_VARIABLE = "SRDP_EXTRA_COMPOSE_FILE"

TIME_FORMAT = "%Y-%m-%d %H:%M"
CLOCK_FORMAT = "%H:%M"
RETRY_HINT_MINUTES = 9
RUNTIME_SUBDIR = "srdp-stack"
LEASE_FILE = "lease.json"
LOCK_FILE = "lock"
DIR_MODE = 0o700
FILE_MODE = 0o600
COMPOSE_PROJECT = "srdp"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Holder:
    """The worktree that asks for the lease."""

    worktree: str
    branch: str


@dataclass(frozen=True)
class Extras:
    """What the stack runs with on top of its own settings.

    Attributes:
        env: Variables for the owner recipes. They win from the `.env` of the owner.
        compose_file: A Compose file that loads last, or None.
    """

    env: dict[str, str] = field(default_factory=dict)
    compose_file: str | None = None

    def __str__(self) -> str:
        """Return the extras as one line, empty without extras."""
        parts = [f"{key}={value}" for key, value in self.env.items()]
        return " ".join([*parts, self.compose_file] if self.compose_file else parts)


@dataclass(frozen=True)
class UpRequest:
    """How `up` starts the stack.

    Attributes:
        wait_minutes: Minutes to retry while another worktree holds the lease.
        extras: What the stack runs with on top of its own settings.
    """

    wait_minutes: int = 0
    extras: Extras = field(default_factory=Extras)


@dataclass(frozen=True)
class Lease:
    """The lease on the shared stack."""

    worktree: str
    branch: str
    deployed_commit: str | None
    since: datetime
    expires: datetime
    extras: Extras = field(default_factory=Extras)


class StackBusyError(Exception):
    """Another worktree or a running command holds the stack.

    Attributes:
        lease: The lease in the lease file, or None.
    """

    def __init__(self, message: str, lease: Lease | None = None) -> None:
        """Store the message and the lease.

        Args:
            message: The busy message.
            lease: The lease in the lease file, or None.
        """
        super().__init__(message)
        self.lease = lease


class StackRefusedError(Exception):
    """The command is refused. The message gives the reason."""


def parse_lease(text: str) -> Lease:
    """Parse the JSON text of a lease file.

    A lease without extras comes from an older version of this script. Unknown keys have no effect.
    A lease with extras that `up` refuses counts as a lease without a successful `up`, so only `up` starts recipes again.

    Args:
        text: Content of the lease file.

    Returns:
        The parsed lease.

    Raises:
        StackRefusedError: The text is not valid JSON or a key is missing or invalid.
    """
    try:
        data = json.loads(text)
        worktree = _text(data["worktree"])
        branch = _text(data["branch"])
        commit = data["deployed_commit"]
        if commit is not None:
            commit = _text(commit)
        lease = Lease(
            worktree=worktree,
            branch=branch,
            deployed_commit=commit,
            since=_parse_time(data["since"]),
            expires=_parse_time(data["expires"]),
        )
    except (ValueError, KeyError, TypeError) as err:
        msg = f"invalid lease: {err!r}"
        raise StackRefusedError(msg) from err
    try:
        return replace(lease, extras=_parse_extras(data.get("env", {}), data.get("compose_file")))
    except (ValueError, TypeError) as err:
        logger.warning("extras of the lease ignored, run just beelink-up again: %s", err)
        return replace(lease, deployed_commit=None)


def _text(value: object) -> str:
    """Check that a lease value is a string.

    Args:
        value: The value from the lease file.

    Returns:
        The same value as a string.

    Raises:
        TypeError: The value is not a string.
    """
    if not isinstance(value, str):
        msg = f"expected a string, got {value!r}"
        raise TypeError(msg)
    return value


def _parse_extras(env: object, compose_file: object) -> Extras:
    """Read the extras of a lease.

    Args:
        env: The value of `env` in the lease file.
        compose_file: The value of `compose_file` in the lease file.

    Returns:
        The extras.

    Raises:
        TypeError: A value has another type.
        ValueError: `up` does not allow a key, a value or the file.
    """
    if not isinstance(env, dict):
        msg = f"expected an object, got {env!r}"
        raise TypeError(msg)
    if compose_file is not None and compose_file not in ALLOWED_COMPOSE_FILES:
        msg = f"file not allowed: {compose_file!r}, use {', '.join(ALLOWED_COMPOSE_FILES)}"
        raise ValueError(msg)
    return Extras(
        env={key: _allowed_value(key, _text(value)) for key, value in env.items()},
        compose_file=None if compose_file is None else _text(compose_file),
    )


def _allowed_value(key: str, value: str) -> str:
    """Check a variable of the extras against the allowed keys and values.

    Args:
        key: The name of the variable.
        value: The value of the variable.

    Returns:
        The same value.

    Raises:
        ValueError: The key is not allowed, or the value has another form.
    """
    if key not in ALLOWED_ENV:
        msg = f"key not allowed: {key!r}, use {', '.join(ALLOWED_ENV)}"
        raise ValueError(msg)
    if not ALLOWED_ENV[key].fullmatch(value):
        msg = f"value not allowed for {key}: {value!r}"
        raise ValueError(msg)
    return value


def _parse_time(value: str) -> datetime:
    """Parse an ISO 8601 time that carries a time zone.

    Args:
        value: The ISO 8601 text.

    Returns:
        The time zone aware datetime.

    Raises:
        ValueError: The text has no valid time zone aware time.
    """
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        msg = f"time without time zone: {value}"
        raise ValueError(msg)
    return parsed


def dump_lease(lease: Lease) -> str:
    """Serialize a lease to the JSON text of the lease file.

    Args:
        lease: The lease to write.

    Returns:
        JSON text with the seven lease keys.
    """
    data = {
        "worktree": lease.worktree,
        "branch": lease.branch,
        "deployed_commit": lease.deployed_commit,
        "since": lease.since.isoformat(),
        "expires": lease.expires.isoformat(),
        "env": lease.extras.env,
        "compose_file": lease.extras.compose_file,
    }
    return json.dumps(data, indent=2) + "\n"


def active_lease(lease: Lease | None, now: datetime) -> Lease | None:
    """Return the lease when it still guards the stack.

    Args:
        lease: The lease from the lease file, or None.
        now: The current time.

    Returns:
        The lease, or None when there is none, it expired or its worktree is gone.
    """
    if lease is None or lease.expires <= now:
        return None
    if not Path(lease.worktree).is_dir():
        return None
    return lease


def take_lease(current: Lease | None, holder: Holder, minutes: int, now: datetime) -> Lease:
    """Take or extend the lease for a holder.

    Args:
        current: The lease from the lease file, or None.
        holder: The worktree that asks for the lease.
        minutes: Minutes the lease must last from now.
        now: The current time.

    Returns:
        The new lease. An extension never shortens a longer claim.

    Raises:
        StackBusyError: Another worktree holds an active lease.
    """
    expires = now + timedelta(minutes=minutes)
    if current is not None and current.worktree == holder.worktree:
        return replace(
            current,
            branch=holder.branch,
            expires=max(current.expires, expires),
        )
    busy = active_lease(current, now)
    if busy is not None:
        raise StackBusyError(busy_message(busy), busy)
    return Lease(holder.worktree, holder.branch, None, now, expires)


def _local_time(moment: datetime) -> str:
    """Format a time in the local time zone to the minute.

    Args:
        moment: A time zone aware time.

    Returns:
        The time as `YYYY-MM-DD HH:MM`.
    """
    return moment.astimezone().strftime(TIME_FORMAT)


def busy_message(lease: Lease) -> str:
    """Write the message for a busy stack.

    Args:
        lease: The lease of the current holder.

    Returns:
        A block with the holder, worktree, start time, expiry and a retry hint.
    """
    return "\n".join(
        (
            f"stack in use by {lease.branch}",
            f"  worktree  {lease.worktree}",
            f"  since     {_local_time(lease.since)}",
            f"  expires   {_local_time(lease.expires)}",
            f"retry with: just beelink-up {RETRY_HINT_MINUTES}",
        )
    )


def lock_message(lease: Lease | None) -> str:
    """Write the message for a lock that a running command holds too long.

    Args:
        lease: The stale lease in the lease file, or None.

    Returns:
        A block with the stale lease holder, if any, and a retry hint.
    """
    lines = [f"stack lock held by a running command for more than {LOCK_WAIT_SECONDS} seconds"]
    if lease is not None:
        lines += [
            f"  stale lease of {lease.branch}",
            f"  worktree  {lease.worktree}",
            f"  expires   {_local_time(lease.expires)}",
        ]
    lines.append(f"retry with: just beelink-up {RETRY_HINT_MINUTES}")
    return "\n".join(lines)


def foreign_containers(rows: str, owner: Path) -> list[str]:
    """List containers that run outside the owner directory.

    Args:
        rows: Lines of `name<TAB>working_dir`.
        owner: The directory of the stack owner.

    Returns:
        Names of the containers whose working directory is not under the owner.
        A row without a tab has no working directory and counts as foreign.
    """
    names: list[str] = []
    for row in rows.splitlines():
        if not row.strip():
            continue
        name, _, working_dir = row.partition("\t")
        if not Path(working_dir).is_relative_to(owner):
            names.append(name)
    return names


class LeaseStore:
    """The lease file and its lock in one directory."""

    def __init__(self, directory: Path) -> None:
        """Store the directory.

        Args:
            directory: Directory that holds `lease.json` and `lock`.
        """
        self.directory = directory
        self.lease_file = directory / LEASE_FILE
        self.lock_file = directory / LOCK_FILE

    def read(self) -> Lease | None:
        """Read the lease file.

        Returns:
            The lease, or None when there is no lease file.

        Raises:
            StackRefusedError: The file is unreadable or not a valid lease. The message names the path.
        """
        try:
            text = self.lease_file.read_text()
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as err:
            msg = f"{self.lease_file}: cannot read lease: {err}"
            raise StackRefusedError(msg) from err
        try:
            return parse_lease(text)
        except StackRefusedError as err:
            msg = f"{self.lease_file}: {err}"
            raise StackRefusedError(msg) from err

    def write(self, lease: Lease) -> None:
        """Write the lease file through a temporary file and `os.replace`.

        Args:
            lease: The lease to write.
        """
        self.directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        temp = self.directory / f"{LEASE_FILE}.{os.getpid()}.tmp"
        temp.write_text(dump_lease(lease))
        temp.chmod(FILE_MODE)
        temp.replace(self.lease_file)

    def remove(self) -> None:
        """Remove the lease file when it exists."""
        self.lease_file.unlink(missing_ok=True)

    @contextmanager
    def locked(self, holder: Holder) -> Generator[Lease | None]:
        """Hold the lock and yield the current lease.

        Args:
            holder: The worktree that asks for the lock.

        Yields:
            The lease in the file, or None.

        Raises:
            StackBusyError: Another worktree holds the lock or the lease.
            StackRefusedError: The lock directory or file cannot be opened.
        """
        try:
            self.directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
            fd = os.open(self.lock_file, os.O_CREAT | os.O_RDWR, FILE_MODE)
        except OSError as err:
            msg = f"{self.lock_file}: cannot open lock: {err}"
            raise StackRefusedError(msg) from err
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                self._wait_for_lock(fd, holder)
            yield self.read()
        finally:
            os.close(fd)

    def _wait_for_lock(self, fd: int, holder: Holder) -> None:
        """Wait for a lock that another command holds.

        The holder of the lease waits without limit for its own earlier command.
        Any other caller polls for at most `LOCK_WAIT_SECONDS`.

        Args:
            fd: The open lock file.
            holder: The worktree that asks for the lock.

        Raises:
            StackBusyError: Another worktree has an active lease, or the wait ends.
        """
        lease = self.read()
        if lease is not None and lease.worktree == holder.worktree:
            fcntl.flock(fd, fcntl.LOCK_EX)
            return
        busy = active_lease(lease, datetime.now(UTC))
        if busy is not None:
            raise StackBusyError(busy_message(busy), busy)
        deadline = time.monotonic() + LOCK_WAIT_SECONDS
        while time.monotonic() < deadline:
            time.sleep(LOCK_POLL_SECONDS)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            return
        raise StackBusyError(lock_message(lease), lease)


def _git(worktree: Path, *args: str) -> str:
    """Run git in a directory.

    Args:
        worktree: Directory to run in.
        *args: Git arguments.

    Returns:
        The stripped standard output.

    Raises:
        StackRefusedError: Git fails.
    """
    try:
        done = subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607
            cwd=worktree,
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as err:
        msg = f"git {' '.join(args)} failed in {worktree}: {err.stderr.strip()}"
        raise StackRefusedError(msg) from err
    except FileNotFoundError as err:
        msg = f"git {' '.join(args)} failed in {worktree}: {err}"
        raise StackRefusedError(msg) from err
    return done.stdout.strip()


def current_holder(worktree: Path) -> Holder:
    """Name the worktree and branch of a directory.

    Args:
        worktree: Directory inside a git worktree.

    Returns:
        The holder. A detached HEAD gives the branch `HEAD`.
    """
    top = _git(worktree, "rev-parse", "--show-toplevel")
    branch = _git(worktree, "rev-parse", "--abbrev-ref", "HEAD")
    return Holder(top, branch)


def claim(store: LeaseStore, holder: Holder, minutes: int) -> None:
    """Take or extend the lease.

    Args:
        store: The lease store.
        holder: The worktree that claims.
        minutes: Minutes the lease must last from now.
    """
    with store.locked(holder) as current:
        store.write(take_lease(current, holder, minutes, datetime.now(UTC)))
    logger.info("stack claimed by %s for %s minutes", holder.branch, minutes)


def release(store: LeaseStore, holder: Holder) -> None:
    """Remove the lease of the holder.

    Args:
        store: The lease store.
        holder: The worktree that releases.

    Raises:
        StackRefusedError: Another worktree owns the lease.
    """
    with store.locked(holder) as current:
        if current is None:
            logger.info("stack is free")
        elif current.worktree == holder.worktree:
            store.remove()
            logger.info("stack released")
        else:
            msg = f"lease belongs to {current.worktree}"
            raise StackRefusedError(msg)


def status(store: LeaseStore, owner: Path) -> None:
    """Log the lease and the containers outside the owner.

    Args:
        store: The lease store.
        owner: The directory of the stack owner.

    Raises:
        StackRefusedError: Docker fails.
    """
    lease = store.read()
    if lease is None:
        logger.info("stack is free")
    else:
        expired = "" if active_lease(lease, datetime.now(UTC)) else " (expired)"
        logger.info("held by %s%s", lease.branch, expired)
        logger.info("  worktree  %s", lease.worktree)
        logger.info("  since     %s", _local_time(lease.since))
        logger.info("  expires   %s", _local_time(lease.expires))
        logger.info("  deployed  %s", lease.deployed_commit or "none")
        if str(lease.extras):
            logger.info("  extras    %s", lease.extras)
    for name in foreign_containers(_docker_rows(), owner):
        logger.info("foreign container %s", name)


def _docker_rows() -> str:
    """List the containers of the Compose project with their working directory.

    Returns:
        Lines of `name<TAB>working_dir`.

    Raises:
        StackRefusedError: Docker fails.
    """
    command = [
        "docker",
        "ps",
        "-a",
        "--filter",
        f"label=com.docker.compose.project={COMPOSE_PROJECT}",
        "--format",
        '{{.Names}}\t{{.Label "com.docker.compose.project.working_dir"}}',
    ]
    try:
        done = subprocess.run(command, check=True, capture_output=True, text=True)  # noqa: S603
    except subprocess.CalledProcessError as err:
        msg = f"docker ps failed: {err.stderr.strip()}"
        raise StackRefusedError(msg) from err
    except FileNotFoundError as err:
        msg = f"docker ps failed: {err}"
        raise StackRefusedError(msg) from err
    return done.stdout


def owner_env(ambient: Mapping[str, str], extras: Extras) -> dict[str, str]:
    """Build the environment of an owner recipe.

    A variable of the extras counts only when the lease holds it, so the lease always shows what the stack runs with.

    Args:
        ambient: The environment of the caller.
        extras: The extras of the lease.

    Returns:
        The environment of the caller, with the extras. `beelink-run` gives `COMPOSE_FILE`, which gets the extra file too.
    """
    env = {key: value for key, value in ambient.items() if key not in {*ALLOWED_ENV, EXTRA_FILE_VARIABLE}}
    env |= extras.env
    if extras.compose_file is not None:
        env[EXTRA_FILE_VARIABLE] = extras.compose_file
        if "COMPOSE_FILE" in env:
            env["COMPOSE_FILE"] = f"{env['COMPOSE_FILE']}:{extras.compose_file}"
    return env


def owner_just(owner: Path, extras: Extras, recipe: str, args: Sequence[str]) -> int:
    """Run a just recipe in the owner clone.

    Args:
        owner: The directory of the stack owner.
        extras: What the stack runs with on top of its own settings.
        recipe: The recipe name.
        args: Arguments for the recipe.

    Returns:
        The exit code of just.

    Raises:
        StackRefusedError: Just is not installed.
    """
    command = ["just", "--justfile", str(owner / "Justfile"), "--working-directory", str(owner), recipe, *args]
    try:
        return subprocess.run(command, env=owner_env(os.environ, extras), check=False).returncode  # noqa: S603
    except FileNotFoundError as err:
        msg = "just not found"
        raise StackRefusedError(msg) from err


def _owner_commit(owner: Path) -> str:
    """Return the commit that the owner has checked out."""
    return _git(owner, "rev-parse", "HEAD")


def _check_owner(owner: Path) -> None:
    """Check that the owner directory exists.

    Args:
        owner: The directory of the stack owner.

    Raises:
        StackRefusedError: The owner is missing.
    """
    if not owner.is_dir():
        msg = f"stack owner {owner} missing, see docs/demo/beelink-runbook.md"
        raise StackRefusedError(msg)


def _check_worktree(holder: Holder, owner: Path) -> None:
    """Check the owner directory and the tracked files of the worktree.

    Args:
        holder: The worktree that asks to deploy.
        owner: The directory of the stack owner.

    Raises:
        StackRefusedError: The owner is missing or the worktree has tracked changes.
    """
    _check_owner(owner)
    if _git(Path(holder.worktree), "status", "--porcelain", "--untracked-files=no"):
        msg = f"uncommitted changes to tracked files in {holder.worktree}"
        raise StackRefusedError(msg)


def _check_compose_file(holder: Holder, compose_file: str | None) -> None:
    """Check that the commit of the worktree holds the extra Compose file.

    Args:
        holder: The worktree that asks to deploy.
        compose_file: The name of the file, or None.

    Raises:
        StackRefusedError: The commit does not hold the file.
    """
    if compose_file is None:
        return
    path = f"{COMPOSE_DIR}/{compose_file}"
    if not _git(Path(holder.worktree), "ls-tree", "--full-tree", "--name-only", "HEAD", path):
        msg = f"{path} is not in the commit of {holder.worktree}"
        raise StackRefusedError(msg)


def up(store: LeaseStore, owner: Path, holder: Holder, request: UpRequest) -> int:
    """Move the owner to the worktree commit, start the stack and fail the runs without a process.

    The lease keeps the extras for the later recipes. An up without extras wipes those of an earlier up.

    Args:
        store: The lease store.
        owner: The directory of the stack owner.
        holder: The worktree that deploys.
        request: The wait and the extras.

    Returns:
        The exit code of the start recipe, or of the orphaned-runs recipe after a successful start.

    Raises:
        StackBusyError: Another worktree holds the lease after the wait.
    """
    _check_worktree(holder, owner)
    extras = request.extras
    _check_compose_file(holder, extras.compose_file)
    deadline = time.monotonic() + request.wait_minutes * 60
    until = (datetime.now().astimezone() + timedelta(minutes=request.wait_minutes)).strftime(CLOCK_FORMAT)
    while True:
        try:
            with store.locked(holder) as current:
                lease = replace(
                    take_lease(current, holder, LEASE_MINUTES, datetime.now(UTC)),
                    deployed_commit=None,
                    extras=extras,
                )
                store.write(lease)
                _git(owner, "fetch", holder.worktree, "HEAD")
                _git(owner, "checkout", "--detach", "FETCH_HEAD")
                code = owner_just(owner, extras, "_beelink-up", UP_ARGS)
                if code == 0:
                    commit = _owner_commit(owner)
                    store.write(replace(lease, deployed_commit=commit))
                    logger.info("stack runs %s", commit)
                    code = owner_just(owner, extras, "_beelink-fail-orphaned-runs", ())
                return code
        except StackBusyError:
            if time.monotonic() >= deadline:
                raise
            logger.info("stack busy, retrying until %s", until)
            time.sleep(RETRY_SECONDS)


def run_recipe(store: LeaseStore, owner: Path, holder: Holder, recipe: str, args: Sequence[str]) -> int:
    """Run a recipe on the stack that the holder deployed.

    Args:
        store: The lease store.
        owner: The directory of the stack owner.
        holder: The worktree that runs the recipe.
        recipe: The recipe name.
        args: Arguments for the recipe.

    Returns:
        The exit code of the recipe.

    Raises:
        StackBusyError: Another worktree holds an active lease.
        StackRefusedError: There is no lease, no successful up or a foreign container.
    """
    with store.locked(holder) as current:
        lease = _require_deployed(current, holder)
        if not recipe.startswith("_"):
            foreign = foreign_containers(_docker_rows(), owner)
            if foreign:
                msg = f"containers outside the owner: {', '.join(foreign)}"
                raise StackRefusedError(msg)
        store.write(take_lease(lease, holder, LEASE_MINUTES, datetime.now(UTC)))
        logger.info("stack runs %s", lease.deployed_commit)
        return owner_just(owner, lease.extras, recipe, args)


def _require_deployed(current: Lease | None, holder: Holder) -> Lease:
    """Return the lease of the holder when it has a deployed commit.

    Args:
        current: The lease from the lease file, or None.
        holder: The worktree that asks.

    Returns:
        The lease of the holder.

    Raises:
        StackBusyError: Another worktree holds an active lease.
        StackRefusedError: There is no lease of the holder or no deployed commit.
    """
    if current is None or current.worktree != holder.worktree:
        busy = active_lease(current, datetime.now(UTC))
        if busy is not None:
            raise StackBusyError(busy_message(busy), busy)
        msg = "no lease, run just beelink-up first"
        raise StackRefusedError(msg)
    if current.deployed_commit is None:
        msg = "no successful beelink-up in this lease"
        raise StackRefusedError(msg)
    return current


def down(store: LeaseStore, owner: Path, holder: Holder) -> int:
    """Stop the stack and clear the deployed commit.

    Args:
        store: The lease store.
        owner: The directory of the stack owner.
        holder: The worktree that stops the stack.

    Returns:
        The exit code of the stop recipe.

    Raises:
        StackBusyError: Another worktree holds an active lease.
        StackRefusedError: The owner is missing.
    """
    _check_owner(owner)
    with store.locked(holder) as current:
        lease = take_lease(current, holder, LEASE_MINUTES, datetime.now(UTC))
        store.write(lease)
        code = owner_just(owner, lease.extras, "_beelink-down", ())
        store.write(replace(lease, deployed_commit=None))
        return code


def _minutes(text: str) -> int:
    """Parse the claim minutes.

    Args:
        text: The command line value.

    Returns:
        Minutes from 1 to the maximum claim.

    Raises:
        argparse.ArgumentTypeError: The value is not an integer in range.
    """
    try:
        value = int(text)
    except ValueError as err:
        msg = f"not a number: {text}"
        raise argparse.ArgumentTypeError(msg) from err
    if not 1 <= value <= MAX_CLAIM_MINUTES:
        msg = f"minutes must be between 1 and {MAX_CLAIM_MINUTES}: {value}"
        raise argparse.ArgumentTypeError(msg)
    return value


def _wait_minutes(text: str) -> int:
    """Parse the wait minutes.

    Args:
        text: The command line value.

    Returns:
        A whole number of minutes, zero or more.

    Raises:
        argparse.ArgumentTypeError: The value is not a non-negative integer.
    """
    try:
        value = int(text)
    except ValueError as err:
        msg = f"not a number: {text}"
        raise argparse.ArgumentTypeError(msg) from err
    if value < 0:
        msg = f"wait must be zero or more: {value}"
        raise argparse.ArgumentTypeError(msg)
    return value


def _env_pair(text: str) -> tuple[str, str]:
    """Parse one `KEY=VALUE` of `up --env`.

    Args:
        text: The command line value.

    Returns:
        The key and the value.

    Raises:
        argparse.ArgumentTypeError: The key is not allowed, or the value has another form.
    """
    key, _, value = text.partition("=")
    try:
        return key, _allowed_value(key, value)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err


def build_parser() -> argparse.ArgumentParser:
    """Build the command line parser.

    Returns:
        The parser with the global owner option and the subcommands.
    """
    parser = argparse.ArgumentParser(prog="beelink_stack")
    parser.add_argument("--owner", type=Path, required=True, help="directory of the owner clone")
    commands = parser.add_subparsers(dest="command", required=True)
    claim_parser = commands.add_parser("claim", help="take or extend the lease")
    claim_parser.add_argument("minutes", nargs="?", type=_minutes, default=LEASE_MINUTES)
    commands.add_parser("release", help="give up the lease")
    commands.add_parser("status", help="show the lease and foreign containers")
    up_parser = commands.add_parser("up", help="deploy the worktree commit")
    up_parser.add_argument("--wait", type=_wait_minutes, default=0, metavar="MINUTES")
    up_parser.add_argument("--env", type=_env_pair, action="append", default=[], metavar="KEY=VALUE")
    up_parser.add_argument("--compose-file", choices=ALLOWED_COMPOSE_FILES)
    run_parser = commands.add_parser("run", help="run a stack recipe on the stack")
    run_parser.add_argument("recipe")
    run_parser.add_argument("recipe_args", nargs=argparse.REMAINDER)
    commands.add_parser("oidc", help="run the OIDC setup recipe").set_defaults(recipe_args=[])
    commands.add_parser("lakekeeper", help="run the setup recipe of the Lakekeeper accounts").set_defaults(
        recipe_args=[]
    )
    zitadel_parser = commands.add_parser("zitadel", help="run the Zitadel setup recipe of the platform")
    zitadel_parser.add_argument("recipe_args", nargs=argparse.REMAINDER)
    commands.add_parser("down", help="stop the stack")
    return parser


def _recipe_allowed(recipe: str) -> bool:
    """Tell whether `run` may call a recipe."""
    return recipe in ALLOWED_RECIPES


def _dispatch(args: argparse.Namespace, store: LeaseStore) -> int:
    """Run the chosen command.

    Args:
        args: The parsed command line.
        store: The lease store.

    Returns:
        The exit code of the command.
    """
    if args.command == "status":
        status(store, args.owner)
        return 0
    holder = current_holder(Path.cwd())
    match args.command:
        case "claim":
            claim(store, holder, args.minutes)
        case "release":
            release(store, holder)
        case "up":
            request = UpRequest(args.wait, Extras(dict(args.env), args.compose_file))
            return up(store, args.owner, holder, request)
        case "run":
            return run_recipe(store, args.owner, holder, args.recipe, args.recipe_args)
        case "oidc" | "lakekeeper" | "zitadel":
            return run_recipe(store, args.owner, holder, f"_beelink-{args.command}", args.recipe_args)
        case "down":
            return down(store, args.owner, holder)
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run a command.

    Args:
        argv: Command line arguments. None means `sys.argv`.

    Returns:
        The exit code. It is 0 on success, 75 for a busy stack, 1 for a refusal
        and 2 for a usage error. `up`, `run`, `oidc`, `lakekeeper`, `zitadel` and
        `down` pass on the exit code of the owner recipe.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    args = build_parser().parse_args(argv)
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime:
        logger.error("XDG_RUNTIME_DIR is not set")
        return EXIT_REFUSED
    store = LeaseStore(Path(runtime) / RUNTIME_SUBDIR)
    if args.command == "run" and not _recipe_allowed(args.recipe):
        logger.error("recipe not allowed: %s", args.recipe)
        return EXIT_USAGE
    try:
        code = _dispatch(args, store)
    except StackBusyError as err:
        logger.error("%s", err)  # noqa: TRY400
        return EXIT_BUSY
    except StackRefusedError as err:
        logger.error("%s", err)  # noqa: TRY400
        return EXIT_REFUSED
    return code


if __name__ == "__main__":
    sys.exit(main())
