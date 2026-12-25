"""Tests for the plan guard that stops a false re-create in a saved plan."""

import ast
import json
import logging
import re
import sys
from pathlib import Path

import pytest

from srdp.setup import plan_guard
from srdp.setup.plan_guard import (
    DESTROY_MODE,
    PROTECTED_TYPES,
    STATE_BUCKET,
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
CLUSTER = "module.cluster.ovh_cloud_project_kube.this"
CLUSTER_TYPE = "ovh_cloud_project_kube"
RENAME_SECTION = '"Pad C: rename a cloud resource" in docs/06-deployment.md'
OVHCLOUD_DIR = Path(__file__).resolve().parents[2] / "deploy/opentofu/ovhcloud"
RESOURCE = re.compile(r'^\s*resource\s+"(\w+)"', re.MULTILINE)
KIND_WORDS = frozenset(
    {
        "kube",
        "cluster",
        "database",
        "network",
        "vrack",
        "subnet",
        "loadbalancer",
        "iploadbalancing",
        "storage",
        "bucket",
    }
)
# Parts and links of a protected object. A plan may replace them.
CHILD_TYPES = frozenset(
    {
        "ovh_cloud_loadbalancer_listener",
        "ovh_cloud_loadbalancer_pool",
        "ovh_cloud_loadbalancer_pool_member",
        "ovh_cloud_project_database_integration",
        "ovh_cloud_project_database_kafka_acl",
        "ovh_cloud_project_database_kafka_topic",
        "ovh_cloud_project_database_postgresql_user",
        "ovh_cloud_project_database_user",
        "ovh_cloud_project_kube_iprestrictions",
        "ovh_cloud_project_kube_nodepool",
        "ovh_cloud_storage_object_bucket_lifecycle",
        "ovh_vrack_cloudproject",
    }
)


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


@pytest.mark.parametrize("reason", ["replace_because_tainted", None], ids=["tainted", "not-tainted"])
def test_state_bucket_delete_advice(reason: str | None) -> None:
    """A delete of the state bucket gives no rename advice and names no destroy recipe."""
    change = _change(STATE_BUCKET, ["delete"], reason, resource_type="ovh_cloud_storage_object_bucket")
    message = format_stop(find_false_recreates(frozenset(), [change], ""), RETRY)
    assert RENAME_SECTION not in message
    assert "destroy recipe" not in message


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


@pytest.mark.parametrize("actions", [["delete"], ["delete", "create"], ["create", "delete"]])
@pytest.mark.parametrize(
    "resource_type",
    [
        "ovh_cloud_project_kube",
        "ovh_cloud_project_database",
        "ovh_cloud_project_database_database",
        "ovh_cloud_network_private_vrack",
        "ovh_cloud_network_private_vrack_subnet",
        "ovh_cloud_loadbalancer",
        "ovh_cloud_storage_object_bucket",
    ],
)
def test_protected_type_delete_stops(resource_type: str, actions: list[str]) -> None:
    """A delete or replace of a protected type gives a finding, without a prefix and with an empty state."""
    address = f"module.x.{resource_type}.this"
    (finding,) = find_false_recreates(frozenset(), [_change(address, actions, resource_type=resource_type)], "")
    assert finding == Finding(address, tuple(actions), tainted=False, protected=True)


@pytest.mark.parametrize("actions", [["update"], ["no-op"], ["create"], ["forget"]])
def test_protected_type_without_delete_passes(actions: list[str]) -> None:
    """A rename in place, a no-op, a first create and a forget of a cluster pass."""
    change = _change(CLUSTER, actions, resource_type=CLUSTER_TYPE)
    assert find_false_recreates(frozenset(), [change], "") == []


def test_mesh_router_replace_passes() -> None:
    """A plan that replaces only the mesh router and its cloud_init gives no finding."""
    router = "module.mesh_router[0]."
    changes = [
        _change(f"{router}terraform_data.cloud_init", ["delete", "create"], resource_type="terraform_data"),
        _change(f"{router}ovh_cloud_instance.this", ["delete", "create"], resource_type="ovh_cloud_instance"),
        _change(CLUSTER, ["no-op"], resource_type=CLUSTER_TYPE),
    ]
    assert find_false_recreates(frozenset(c["address"] for c in changes), changes, PREFIX) == []


def test_protected_message_names_section() -> None:
    """The message names the address, the actions and the section with the separate steps."""
    message = format_stop([Finding(CLUSTER, ("delete", "create"), tainted=False, protected=True)], RETRY)
    assert f"{CLUSTER} (delete/create)" in message
    assert RENAME_SECTION in message
    assert "#261" not in message
    assert "again." not in message


def test_protected_tainted_message() -> None:
    """A tainted cluster points to the taint recovery and to the separate steps."""
    message = format_stop([Finding(CLUSTER, ("delete", "create"), tainted=True, protected=True)], RETRY)
    assert "Recover tainted DuckLake storage" in message
    assert RENAME_SECTION in message


def test_mixed_message_holds_both_advices() -> None:
    """A false create next to a replaced cluster gives both addresses and both advices."""
    findings = [
        Finding(BUCKET, ("create",), tainted=False),
        Finding(CLUSTER, ("delete", "create"), tainted=False, protected=True),
    ]
    message = format_stop(findings, RETRY)
    assert BUCKET in message
    assert CLUSTER in message
    assert "#261" in message
    assert RENAME_SECTION in message


def _unlisted_types(root: Path) -> set[str]:
    """Return the resource types under root of a protected kind that no list holds."""
    types = {
        resource_type
        for path in root.rglob("*.tf")
        if ".terraform" not in path.parts
        for resource_type in RESOURCE.findall(path.read_text())
        if KIND_WORDS.intersection(resource_type.split("_"))
    }
    return types - PROTECTED_TYPES - CHILD_TYPES


def test_ovhcloud_types_are_listed() -> None:
    """Each OVHcloud resource type of a protected kind is in PROTECTED_TYPES or is a known child."""
    assert any(OVHCLOUD_DIR.rglob("*.tf"))
    assert _unlisted_types(OVHCLOUD_DIR) == set()


def test_unlisted_type_is_found(tmp_path: Path) -> None:
    """The scan reads nested roots, reports a new bucket type and skips the provider cache."""
    root = tmp_path / "new/envs/dev"
    (root / ".terraform").mkdir(parents=True)
    (root / "main.tf").write_text(
        'resource "ovh_cloud_project_storage" "x" {}\nresource "ovh_cloud_project_kube" "y" {}\n'
    )
    (root / ".terraform/main.tf").write_text('resource "ovh_other_bucket" "x" {}\n')
    assert _unlisted_types(tmp_path) == {"ovh_cloud_project_storage"}


def test_rename_section_exists() -> None:
    """The section that the guard names is a heading in the deployment guide."""
    guide = Path(__file__).resolve().parents[2] / "docs/06-deployment.md"
    assert "## Pad C: rename a cloud resource" in guide.read_text().splitlines()
