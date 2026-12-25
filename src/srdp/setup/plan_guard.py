"""Compare a saved tofu plan with the state, and stop a plan that re-creates an existing object.

The plan guard reads the address list of the state and the JSON of the plan.
It reports a create of an address that is already in the state, and a delete under a protected prefix.
It also reports a delete or replace of a resource type in PROTECTED_TYPES.
Run through just _ovhcloud-guarded-apply, just padc-hub-apply, just padc-access, just prod-bootstrap and padc-tofu.
With the argument --destroy the guard accepts only a plan that destroys, and stops a plan that creates, changes or deletes a Secret Manager secret.
The module uses only the standard library and runs under Python 3.11.
"""

import json
import logging
import sys
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import NotRequired, TypedDict

logger = logging.getLogger(__name__)

TAINTED_REASON = "replace_because_tainted"
ARGUMENT_COUNT = 4
PREVIEW_LENGTH = 80
DESTROY_MODE = "--destroy"
STATE_BUCKET = "ovh_cloud_storage_object_bucket.state"
SECRET_TYPE = "ovh_okms_secret"  # noqa: S105  # resource type, no credential
USAGE = "usage: plan_guard <state_file> <plan_file> <retry> <protected_prefix|--destroy>"
DESTROY_ACTIONS = (["delete"], ["forget"], ["no-op"])
PROTECTED_TYPES = frozenset(
    {
        "ovh_cloud_loadbalancer",
        "ovh_cloud_network_private_vrack",
        "ovh_cloud_network_private_vrack_subnet",
        "ovh_cloud_project_database",
        "ovh_cloud_project_database_database",
        "ovh_cloud_project_kube",
        "ovh_cloud_storage_object_bucket",
    }
)


class ChangeBody(TypedDict):
    """The change of one resource in a plan."""

    actions: list[str]


class ResourceChange(TypedDict):
    """One entry of ``resource_changes`` in a plan."""

    address: str
    change: ChangeBody
    action_reason: NotRequired[str]
    type: NotRequired[str]
    mode: NotRequired[str]


@dataclass(frozen=True)
class Finding:
    """A change that the recipe does not apply."""

    address: str
    actions: tuple[str, ...]
    tainted: bool
    protected: bool = False

    def describe(self) -> str:
        """Return the address with its actions, and the word tainted when it applies."""
        suffix = ", tainted" if self.tainted else ""
        return f"{self.address} ({'/'.join(self.actions)}{suffix})"


class DestroyRule(StrEnum):
    """A rule that a destroy plan breaks."""

    NOT_A_DESTROY = "creates, changes or replaces an object"
    DELETES_SECRET = "deletes a Secret Manager secret"  # noqa: S105  # message text, no credential


@dataclass(frozen=True)
class Violation:
    """A change that a destroy plan may not hold."""

    address: str
    actions: tuple[str, ...]
    rule: DestroyRule

    def describe(self) -> str:
        """Return the address with its actions and the broken rule."""
        return f"{self.address} ({'/'.join(self.actions)}): {self.rule}"


def find_destroy_violations(changes: list[ResourceChange]) -> list[Violation]:
    """Return the changes that a destroy plan may not hold.

    Args:
        changes: The resource changes of the plan.

    Returns:
        The violations, in plan order, with at most one for each change.
    """
    violations: list[Violation] = []
    for resource in changes:
        address, actions = resource["address"], resource["change"]["actions"]
        is_data_read = actions == ["read"] and resource.get("mode") == "data"
        if actions not in DESTROY_ACTIONS and not is_data_read:
            violations.append(Violation(address, tuple(actions), DestroyRule.NOT_A_DESTROY))
        elif (
            actions == ["delete"]
            and resource.get("type") == SECRET_TYPE
            and resource.get("mode", "managed") == "managed"
        ):
            violations.append(Violation(address, tuple(actions), DestroyRule.DELETES_SECRET))
    return violations


def find_false_recreates(
    existing: frozenset[str], changes: list[ResourceChange], protected_prefix: str
) -> list[Finding]:
    """Return the changes that create a known address, delete protected storage or delete a protected type.

    A replace counts as a delete.

    Args:
        existing: The addresses in the state.
        changes: The resource changes of the plan.
        protected_prefix: The address prefix of objects that a plan may not delete. Empty protects nothing.

    Returns:
        The findings, in plan order.
    """
    findings: list[Finding] = []
    for resource in changes:
        address, actions = resource["address"], resource["change"]["actions"]
        creates_known = actions == ["create"] and address in existing
        deletes_protected = bool(protected_prefix) and address.startswith(protected_prefix) and "delete" in actions
        protected = (
            "delete" in actions
            and resource.get("type") in PROTECTED_TYPES
            and resource.get("mode", "managed") == "managed"
        )
        if creates_known or deletes_protected or protected:
            tainted = resource.get("action_reason") == TAINTED_REASON
            findings.append(Finding(address, tuple(actions), tainted, protected))
    return findings


def parse_state_list(text: str) -> frozenset[str]:
    """Return the addresses of ``tofu state list``, one for each non-blank line."""
    return frozenset(line.strip() for line in text.splitlines() if line.strip())


def parse_plan(text: str) -> list[ResourceChange]:
    """Return the resource changes of the JSON of a plan.

    Raises:
        ValueError: If the text is not a JSON object. The message holds its first 80 characters.
    """
    preview = text[:PREVIEW_LENGTH]
    try:
        plan = json.loads(text)
    except json.JSONDecodeError as err:
        msg = f"the plan is not JSON: {preview!r}"
        raise ValueError(msg) from err
    if not isinstance(plan, dict):
        msg = f"the plan is not a JSON object: {preview!r}"
        raise ValueError(msg)  # noqa: TRY004  # the caller handles one error type
    return plan.get("resource_changes", [])


def format_stop(findings: list[Finding], retry: str) -> str:
    """Return the message that explains why the recipe does not apply the plan."""
    head = (
        "the plan creates objects that are already in the state, deletes protected storage,"
        " or deletes or replaces a protected object, so the recipe does not apply it:"
    )
    advice: list[str] = []
    state_bucket = [f for f in findings if f.address == STATE_BUCKET and "delete" in f.actions]
    if any(f.tainted for f in state_bucket):
        advice.append(
            "The OpenTofu state bucket is tainted, and a new run does not help."
            ' See the steps for a failed first bootstrap under "Pad C: accounts per environment"'
            " in docs/06-deployment.md. That section also names the differences for path B (just prod-bootstrap)."
        )
    elif state_bucket:
        advice.append(
            "A delete of the OpenTofu state bucket loses the state of the stacks, and a new run gives the same plan."
            " Compare the bucket name in deploy/opentofu/ovhcloud/bootstrap/main.tf with the bucket in the state."
        )
    elif any(f.tainted for f in findings):
        advice.append(
            "A tainted object was only half made, and a new run does not help."
            ' See "Recover tainted DuckLake storage" in docs/06-deployment.md.'
        )
    elif any(not f.protected for f in findings):
        advice.append(
            "The OVHcloud API can answer 404 for an object that exists (#261)."
            f" Run {retry} again."
            ' If an object is really gone, see "Recover a falsely deleted object" in docs/06-deployment.md.'
        )
    if any(f.protected and f.address != STATE_BUCKET for f in findings):
        advice.append(
            "A rename can show a false replacement."
            ' Do the steps of "Pad C: rename a cloud resource" in docs/06-deployment.md, one address at a time.'
            " No recipe removes a single protected object. A destroy recipe removes the whole stack and its data,"
            ' see "Pad C: public load balancer" in docs/06-deployment.md.'
        )
    return "\n".join([head, *(f.describe() for f in findings), *advice])


def format_destroy_stop(violations: list[Violation]) -> str:
    """Return the message that explains why the recipe does not apply the destroy plan."""
    head = "the destroy plan breaks a destroy rule, so padc-tofu does not apply it:"
    advice: list[str] = []
    rules = {v.rule for v in violations}
    if DestroyRule.DELETES_SECRET in rules:
        advice.append(
            "The apply account may not delete in Secret Manager."
            " Remove each secret from the state with tofu state rm <address> on your own machine,"
            " then run atlantis plan on the destroy PR again."
        )
    if DestroyRule.NOT_A_DESTROY in rules:
        advice.append("A destroy PR changes nothing but the file DESTROY.")
    return "\n".join([head, *(v.describe() for v in violations), *advice])


def main(argv: list[str]) -> int:
    """Check a saved plan against the state.

    Args:
        argv: The state file, the plan file, the retry command and the protected prefix or --destroy.

    Returns:
        0 when the plan may run, 1 when it has findings, 2 on a bad call or an unreadable file.
    """
    logging.basicConfig(format="%(message)s")
    if len(argv) != ARGUMENT_COUNT:
        logger.error(USAGE)
        return 2
    state_file, plan_file, retry, protected_prefix = argv
    try:
        existing = parse_state_list(Path(state_file).read_text())
        changes = parse_plan(Path(plan_file).read_text())
    except (ValueError, OSError) as err:
        logger.error("cannot read the plan or the state: %s", err)  # noqa: TRY400  # message only, no trace
        return 2
    if protected_prefix == DESTROY_MODE:
        violations = find_destroy_violations(changes)
        if violations:
            logger.error("%s", format_destroy_stop(violations))
            return 1
        return 0
    findings = find_false_recreates(existing, changes, protected_prefix)
    if findings:
        logger.error("%s", format_stop(findings, retry))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
