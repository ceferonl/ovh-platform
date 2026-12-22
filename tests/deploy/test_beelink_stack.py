# SPDX-License-Identifier: MPL-2.0
"""Tests for the lease logic of scripts/beelink_stack.py."""

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 22, 7, 10, tzinfo=UTC)


@pytest.fixture(scope="module")
def stack() -> ModuleType:
    """Load scripts/beelink_stack.py as a module."""
    spec = importlib.util.spec_from_file_location("beelink_stack", REPO_ROOT / "scripts" / "beelink_stack.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["beelink_stack"] = module
    spec.loader.exec_module(module)
    return module


def lease_of(stack, worktree, minutes=60, commit=None, since=NOW):
    """Build a lease for issue-25-x that expires `minutes` after `since`."""
    return stack.Lease(str(worktree), "issue-25-x", commit, since, since + timedelta(minutes=minutes))


def test_take_lease_on_free_stack(stack, tmp_path):
    """No current lease gives a fresh lease without a deployed commit."""
    lease = stack.take_lease(None, stack.Holder(str(tmp_path), "b"), 60, NOW)
    assert (lease.worktree, lease.deployed_commit, lease.since, lease.expires) == (
        str(tmp_path),
        None,
        NOW,
        NOW + timedelta(minutes=60),
    )


def test_take_lease_refuses_active_foreign(stack, tmp_path):
    """An active lease of another worktree raises StackBusyError."""
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(stack.StackBusyError) as err:
        stack.take_lease(lease_of(stack, other), stack.Holder(str(tmp_path), "b"), 60, NOW)
    assert err.value.lease.worktree == str(other)
    assert str(err.value) == stack.busy_message(err.value.lease)


def test_take_lease_after_expiry(stack, tmp_path):
    """An expired foreign lease gives a new lease without a commit."""
    other = tmp_path / "other"
    other.mkdir()
    current = lease_of(stack, other, minutes=5, commit="abc")
    later = NOW + timedelta(minutes=10)
    lease = stack.take_lease(current, stack.Holder(str(tmp_path), "b"), 60, later)
    assert (lease.worktree, lease.branch, lease.deployed_commit) == (
        str(tmp_path),
        "b",
        None,
    )
    assert (lease.since, lease.expires) == (later, later + timedelta(minutes=60))


def test_take_lease_of_vanished_worktree(stack, tmp_path):
    """A lease of a missing directory is taken over before it expires."""
    current = lease_of(stack, tmp_path / "gone", commit="abc")
    lease = stack.take_lease(current, stack.Holder(str(tmp_path), "b"), 60, NOW)
    assert (lease.worktree, lease.deployed_commit) == (str(tmp_path), None)


def test_extend_never_shortens_claim(stack, tmp_path):
    """A shorter take by the holder keeps the longer expiry."""
    started = NOW - timedelta(minutes=30)
    current = lease_of(stack, tmp_path, minutes=180, commit="abc", since=started)
    lease = stack.take_lease(current, stack.Holder(str(tmp_path), "b"), 60, NOW)
    assert (lease.expires, lease.deployed_commit, lease.since) == (
        current.expires,
        "abc",
        started,
    )


def test_extend_moves_expiry_forward(stack, tmp_path):
    """A later take by the holder moves the expiry to now plus minutes."""
    current = lease_of(stack, tmp_path, minutes=5)
    later = NOW + timedelta(minutes=10)
    lease = stack.take_lease(current, stack.Holder(str(tmp_path), "b"), 60, later)
    assert lease.expires == later + timedelta(minutes=60)


def test_old_holder_keeps_expired_lease(stack, tmp_path):
    """The same worktree keeps its deployed commit after expiry."""
    current = lease_of(stack, tmp_path, minutes=5, commit="abc")
    later = NOW + timedelta(minutes=30)
    lease = stack.take_lease(current, stack.Holder(str(tmp_path), "b"), 60, later)
    assert lease.deployed_commit == "abc"
    assert lease.expires == later + timedelta(minutes=60)


def test_active_lease_none_without_lease(stack):
    """No lease means no active lease."""
    assert stack.active_lease(None, NOW) is None


def test_active_lease_ends_at_expiry(stack, tmp_path):
    """A lease with expires equal to now is not active."""
    lease = lease_of(stack, tmp_path, minutes=0)
    assert stack.active_lease(lease, NOW) is None
    assert stack.active_lease(lease, NOW - timedelta(minutes=1)) == lease


def test_lease_json_round_trip(stack, tmp_path):
    """dump_lease and parse_lease are inverse and use the five keys."""
    lease = lease_of(stack, tmp_path, commit="abc")
    assert stack.parse_lease(stack.dump_lease(lease)) == lease
    assert set(json.loads(stack.dump_lease(lease))) == {
        "worktree",
        "branch",
        "deployed_commit",
        "since",
        "expires",
    }


@pytest.mark.parametrize("text", ["{", '{"worktree": "x"}'])
def test_parse_lease_refuses_garbage(stack, text):
    """Invalid JSON or a missing key raises StackRefusedError."""
    with pytest.raises(stack.StackRefusedError):
        stack.parse_lease(text)


@pytest.mark.parametrize("field", ["worktree", "branch", "deployed_commit"])
def test_parse_lease_refuses_wrong_types(stack, tmp_path, field):
    """A non-string value in a text field raises StackRefusedError."""
    data = json.loads(stack.dump_lease(lease_of(stack, tmp_path)))
    data[field] = 5
    with pytest.raises(stack.StackRefusedError):
        stack.parse_lease(json.dumps(data))


def test_busy_message_names_holder(stack, tmp_path):
    """The busy message follows the block of spec section 4.5."""
    lines = stack.busy_message(lease_of(stack, tmp_path)).splitlines()
    assert lines[0] == "stack in use by issue-25-x"
    assert lines[1].split() == ["worktree", str(tmp_path)]
    assert lines[2].split()[0] == "since"
    assert lines[3].split()[0] == "expires"
    assert lines[-1] == "retry with: just beelink-up 9"


def test_foreign_containers_outside_owner(stack, tmp_path):
    """Only containers outside the owner directory are reported."""
    owner = tmp_path / "srdp-hhs-demo-stack"
    rows = f"srdp-postgres\t{owner}/deploy/docker\nsrdp-dagster-code-hhs\t{tmp_path}/srdp-hhs-demo/deploy/docker\n\n"
    assert stack.foreign_containers(rows, owner) == ["srdp-dagster-code-hhs"]
