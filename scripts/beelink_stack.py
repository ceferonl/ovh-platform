# SPDX-License-Identifier: MPL-2.0
"""Lease logic for the shared Compose stack on the Beelink.

One lease file names the worktree that may change the stack.
This module holds the pure functions that decide who gets the lease.
"""

import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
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
