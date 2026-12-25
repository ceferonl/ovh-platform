"""Tests for the plan guard that stops a false re-create in a saved plan."""

import ast
import json
import logging
import sys
from pathlib import Path

import pytest

from srdp.setup import plan_guard
from srdp.setup.plan_guard import (
    DESTROY_MODE,
    DestroyRule,
    Finding,
    ResourceChange,
    find_destroy_violations,
    find_false_recreates,
    format_destroy_stop,
    format_stop,
    main,
    parse_plan,
    parse_state_list,
)

BUCKET = "module.storage.ovh_cloud_storage_object_bucket.ducklake"
PREFIX = "module.storage"
RETRY = "just padc-apply dev"


def _change(
    address: str,
    actions: list[str],
    reason: str | None = None,
    *,
    resource_type: str | None = None,
    mode: str | None = None,
) -> ResourceChange:
    change: ResourceChange = {"address": address, "change": {"actions": actions}}
    if reason is not None:
        change["action_reason"] = reason
    if resource_type is not None:
        change["type"] = resource_type
    if mode is not None:
        change["mode"] = mode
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


def test_per_service_user_delete_stops() -> None:
    """The prefix without a dot also covers a user of module.storage_per_service."""
    address = 'module.storage_per_service.ovh_cloud_project_user.service["hr"]'
    assert len(find_false_recreates(frozenset(), [_change(address, ["delete"])], PREFIX)) == 1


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


@pytest.mark.parametrize(
    ("tainted", "expected"),
    [(False, "bootstrap/main.tf"), (True, "Pad C: accounts per environment")],
    ids=["replace", "tainted"],
)
def test_state_bucket_message(*, tainted: bool, expected: str) -> None:
    """A delete of the state bucket gives advice for the state bucket, without a new run."""
    finding = Finding("ovh_cloud_storage_object_bucket.state", ("delete", "create"), tainted=tainted)
    message = format_stop([finding], RETRY)
    assert "OpenTofu state bucket" in message
    assert expected in message
    assert "DuckLake" not in message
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


def test_destroy_plan_passes() -> None:
    """Deletes, forgets, no-ops and reads of data sources are a destroy."""
    changes = [
        _change("module.cluster.ovh_cloud_project_kube.this", ["delete"]),
        _change("ovh_okms_secret.old", ["forget"], resource_type="ovh_okms_secret"),
        _change("ovh_okms_secret.kept", ["no-op"], resource_type="ovh_okms_secret"),
        _change("data.kubernetes_nodes.all", ["read"], mode="data"),
    ]
    assert find_destroy_violations(changes) == []


@pytest.mark.parametrize("actions", [["create"], ["update"], ["delete", "create"], ["create", "delete"]])
def test_destroy_stops_create_or_update(actions: list[str]) -> None:
    """A plan that makes or changes an object is no destroy."""
    (violation,) = find_destroy_violations([_change("module.network.x", actions)])
    assert violation.rule is DestroyRule.NOT_A_DESTROY


def test_destroy_stops_managed_read() -> None:
    """A read counts only for a data source; a missing mode counts as managed."""
    (violation,) = find_destroy_violations([_change("module.network.x", ["read"])])
    assert violation.rule is DestroyRule.NOT_A_DESTROY


@pytest.mark.parametrize("mode", ["managed", None])
def test_destroy_stops_secret_delete(mode: str | None) -> None:
    """A delete of ovh_okms_secret stops, also without a mode in the plan."""
    change = _change("module.secrets.ovh_okms_secret.db", ["delete"], resource_type="ovh_okms_secret", mode=mode)
    (violation,) = find_destroy_violations([change])
    assert violation.rule is DestroyRule.DELETES_SECRET


def test_destroy_allows_storage_delete() -> None:
    """The destroy mode lets module.storage go."""
    assert find_destroy_violations([_change(BUCKET, ["delete"])]) == []


def test_destroy_message_names_state_rm() -> None:
    """The stop names the address, the rule and tofu state rm for a secret."""
    change = _change("module.secrets.ovh_okms_secret.db", ["delete"], resource_type="ovh_okms_secret")
    text = format_destroy_stop(find_destroy_violations([change]))
    assert "module.secrets.ovh_okms_secret.db (delete)" in text
    assert str(DestroyRule.DELETES_SECRET) in text
    assert "tofu state rm" in text


def test_destroy_message_names_destroy_file() -> None:
    """The stop for a create says that a destroy PR changes only the file DESTROY."""
    text = format_destroy_stop(find_destroy_violations([_change("module.network.x", ["create"])]))
    assert "changes nothing but the file DESTROY" in text


def test_main_destroy_mode(tmp_path: Path) -> None:
    """--destroy lets a pure destroy pass and stops a create."""
    state = tmp_path / "state"
    state.write_text("")
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"resource_changes": [_change(BUCKET, ["delete"])]}))
    assert main([str(state), str(plan), RETRY, DESTROY_MODE]) == 0
    plan.write_text(json.dumps({"resource_changes": [_change(BUCKET, ["create"])]}))
    assert main([str(state), str(plan), RETRY, DESTROY_MODE]) == 1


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
