"""Compare a saved tofu plan with the state, and stop a plan that re-creates an existing object.

The plan guard reads the address list of the state and the JSON of the plan.
It reports a create of an address that is already in the state, and a delete under a protected prefix.
Run through just _ovhcloud-guarded-apply, just padc-hub-apply, just padc-access, just prod-bootstrap and padc-tofu.
The module uses only the standard library and runs under Python 3.11.
"""

import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import NotRequired, TypedDict

logger = logging.getLogger(__name__)

TAINTED_REASON = "replace_because_tainted"
ARGUMENT_COUNT = 4
PREVIEW_LENGTH = 80
USAGE = "usage: plan_guard <state_file> <plan_file> <retry> <protected_prefix>"


class ChangeBody(TypedDict):
    """The change of one resource in a plan."""

    actions: list[str]


class ResourceChange(TypedDict):
    """One entry of ``resource_changes`` in a plan."""

    address: str
    change: ChangeBody
    action_reason: NotRequired[str]


@dataclass(frozen=True)
class Finding:
    """A change that the recipe does not apply."""

    address: str
    actions: tuple[str, ...]
    tainted: bool

    def describe(self) -> str:
        """Return the address with its actions, and the word tainted when it applies."""
        suffix = ", tainted" if self.tainted else ""
        return f"{self.address} ({'/'.join(self.actions)}{suffix})"


def find_false_recreates(
    existing: frozenset[str], changes: list[ResourceChange], protected_prefix: str
) -> list[Finding]:
    """Return the changes that create a known address or delete protected storage.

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
        if creates_known or deletes_protected:
            tainted = resource.get("action_reason") == TAINTED_REASON
            findings.append(Finding(address, tuple(actions), tainted))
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
    head = "the plan creates objects that are already in the state, or deletes protected storage, so the recipe does not apply it:"
    if any(f.tainted for f in findings):
        advice = (
            "A tainted object was only half made, and a new run does not help."
            ' See "Recover tainted DuckLake storage" in docs/06-deployment.md.'
        )
    else:
        advice = (
            "The OVHcloud API can answer 404 for an object that exists (#261)."
            f" Run {retry} again."
            ' If an object is really gone, see "Recover a falsely deleted object" in docs/06-deployment.md.'
        )
    return "\n".join([head, *(f.describe() for f in findings), advice])


def main(argv: list[str]) -> int:
    """Check a saved plan against the state.

    Args:
        argv: The state file, the plan file, the retry command and the protected prefix.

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
    findings = find_false_recreates(existing, changes, protected_prefix)
    if findings:
        logger.error("%s", format_stop(findings, retry))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
