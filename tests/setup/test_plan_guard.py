"""Tests for the plan guard that stops a false re-create in a saved plan."""

import ast
import json
import logging
import sys
from pathlib import Path

import pytest

from srdp.setup import plan_guard
from srdp.setup.plan_guard import (
    Finding,
    ResourceChange,
    find_false_recreates,
    format_stop,
    main,
    parse_plan,
    parse_state_list,
)

BUCKET = "module.storage.ovh_cloud_storage_object_bucket.ducklake"
PREFIX = "module.storage."
RETRY = "just padc-apply dev"


def _change(address: str, actions: list[str], reason: str | None = None) -> ResourceChange:
    change: ResourceChange = {"address": address, "change": {"actions": actions}}
    if reason is not None:
        change["action_reason"] = reason
    return change


@pytest.mark.parametrize(
    ("address", "prefix"),
    [
        (BUCKET, PREFIX),
        ("module.storage.ovh_cloud_project_user_s3_credential.ducklake_writer", PREFIX),
        ("module.cluster.ovh_cloud_project_kube.this", ""),
    ],
)
def test_create_of_known_address_stops(address: str, prefix: str) -> None:
    """A create of an address that is in the state gives a finding."""
    findings = find_false_recreates(frozenset({address}), [_change(address, ["create"])], prefix)
    assert [f.describe() for f in findings] == [f"{address} (create)"]


def test_first_create_passes() -> None:
    """A create with an empty state gives no finding."""
    assert find_false_recreates(frozenset(), [_change(BUCKET, ["create"])], PREFIX) == []


def test_whole_address_match() -> None:
    """A state address that only starts with the address does not match."""
    assert find_false_recreates(frozenset({f"{BUCKET}_old"}), [_change(BUCKET, ["create"])], PREFIX) == []


@pytest.mark.parametrize("actions", [["delete"], ["delete", "create"], ["create", "delete"]])
def test_storage_delete_stops(actions: list[str]) -> None:
    """A delete under the protected prefix gives a finding, also with an empty state."""
    assert len(find_false_recreates(frozenset(), [_change(BUCKET, actions)], PREFIX)) == 1


@pytest.mark.parametrize("actions", [["delete", "create"], ["create", "delete"]])
def test_replace_outside_storage_passes(actions: list[str]) -> None:
    """A replace outside the protected prefix gives no finding."""
    address = "module.cluster.x.y"
    assert find_false_recreates(frozenset({address}), [_change(address, actions)], PREFIX) == []


def test_delete_without_prefix_passes() -> None:
    """An empty prefix protects nothing."""
    assert find_false_recreates(frozenset(), [_change(BUCKET, ["delete"])], "") == []


def test_tainted_storage_described() -> None:
    """A replace because of taint shows the word tainted."""
    change = _change(BUCKET, ["delete", "create"], "replace_because_tainted")
    findings = find_false_recreates(frozenset({BUCKET}), [change], PREFIX)
    assert [f.describe() for f in findings] == [f"{BUCKET} (delete/create, tainted)"]


@pytest.mark.parametrize("action", ["no-op", "read", "update"])
def test_noop_and_read_pass(action: str) -> None:
    """A no-op, read or update of a known address gives no finding."""
    assert find_false_recreates(frozenset({BUCKET}), [_change(BUCKET, [action])], PREFIX) == []


def test_blank_state_lines_ignored() -> None:
    """Blank lines and spaces in the state list do not count."""
    assert parse_state_list("a\n\n  \nb\n") == frozenset({"a", "b"})


def test_plan_without_changes() -> None:
    """A plan without resource_changes has no changes."""
    assert parse_plan("{}") == []


@pytest.mark.parametrize("text", ["", "not json", "[]"])
def test_unreadable_plan_fails(text: str) -> None:
    """A plan that is not a JSON object raises ValueError."""
    with pytest.raises(ValueError, match="plan"):
        parse_plan(text)


def test_stop_message_names_issue() -> None:
    """The message for a false re-create names the issue and the retry command."""
    message = format_stop([Finding(BUCKET, ("create",), tainted=False)], RETRY)
    assert "#261" in message
    assert "Run just padc-apply dev again" in message
    assert "Recover a falsely deleted object" in message


def test_tainted_message_skips_rerun() -> None:
    """The message for a tainted object points to the recovery and not to a new run."""
    message = format_stop([Finding(BUCKET, ("delete", "create"), tainted=True)], RETRY)
    assert "docs/06-deployment.md" in message
    assert "Recover tainted DuckLake storage" in message
    assert "again." not in message


def test_main_exit_codes(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Findings give 1 and the message, none give 0, a bad plan gives 2, a bad call gives 2."""
    state = tmp_path / "state"
    state.write_text(f"{BUCKET}\n")
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"resource_changes": [_change(BUCKET, ["create"])]}))
    with caplog.at_level(logging.ERROR):
        assert main([str(state), str(plan), RETRY, PREFIX]) == 1
    assert f"{BUCKET} (create)" in caplog.text

    plan.write_text(json.dumps({"resource_changes": [_change(BUCKET, ["no-op"])]}))
    assert main([str(state), str(plan), RETRY, PREFIX]) == 0

    plan.write_text("not json")
    assert main([str(state), str(plan), RETRY, PREFIX]) == 2
    assert main([str(state), str(tmp_path / "missing"), RETRY, PREFIX]) == 2
    assert main([str(state), str(plan), RETRY]) == 2


def test_guard_source_is_stdlib_py311() -> None:
    """The guard parses as Python 3.11 and imports only the stdlib."""
    source = Path(plan_guard.__file__).read_text()
    tree = ast.parse(source, feature_version=(3, 11))
    roots = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            roots |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            roots.add((node.module or "").split(".")[0])
    assert roots <= set(sys.stdlib_module_names)
