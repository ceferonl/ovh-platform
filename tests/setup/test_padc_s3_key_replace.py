# SPDX-License-Identifier: MPL-2.0
"""Tests for the plan check and the saved key of the recipe that replaces one S3 user."""

import io
import json
import logging
import os
import stat
from pathlib import Path

import pytest

from srdp.setup.padc_s3_key_replace import (
    find_violations,
    key_is_new,
    main,
    plan_arguments,
    save_key,
    service_addresses,
    state_rm_command,
)
from srdp.setup.plan_guard import ResourceChange

USER = 'module.storage_per_service.ovh_cloud_project_user.service["cbs-example"]'
CREDENTIAL = 'module.storage_per_service.ovh_cloud_project_user_s3_credential.service["cbs-example"]'
POLICY = 'module.storage_per_service.ovh_cloud_project_user_s3_policy.service["cbs-example"]'
ADDRESSES = (USER, CREDENTIAL, POLICY)
BUCKET = "module.storage_per_service.ovh_cloud_storage_object_bucket.lake"
REPLACE = ["delete", "create"]
RM_USER = (
    "just _padc-tofu stage APPLY state rm "
    r"""'module.storage_per_service.ovh_cloud_project_user.service[\\\"cbs-example\\\"]'"""
)


def change(address: str, actions: list[str], reason: str | None = None) -> ResourceChange:
    """Return one resource change of a plan."""
    entry: ResourceChange = {"address": address, "change": {"actions": actions}}
    if reason is not None:
        entry["action_reason"] = reason
    return entry


def replacement(**others: list[str]) -> list[ResourceChange]:
    """Return a plan that replaces the three objects, with other actions for user, credential or policy."""
    names = ("user", "credential", "policy")
    return [change(address, others.get(name, REPLACE)) for name, address in zip(names, ADDRESSES, strict=True)]


def secrets_with(key_id: str) -> dict[str, dict[str, str]]:
    """Return the output lake_service_secrets with one service."""
    return {"srdp/srdp-ducklake-s3-cbs-example": {"key-id": key_id, "secret": f"secret-of-{key_id}"}}


def test_addresses_of_a_service() -> None:
    """The addresses are the user, the credential and the policy, in that order."""
    assert service_addresses("cbs-example") == ADDRESSES


def test_unknown_service_is_refused() -> None:
    """The error names the bad value and the known services."""
    with pytest.raises(ValueError, match=r"unknown service 'dagster'.*api, cbs-example"):
        plan_arguments("dagster")


def test_plan_arguments_quote_each_address() -> None:
    """The user is replaced, and the plan targets only the three addresses."""
    assert plan_arguments("cbs-example") == (
        f"-replace='{USER}' -target='{USER}' -target='{CREDENTIAL}' -target='{POLICY}'"
    )


@pytest.mark.parametrize(
    ("existing", "changes"),
    [
        (ADDRESSES, replacement()),
        (
            (USER,),
            [
                change(USER, REPLACE, "replace_because_tainted"),
                *replacement(credential=["create"], policy=["create"])[1:],
            ],
        ),
        ((), replacement(user=["create"], credential=["create"], policy=["create"])),
        (ADDRESSES, [*replacement(), change(BUCKET, ["no-op"]), change("data.ovh_x.y", ["read"])]),
    ],
    ids=["replace", "half-applied", "all-gone", "harmless-others"],
)
def test_replacement_is_accepted(existing: tuple[str, ...], changes: list[ResourceChange]) -> None:
    """A plan that makes the three objects again has no violation."""
    assert find_violations(frozenset(existing), changes, "cbs-example") == []


@pytest.mark.parametrize(
    ("changes", "address"),
    [
        ([*replacement(), change(BUCKET, ["update"])], BUCKET),
        ([*replacement(), change(BUCKET, REPLACE)], BUCKET),
        (replacement(user=["delete"]), USER),
        (replacement(credential=["delete"]), CREDENTIAL),
        (replacement(policy=["delete"]), POLICY),
        (replacement(user=["no-op"]), USER),
        (replacement(credential=["no-op"]), CREDENTIAL),
        (replacement(policy=["update"]), POLICY),
        (replacement()[1:], USER),
        (replacement(user=["create"]), USER),
        (replacement(credential=["create"]), CREDENTIAL),
        (replacement(policy=["create"]), POLICY),
    ],
)
def test_other_plan_is_refused(changes: list[ResourceChange], address: str) -> None:
    """With the three objects in the state, any other plan gives one violation with its address."""
    (violation,) = find_violations(frozenset({*ADDRESSES, BUCKET}), changes, "cbs-example")
    assert violation.startswith(address)


def test_other_service_is_refused() -> None:
    """A plan for api may not touch the user of hr."""
    api, hr = service_addresses("api"), service_addresses("hr")
    changes = [*(change(address, REPLACE) for address in api), change(hr[0], REPLACE)]
    (violation,) = find_violations(frozenset({*api, *hr}), changes, "api")
    assert violation.startswith(hr[0])


def test_state_rm_command_escapes_quotes() -> None:
    """Each quote has three backslashes, which the two nested just calls remove."""
    assert state_rm_command("stage", USER) == RM_USER


def test_save_key_is_private_and_complete(tmp_path: Path) -> None:
    """The file has mode 600, holds both fields, and leaves no draft next to it."""
    target = tmp_path / "old.json"
    umask = os.umask(0)
    try:
        assert save_key(secrets_with("AK1"), "cbs-example", target)
    finally:
        os.umask(umask)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert json.loads(target.read_text()) == {"key-id": "AK1", "secret": "secret-of-AK1"}
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("secrets", [secrets_with("AK2"), {}])
def test_save_key_keeps_existing_file(tmp_path: Path, secrets: dict[str, dict[str, str]]) -> None:
    """A second run keeps the leaked key, also when the output has a new key or none."""
    target = tmp_path / "old.json"
    save_key(secrets_with("AK1"), "cbs-example", target)
    before = target.read_text()
    assert not save_key(secrets, "cbs-example", target)
    assert target.read_text() == before


def test_save_key_needs_a_complete_key(tmp_path: Path) -> None:
    """An output without the secret writes no file."""
    target = tmp_path / "old.json"
    with pytest.raises(ValueError, match="no complete key for cbs-example"):
        save_key({"srdp/srdp-ducklake-s3-cbs-example": {"key-id": "AK1"}}, "cbs-example", target)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("current", "new"), [("AK1", False), ("AK2", True)])
def test_key_is_new_compares_key_id(tmp_path: Path, current: str, new: bool) -> None:  # noqa: FBT001  # test parameter
    """Only another key-id counts as a new key."""
    saved = tmp_path / "old.json"
    save_key(secrets_with("AK1"), "cbs-example", saved)
    assert key_is_new(secrets_with(current), "cbs-example", saved) is new


def test_false_404_message(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The message names the address, the retry, the docs and the whole state rm command."""
    state, plan = tmp_path / "state", tmp_path / "plan.json"
    state.write_text("\n".join(ADDRESSES))
    plan.write_text(json.dumps({"resource_changes": replacement(user=["create"])}))
    assert main(["check-plan", "stage", "cbs-example", str(state), str(plan)]) == 1
    lines = caplog.text.splitlines()
    assert any(f"{USER} (create)" in line for line in lines)
    assert "just padc-s3-key-replace stage cbs-example again, that usually helps" in caplog.text
    assert '"Recover a falsely deleted object" in docs/06-deployment.md' in caplog.text
    assert [line for line in lines if "state rm" in line] == [RM_USER]


def test_state_rm_only_for_false_404(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A refusal for another reason does not advise to change the state."""
    state, plan = tmp_path / "state", tmp_path / "plan.json"
    state.write_text("\n".join(ADDRESSES))
    plan.write_text(json.dumps({"resource_changes": replacement(user=["delete"])}))
    assert main(["check-plan", "stage", "cbs-example", str(state), str(plan)]) == 1
    assert "state rm" not in caplog.text


@pytest.mark.parametrize(
    "text", ["", "secret-of-AK1 {", '["secret-of-AK1"]', '{"srdp/x": {"secret": "secret-of-AK1"}}']
)
def test_bad_output_hides_its_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, text: str
) -> None:
    """A broken output stops the save with a message without the text."""
    caplog.set_level(logging.INFO)
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    assert main(["save", "cbs-example", str(tmp_path / "old.json")]) == 2
    assert "lake_service_secrets" in caplog.text
    assert "secret-of-AK1" not in caplog.text


def test_broken_saved_file_stops_the_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """An existing file without a key stops the recipe before the apply, and names the path."""
    saved = tmp_path / "old.json"
    saved.write_text("{")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(secrets_with("AK1"))))
    assert main(["save", "cbs-example", str(saved)]) == 2
    assert str(saved) in caplog.text


def test_bad_call_shows_usage(caplog: pytest.LogCaptureFixture) -> None:
    """An unknown command exits with 2 and the usage."""
    assert main(["replace"]) == 2
    assert "usage: padc_s3_key_replace" in caplog.text
