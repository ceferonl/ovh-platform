# SPDX-License-Identifier: MPL-2.0
"""Replace the S3 user of one lake service on pad C, after its key leaked.

``plan-args <service>`` prints the value of ``TF_CLI_ARGS_plan``.
``save <service> <file>`` writes the current key to a file that does not exist yet.
``check-plan <env> <service> <state_file> <plan_file>`` stops a plan that does more or less than this replacement.
``is-new <service> <file>`` fails when the current key is the saved key.
``save`` and ``is-new`` read the JSON of the output ``lake_service_secrets`` on stdin.

Run through ``just padc-s3-key-replace <env> <service>``.
The module uses only the standard library. No message holds a key.
"""

import json
import logging
import sys
import tempfile
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from srdp.setup.okms_secrets import LAKE_SERVICES
from srdp.setup.plan_guard import ResourceChange, parse_plan, parse_state_list

logger = logging.getLogger(__name__)

MODULE = "module.storage_per_service"
RESOURCES = ("ovh_cloud_project_user", "ovh_cloud_project_user_s3_credential", "ovh_cloud_project_user_s3_policy")
SECRET_PATH = "srdp/srdp-ducklake-s3-"  # noqa: S105  # path prefix, not a secret
KEY_FIELDS = ("key-id", "secret")
CREATE = ["create"]
REPLACE_ACTIONS = (["delete", "create"], ["create", "delete"])
HARMLESS_ACTIONS = (["no-op"], ["read"])
USAGE = (
    "usage: padc_s3_key_replace plan-args <service> | save <service> <file>"
    " | check-plan <env> <service> <state_file> <plan_file> | is-new <service> <file>"
)


def service_addresses(service: str) -> tuple[str, str, str]:
    """Return the addresses of the user, the credential and the policy of a service.

    Raises:
        ValueError: If the service is unknown.
    """
    if service not in LAKE_SERVICES:
        msg = f"unknown service {service!r}, use one of {', '.join(LAKE_SERVICES)}"
        raise ValueError(msg)
    user, credential, policy = (f'{MODULE}.{resource}.service["{service}"]' for resource in RESOURCES)
    return user, credential, policy


def plan_arguments(service: str) -> str:
    """Return the value of ``TF_CLI_ARGS_plan``: -replace on the user and -target on the three addresses."""
    addresses = service_addresses(service)
    return " ".join([f"-replace='{addresses[0]}'", *(f"-target='{address}'" for address in addresses)])


def find_false_creates(existing: frozenset[str], changes: list[ResourceChange], service: str) -> list[str]:
    """Return the addresses of the service that the plan only creates while the state holds them."""
    addresses = service_addresses(service)
    return [
        change["address"]
        for change in changes
        if change["address"] in addresses and change["address"] in existing and change["change"]["actions"] == CREATE
    ]


def find_violations(existing: frozenset[str], changes: list[ResourceChange], service: str) -> list[str]:
    """Return why the plan may not run, or an empty list.

    Args:
        existing: The addresses in the state.
        changes: The resource changes of the plan.
        service: The service whose user the plan replaces.

    Returns:
        One line for each change that is not allowed, and for each object that the plan does not make again.
    """
    addresses = service_addresses(service)
    false_creates = find_false_creates(existing, changes, service)
    violations: list[str] = []
    for change in changes:
        address, actions = change["address"], change["change"]["actions"]
        described = f"{address} ({'/'.join(actions)})"
        if address not in addresses:
            if actions not in HARMLESS_ACTIONS:
                violations.append(f"{described}: only the S3 user of {service} may change")
        elif address in false_creates:
            violations.append(f"{described}: the state holds this object, so the leaked key can stay valid")
        elif actions != CREATE and actions not in REPLACE_ACTIONS:
            violations.append(f"{described}: the plan does not replace this object")
    planned = {change["address"] for change in changes}
    violations.extend(
        f"{address}: the plan does not make this object" for address in addresses if address not in planned
    )
    return violations


def state_rm_command(env: str, address: str) -> str:
    """Return the shell command that removes an address from the state, with quotes that survive the nested just calls."""
    escaped = address.replace('"', r"\\\"")
    return f"just _padc-tofu {env} APPLY state rm '{escaped}'"


def format_stop(env: str, service: str, violations: list[str], false_creates: list[str]) -> str:
    """Return the message that explains why the recipe does not apply the plan.

    Args:
        env: The environment, such as ``dev``.
        service: The service whose user the plan replaces.
        violations: The lines of ``find_violations``.
        false_creates: The addresses of ``find_false_creates``.
    """
    lines = ["the plan does not only replace the S3 user of the service, so the recipe does not apply it:", *violations]
    if false_creates:
        retry = f"just padc-s3-key-replace {env} {service}"
        lines += [
            f"The OVHcloud API can answer 404 for an object that exists (#261). Run {retry} again, that usually helps.",
            'If it stops again with the same address, see "Recover a falsely deleted object" in docs/06-deployment.md.',
            "Only if the OVHcloud console shows that the object is really gone, remove it from the state:",
            *(state_rm_command(env, address) for address in false_creates),
        ]
    return "\n".join(lines)


def parse_secrets(text: str) -> dict[str, dict[str, str]]:
    """Return the keys per Secret Manager path from the JSON of ``lake_service_secrets``.

    Raises:
        ValueError: If the text is not a JSON object. The message holds no part of the text.
    """
    try:
        secrets = json.loads(text)
    except json.JSONDecodeError:
        secrets = None
    if not isinstance(secrets, dict):
        msg = "the output lake_service_secrets is not a JSON object"
        raise ValueError(msg)  # noqa: TRY004  # the caller handles one error type
    return secrets


def current_key(secrets: Mapping[str, Mapping[str, str]], service: str) -> dict[str, str]:
    """Return the ``key-id`` and ``secret`` of a service.

    Raises:
        ValueError: If the output has no complete key for the service.
    """
    entry = secrets.get(f"{SECRET_PATH}{service}") or {}
    key = {field: entry.get(field) or "" for field in KEY_FIELDS}
    if not all(key.values()):
        msg = f"the output lake_service_secrets has no complete key for {service}"
        raise ValueError(msg)
    return key


def saved_key_id(saved: Path) -> str:
    """Return the ``key-id`` of a saved key.

    Raises:
        ValueError: If the file is not JSON with ``key-id`` and ``secret``. The message holds only the path.
    """
    try:
        key = json.loads(saved.read_text())
    except ValueError:
        key = None
    if not isinstance(key, dict) or not all(key.get(field) for field in KEY_FIELDS):
        msg = f"{saved} is not a JSON file with key-id and secret"
        raise ValueError(msg)
    return key["key-id"]


def save_key(secrets: Mapping[str, Mapping[str, str]], service: str, target: Path) -> bool:
    """Write the current key with mode 600, complete or not at all.

    Args:
        secrets: The output ``lake_service_secrets``.
        service: The service whose key is saved.
        target: The file to create.

    Returns:
        False when the file already exists. The file does not change then.

    Raises:
        ValueError: If the output has no complete key for the service.
    """
    if target.exists():
        return False
    key = current_key(secrets, service)
    # NamedTemporaryFile makes the file with mode 600, and a hard link never replaces an existing file.
    with tempfile.NamedTemporaryFile("w", dir=target.parent, prefix=f".{target.name}.") as draft:
        json.dump(key, draft)
        draft.flush()
        try:
            target.hardlink_to(draft.name)
        except FileExistsError:
            return False
    return True


def key_is_new(secrets: Mapping[str, Mapping[str, str]], service: str, saved: Path) -> bool:
    """Return whether the current key has another ``key-id`` than the saved key.

    Raises:
        ValueError: If the output or the file has no complete key.
    """
    return current_key(secrets, service)["key-id"] != saved_key_id(saved)


def run_save(service: str, target: Path, text: str) -> None:
    """Save the current key, or report the file that is already there with its date.

    Raises:
        ValueError: If the output or the existing file has no complete key.
    """
    if save_key(parse_secrets(text), service, target):
        logger.info("saved the current key of %s in %s", service, target)
        return
    saved_key_id(target)
    date = datetime.fromtimestamp(target.stat().st_mtime).astimezone().strftime("%Y-%m-%d %H:%M %Z")
    logger.warning(
        "%s exists since %s and stays unchanged. That is right after a run that stopped."
        " A file of an earlier leak holds another key: stop, move it away and run the recipe again.",
        target,
        date,
    )


def run_check_plan(env: str, service: str, state_file: Path, plan_file: Path) -> bool:
    """Return whether the plan may run, and log why not.

    Raises:
        ValueError: If the plan is not JSON.
        OSError: If a file is not readable.
    """
    existing = parse_state_list(state_file.read_text())
    changes = parse_plan(plan_file.read_text())
    violations = find_violations(existing, changes, service)
    if violations:
        logger.error("%s", format_stop(env, service, violations, find_false_creates(existing, changes, service)))
    return not violations


def main(argv: list[str]) -> int:
    """Run one command of the recipe.

    Args:
        argv: The command with its arguments, see the module docstring.

    Returns:
        0 on success, 1 when the plan or the key is refused, 2 on a bad call or bad input.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        match argv:
            case ["plan-args", service]:
                sys.stdout.write(plan_arguments(service))
            case ["save", service, target]:
                run_save(service, Path(target), sys.stdin.read())
            case ["check-plan", env, service, state_file, plan_file]:
                return 0 if run_check_plan(env, service, Path(state_file), Path(plan_file)) else 1
            case ["is-new", service, saved]:
                if not key_is_new(parse_secrets(sys.stdin.read()), service, Path(saved)):
                    logger.error("after the apply the output still holds the saved key of %s", service)
                    return 1
            case _:
                logger.error(USAGE)
                return 2
    except (ValueError, OSError) as err:
        logger.error("%s", err)  # noqa: TRY400  # message only, no trace
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
