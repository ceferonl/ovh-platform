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
import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

EXIT_BUSY = 75
EXIT_REFUSED = 1
EXIT_USAGE = 2
LEASE_MINUTES = 60
MAX_CLAIM_MINUTES = 480
RETRY_SECONDS = 15
UP_ARGS = ("--force-recreate", "--remove-orphans")

LEASE_KEYS = ("worktree", "branch", "deployed_commit", "since", "expires")
TIME_FORMAT = "%Y-%m-%d %H:%M"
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
class Lease:
    """The lease on the shared stack."""

    worktree: str
    branch: str
    deployed_commit: str | None
    since: datetime
    expires: datetime


class StackBusyError(Exception):
    """Another worktree holds an active lease.

    Attributes:
        lease: The lease of the current holder.
    """

    def __init__(self, lease: Lease) -> None:
        """Store the lease and set the busy message.

        Args:
            lease: The lease of the current holder.
        """
        super().__init__(busy_message(lease))
        self.lease = lease


class StackRefusedError(Exception):
    """The command is refused. The message gives the reason."""


def parse_lease(text: str) -> Lease:
    """Parse the JSON text of a lease file.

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
        return Lease(
            worktree=worktree,
            branch=branch,
            deployed_commit=commit,
            since=_parse_time(data["since"]),
            expires=_parse_time(data["expires"]),
        )
    except (ValueError, KeyError, TypeError) as err:
        msg = f"invalid lease: {err!r}"
        raise StackRefusedError(msg) from err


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
        JSON text with the five lease keys.
    """
    data = {
        "worktree": lease.worktree,
        "branch": lease.branch,
        "deployed_commit": lease.deployed_commit,
        "since": lease.since.isoformat(),
        "expires": lease.expires.isoformat(),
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
        raise StackBusyError(busy)
    return Lease(holder.worktree, holder.branch, None, now, expires)


def busy_message(lease: Lease) -> str:
    """Write the message for a busy stack.

    Args:
        lease: The lease of the current holder.

    Returns:
        A block with the holder, worktree, start time, expiry and a retry hint.
    """
    since = lease.since.astimezone().strftime(TIME_FORMAT)
    expires = lease.expires.astimezone().strftime(TIME_FORMAT)
    return "\n".join(
        (
            f"stack in use by {lease.branch}",
            f"  worktree  {lease.worktree}",
            f"  since     {since}",
            f"  expires   {expires}",
            f"retry with: just beelink-up {RETRY_HINT_MINUTES}",
        )
    )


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
            StackRefusedError: The file is not a valid lease. The message names the path.
        """
        try:
            text = self.lease_file.read_text()
        except FileNotFoundError:
            return None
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

        A foreign caller does not wait for a lock that is held.
        The holder waits for its own earlier command.

        Args:
            holder: The worktree that asks for the lock.

        Yields:
            The lease in the file, or None.

        Raises:
            StackBusyError: The lock is held and another worktree has an active lease.
        """
        self.directory.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        fd = os.open(self.lock_file, os.O_CREAT | os.O_RDWR, FILE_MODE)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                current = active_lease(self.read(), datetime.now(UTC))
                if current is not None and current.worktree != holder.worktree:
                    raise StackBusyError(current) from None
                fcntl.flock(fd, fcntl.LOCK_EX)
            yield self.read()
        finally:
            os.close(fd)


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
    except (subprocess.CalledProcessError, FileNotFoundError) as err:
        msg = f"git {' '.join(args)} failed in {worktree}"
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
        logger.info("held by %s", lease.branch)
        logger.info("  worktree  %s", lease.worktree)
        logger.info("  since     %s", lease.since.isoformat())
        logger.info("  expires   %s", lease.expires.isoformat())
        logger.info("  deployed  %s", lease.deployed_commit or "none")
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
    except (subprocess.CalledProcessError, FileNotFoundError) as err:
        msg = "docker ps failed"
        raise StackRefusedError(msg) from err
    return done.stdout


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
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run a command.

    Args:
        argv: Command line arguments. None means `sys.argv`.

    Returns:
        The exit code: 0 on success, 75 for a busy stack, 1 for a refusal.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    args = build_parser().parse_args(argv)
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime:
        logger.error("XDG_RUNTIME_DIR is not set")
        return EXIT_REFUSED
    store = LeaseStore(Path(runtime) / RUNTIME_SUBDIR)
    try:
        if args.command == "status":
            status(store, args.owner)
        else:
            holder = current_holder(Path.cwd())
            if args.command == "claim":
                claim(store, holder, args.minutes)
            else:
                release(store, holder)
    except StackBusyError as err:
        logger.error("%s", err)  # noqa: TRY400
        return EXIT_BUSY
    except StackRefusedError as err:
        logger.error("%s", err)  # noqa: TRY400
        return EXIT_REFUSED
    return 0


if __name__ == "__main__":
    sys.exit(main())
