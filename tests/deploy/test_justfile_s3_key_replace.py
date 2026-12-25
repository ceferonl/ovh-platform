# SPDX-License-Identifier: MPL-2.0
"""Tests for the recipe padc-s3-key-replace: its steps with stubs, and its quoting with a real tofu."""

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from srdp.setup.padc_s3_key_replace import plan_arguments, service_addresses, state_rm_command

pytestmark = pytest.mark.xdist_group("tofu")

REPO_ROOT = Path(__file__).resolve().parents[2]
ADDRESSES = service_addresses("cbs-example")
OLD_KEY = {"key-id": "AKOLD", "secret": "old-secret-value"}
NEW_KEY = {"key-id": "AKNEW", "secret": "new-secret-value"}

# The stub answers as tofu does. The file "applied" switches the output from the old to the new key.
STUB_JUST = """
echo "just $* plan_args=$TF_CLI_ARGS_plan" >> "$LOG"
[ -n "$FAIL_AT" ] && case "$*" in *"$FAIL_AT"*) echo "stub failure" >&2; exit 1;; esac
[ "$1" = padc-secrets ] && [ -n "$FAIL_SECOND_SECRETS" ] && [ -e "$ROOT/applied" ] && exit 1
[ "$1" = _padc-tofu ] || exit 0
case "$4 $5" in
  "output -json") if [ -e "$ROOT/applied" ]; then cat "$ROOT/new.json"; else cat "$ROOT/old.json"; fi;;
  "state list") [ -z "$NO_STATE" ] || { echo "No state file was found!" >&2; exit 1; }; cat "$ROOT/state";;
  "show -json") cat "$ROOT/plan.json";;
  "apply "*) [ -n "$APPLY_IS_NOOP" ] || touch "$ROOT/applied";;
esac
exit 0
"""
STUB_UV = """
[ "$1 $2 $3" = "run --no-project python" ] || exit 1
shift 3
case "$*" in *padc_s3_key_replace*) echo "uv $*" >> "$LOG";; esac
exec "$PYTHON" "$@"
"""
# The refresh time changes after the annotation, unless the test says otherwise.
STUB_KUBECTL = """
echo "kubectl $*" >> "$LOG"
[ -n "$FAIL_AT" ] && case "$*" in *"$FAIL_AT"*) exit 1;; esac
case "$*" in
  *"rollout status"*) [ -z "$INTERRUPT" ] || kill -INT 0;;
  *annotate*) touch "$ROOT/annotated";;
  *refreshTime*)
    if [ ! -e "$ROOT/annotated" ]; then echo 2026-12-25T10:00:00Z
    elif [ -n "$FAIL_REFRESH" ]; then echo "connection refused" >&2; exit 1
    elif [ -n "$NO_REFRESH" ]; then echo 2026-12-25T10:00:00Z
    else echo 2026-12-25T10:05:00Z; fi;;
esac
exit 0
"""


def write_stub(path: Path, body: str) -> None:
    """Write an executable shell script."""
    path.write_text(f"#!/bin/sh\n{body}")
    path.chmod(0o755)


def plan_with(*actions: list[str]) -> str:
    """Return a plan JSON with the actions of the user, the credential and the policy."""
    changes = [{"address": a, "change": {"actions": act}} for a, act in zip(ADDRESSES, actions, strict=True)]
    return json.dumps({"resource_changes": changes})


@dataclass(frozen=True)
class Sandbox:
    """A copy of the Justfile with a tmp HOME, and stubs for the nested just, uv and kubectl."""

    root: Path
    just: str

    def run(self, service: str = "cbs-example", env: str = "stage", **extra: str) -> subprocess.CompletedProcess[str]:
        """Run the recipe with the real just and the stubs on PATH."""
        # Fixed argv, no shell: every argument comes from this test module.
        return subprocess.run(  # noqa: S603
            [self.just, "padc-s3-key-replace", env, service],
            cwd=self.root,
            env={
                **os.environ,
                "HOME": str(self.root),
                "PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}",
                "LOG": str(self.root / "log"),
                "ROOT": str(self.root),
                "PYTHON": sys.executable,
                "TMPDIR": str(self.root / "tmp"),
                **extra,
            },
            capture_output=True,
            text=True,
            check=False,
            # A stub can interrupt its process group, as Ctrl-C does, without reaching pytest.
            start_new_session=True,
        )

    @property
    def cfg(self) -> Path:
        """Return the config directory under the tmp HOME."""
        return self.root / ".config" / "platform"

    @property
    def saved(self) -> Path:
        """Return the file with the leaked key of cbs-example."""
        return self.cfg / "s3-old-key-stage-cbs-example.json"

    @property
    def log(self) -> str:
        """Return every logged call."""
        path = self.root / "log"
        return path.read_text() if path.exists() else ""

    @property
    def steps(self) -> list[str]:
        """Return the logged calls in short form, without paths, times and the plan arguments."""
        text = re.sub(r" plan_args=.*", "", self.log)
        text = re.sub(rf"--kubeconfig {re.escape(str(self.cfg))}/kubeconfig-padc-stage\.yaml ", "", text)
        text = re.sub(r"-m srdp\.setup\.", "", text)
        text = re.sub(r"force-sync=\d+", "force-sync=<time>", text)
        text = text.replace(f"{self.cfg}/", "").replace("_padc-tofu stage ", "")
        return re.sub(rf"{re.escape(str(self.root / 'tmp'))}/[^/ ]+/", "", text).splitlines()


@pytest.fixture
def sandbox(tmp_path: Path) -> Sandbox:
    """Build the sandbox for stage, with the three objects in the state and a plan that replaces them."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    (tmp_path / "src").symlink_to(REPO_ROOT / "src")
    for name in ("bin", "tmp", ".config/platform"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / ".config/platform/kubeconfig-padc-stage.yaml").write_text("fake kubeconfig\n")
    for name, body in (("just", STUB_JUST), ("uv", STUB_UV), ("kubectl", STUB_KUBECTL), ("sleep", "exit 0\n")):
        write_stub(tmp_path / "bin" / name, body)
    for name, key in (("old", OLD_KEY), ("new", NEW_KEY)):
        (tmp_path / f"{name}.json").write_text(json.dumps({"srdp/srdp-ducklake-s3-cbs-example": key}))
    (tmp_path / "state").write_text("\n".join(ADDRESSES))
    (tmp_path / "plan.json").write_text(plan_with(*[["delete", "create"]] * 3))
    return Sandbox(tmp_path, just)


STEPS = [
    "uv padc_s3_key_replace plan-args cbs-example",
    "kubectl -n srdp get externalsecret srdp-ducklake-s3-cbs-example -o name",
    "just padc-secrets stage",
    "just PLAN output -json lake_service_secrets",
    "uv padc_s3_key_replace save cbs-example s3-old-key-stage-cbs-example.json",
    "just APPLY state list",
    "just APPLY plan -input=false -out=plan.tfplan",
    "just APPLY show -json plan.tfplan",
    "uv padc_s3_key_replace check-plan stage cbs-example state plan.json",
    "just APPLY apply -input=false plan.tfplan",
    "just PLAN output -json lake_service_secrets",
    "uv padc_s3_key_replace is-new cbs-example s3-old-key-stage-cbs-example.json",
    "just padc-secrets stage",
    "kubectl -n srdp get externalsecret srdp-ducklake-s3-cbs-example -o jsonpath={.status.refreshTime}",
    "kubectl -n srdp annotate externalsecret srdp-ducklake-s3-cbs-example force-sync=<time> --overwrite",
    "kubectl -n srdp get externalsecret srdp-ducklake-s3-cbs-example -o jsonpath={.status.refreshTime}",
    "kubectl -n srdp rollout restart deployment/srdp-dagster-user-deployments-cbs-example",
    "kubectl -n srdp rollout status deployment/srdp-dagster-user-deployments-cbs-example --timeout=10m",
]
CHECK_PLAN = 9
UNCHANGED = "this run did not change the S3 user of cbs-example"
NOT_SAVED = "this run saved no key"


def test_order_of_the_steps(sandbox: Sandbox) -> None:
    """The key is saved before the plan, the plan is checked before the apply, and the restart comes last."""
    result = sandbox.run()
    assert result.returncode == 0, result.stderr
    assert sandbox.steps == STEPS
    assert json.loads(sandbox.saved.read_text()) == OLD_KEY
    assert result.stdout.splitlines()[-1].strip() == f"just padc-s3-key-check stage {sandbox.saved}"


def test_plan_arguments_reach_only_the_plan(sandbox: Sandbox) -> None:
    """TF_CLI_ARGS_plan is set for the plan and for no other call."""
    sandbox.run()
    (line,) = [line for line in sandbox.log.splitlines() if "-replace=" in line]
    assert line.startswith("just _padc-tofu stage APPLY plan ")
    assert line.endswith(f"plan_args={plan_arguments('cbs-example')}")


@pytest.mark.parametrize(
    ("service", "deployment"),
    [
        ("hr", "srdp-dagster-user-deployments-hr"),
        ("api", "api"),
        ("duckdb-ui", "duckdb-ui"),
        ("streamlit", "streamlit"),
        ("marimo", "marimo"),
    ],
)
def test_restarts_the_deployment(sandbox: Sandbox, service: str, deployment: str) -> None:
    """Each service restarts its own Deployment."""
    for name in ("old.json", "new.json", "state", "plan.json"):
        path = sandbox.root / name
        path.write_text(path.read_text().replace("cbs-example", service))
    result = sandbox.run(service)
    assert result.returncode == 0, result.stderr
    assert f"kubectl -n srdp rollout restart deployment/{deployment}" in sandbox.steps


@pytest.mark.parametrize(
    "actions", [(["create"], ["delete", "create"], ["delete", "create"]), (["delete"], ["delete"], ["delete"])]
)
def test_refused_plan_stops_before_apply(sandbox: Sandbox, actions: tuple[list[str], ...]) -> None:
    """A create of an address in the state, or a plan that only deletes, is not applied."""
    (sandbox.root / "plan.json").write_text(plan_with(*actions))
    result = sandbox.run()
    assert result.returncode != 0
    assert ADDRESSES[0] in result.stderr
    assert sandbox.steps == STEPS[:CHECK_PLAN]


def test_unknown_service_stops_first(sandbox: Sandbox) -> None:
    """An unknown service reads and changes nothing."""
    result = sandbox.run("dagster")
    assert result.returncode != 0
    assert "unknown service 'dagster'" in result.stderr
    assert sandbox.steps == ["uv padc_s3_key_replace plan-args dagster"]
    assert not sandbox.saved.exists()


def test_missing_kubeconfig_stops_first(sandbox: Sandbox) -> None:
    """Without the kubeconfig the recipe names the recipe that writes it."""
    (sandbox.cfg / "kubeconfig-padc-stage.yaml").unlink()
    result = sandbox.run()
    assert result.returncode != 0
    assert "just padc-use-kubeconfig stage" in result.stderr
    assert sandbox.steps == STEPS[:1]


def test_unreachable_cluster_stops_first(sandbox: Sandbox) -> None:
    """A kubeconfig that does not work stops before the key is read."""
    result = sandbox.run(FAIL_AT="get externalsecret")
    assert result.returncode != 0
    assert UNCHANGED in result.stderr
    assert NOT_SAVED in result.stderr
    assert sandbox.steps == STEPS[:2]


def test_failing_secrets_stop_first(sandbox: Sandbox) -> None:
    """A padc-secrets that cannot run stops before the save, the plan and the apply."""
    result = sandbox.run(FAIL_AT="padc-secrets")
    assert result.returncode != 0
    assert UNCHANGED in result.stderr
    assert NOT_SAVED in result.stderr
    assert sandbox.steps == STEPS[:3]
    assert not sandbox.saved.exists()


@pytest.mark.parametrize("timeout", ["2m", "-1", "08"])
def test_bad_sync_timeout_stops_first(sandbox: Sandbox, timeout: str) -> None:
    """A PADC_SYNC_TIMEOUT that bash cannot count with stops before any step."""
    result = sandbox.run(PADC_SYNC_TIMEOUT=timeout)
    assert result.returncode != 0
    assert f"PADC_SYNC_TIMEOUT must be a number of seconds, got '{timeout}'" in result.stderr
    assert sandbox.steps == []


def test_missing_output_stops_first(sandbox: Sandbox) -> None:
    """An env without the output, such as one that is not built, saves no key."""
    result = sandbox.run(FAIL_AT="output -json")
    assert result.returncode != 0
    assert UNCHANGED in result.stderr
    assert NOT_SAVED in result.stderr
    assert sandbox.steps == STEPS[:4]


def test_missing_state_stops_before_plan(sandbox: Sandbox) -> None:
    """An env without a state has no user to replace."""
    result = sandbox.run(NO_STATE="1")
    assert result.returncode != 0
    assert "has no state" in result.stderr
    assert sandbox.steps == STEPS[:6]


def test_unreadable_state_stops_before_plan(sandbox: Sandbox) -> None:
    """A state that tofu cannot read stops after the save, so the message is only about the S3 user."""
    result = sandbox.run(FAIL_AT="APPLY state list")
    assert result.returncode != 0
    assert UNCHANGED in result.stderr
    assert NOT_SAVED not in result.stderr
    assert sandbox.steps == STEPS[:6]


@pytest.mark.parametrize(
    "failure",
    [
        {"FAIL_AT": "APPLY plan"},
        {"FAIL_AT": "APPLY apply"},
        {"FAIL_SECOND_SECRETS": "1"},
        {"FAIL_AT": "rollout restart"},
    ],
    ids=["plan", "apply", "secrets", "restart"],
)
def test_second_run_finishes(sandbox: Sandbox, failure: dict[str, str]) -> None:
    """After a stop before or after the apply, a second run does every step and keeps the leaked key."""
    first = sandbox.run(**failure)
    assert first.returncode != 0
    content = sandbox.saved.read_text()
    os.utime(sandbox.saved, (1766600000, 1766600000))
    (sandbox.root / "log").unlink()
    if (sandbox.root / "applied").exists():
        newer = {"key-id": "AKNEWER", "secret": "newer-secret-value"}
        (sandbox.root / "old.json").write_text((sandbox.root / "new.json").read_text())
        (sandbox.root / "new.json").write_text(json.dumps({"srdp/srdp-ducklake-s3-cbs-example": newer}))
        (sandbox.root / "applied").unlink()
    (sandbox.root / "annotated").unlink(missing_ok=True)
    second = sandbox.run()
    assert second.returncode == 0, second.stderr
    assert sandbox.steps == STEPS
    assert f"{sandbox.saved} exists since 2025-12-2" in second.stderr
    assert sandbox.saved.read_text() == content
    assert json.loads(content) == OLD_KEY


@pytest.mark.parametrize(
    ("failure", "hint"),
    [
        ({"FAIL_AT": "APPLY plan"}, False),
        ({"FAIL_AT": "APPLY apply"}, True),
        ({"FAIL_SECOND_SECRETS": "1"}, True),
        ({"FAIL_AT": "rollout"}, True),
        ({"INTERRUPT": "1"}, True),
        ({}, False),
    ],
    ids=["plan", "apply", "secrets", "restart", "ctrl-c", "success"],
)
def test_stop_after_apply_says_so(sandbox: Sandbox, failure: dict[str, str], hint: bool) -> None:  # noqa: FBT001  # test parameter
    """From the apply on, a stop warns that the service may have no valid key and names the recipe."""
    result = sandbox.run(**failure)
    assert (result.returncode != 0) is bool(failure)
    assert ("run just padc-s3-key-replace stage cbs-example again" in result.stderr) is hint


def test_old_key_after_apply_is_not_written(sandbox: Sandbox) -> None:
    """An output that still holds the leaked key stops before Secret Manager."""
    result = sandbox.run(APPLY_IS_NOOP="1")
    assert result.returncode != 0
    assert "still holds the saved key of cbs-example" in result.stderr
    assert sandbox.steps == STEPS[:12]


@pytest.mark.parametrize("stub", ["NO_REFRESH", "FAIL_REFRESH"])
def test_no_restart_without_new_secret(sandbox: Sandbox, stub: str) -> None:
    """An old refresh time or a kubectl error is not a refresh, so the service does not restart."""
    result = sandbox.run(**{stub: "1", "PADC_SYNC_TIMEOUT": "1"})
    assert result.returncode != 0
    assert "after 1 s" in result.stderr
    assert not [step for step in sandbox.steps if "rollout" in step]


@pytest.mark.parametrize("failure", ["", "APPLY apply"])
def test_no_secret_and_no_plan_file_left(sandbox: Sandbox, failure: str) -> None:
    """No key shows in argv or output, and the directory with the plan is gone, also after a failure."""
    result = sandbox.run(FAIL_AT=failure)
    assert "just APPLY apply -input=false plan.tfplan" in sandbox.steps
    seen = sandbox.log + result.stdout + result.stderr
    for value in (*OLD_KEY.values(), *NEW_KEY.values()):
        assert value not in seen
    assert list((sandbox.root / "tmp").iterdir()) == []


# ─── Real tofu, through the real recipes _padc-tofu and _ovhcloud-tofu ────────

# The builtin terraform_data needs no provider download.
TOFU_ROOT = """
terraform {
  backend "local" {}
}
module "storage_per_service" {
  source = "./storage"
}
output "keys" {
  value = module.storage_per_service.keys
}
"""
TOFU_MODULE = """
locals {
  services = toset(["cbs-example", "hr"])
}
resource "terraform_data" "bucket" {}
resource "terraform_data" "user" {
  for_each = local.services
}
resource "terraform_data" "credential" {
  for_each         = local.services
  triggers_replace = terraform_data.user[each.key].id
}
resource "terraform_data" "policy" {
  for_each         = local.services
  input            = terraform_data.bucket.id
  triggers_replace = terraform_data.user[each.key].id
}
output "keys" {
  value = { for name, key in terraform_data.credential : name => key.id }
}
"""
TOFU_NAMES = {
    "ovh_cloud_project_user_s3_credential.service": "terraform_data.credential",
    "ovh_cloud_project_user_s3_policy.service": "terraform_data.policy",
    "ovh_cloud_project_user.service": "terraform_data.user",
}


def with_tofu_names(text: str) -> str:
    """Replace the OVHcloud resources in a text by those of the test module, and keep the quoting."""
    for name, replacement in TOFU_NAMES.items():
        text = text.replace(name, replacement)
    return text


@dataclass(frozen=True)
class RealTofu:
    """The real Justfile with a local state and a module of terraform_data."""

    root: Path

    def shell(self, command: str, **extra: str) -> str:
        """Run a shell command, as the operator does, and return its stdout."""
        # Fixed commands of this test module and of state_rm_command.
        result = subprocess.run(  # noqa: S603
            ["bash", "-c", command],  # noqa: S607
            cwd=self.root,
            env={**os.environ, "HOME": str(self.root), **extra},
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout

    def keys(self) -> dict[str, str]:
        """Return the key of each service in the output."""
        return json.loads(self.shell("just _padc-tofu stage PLAN output -json keys"))

    def state(self) -> set[str]:
        """Return the addresses in the state."""
        return set(self.shell("just _padc-tofu stage APPLY state list").splitlines())


@pytest.fixture
def real_tofu(tmp_path: Path) -> RealTofu:
    """Apply the module with two services."""
    if shutil.which("just") is None or shutil.which("tofu") is None:
        pytest.skip("needs just and tofu")
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    stack = tmp_path / "deploy/opentofu/ovhcloud/lakehouse/envs/stage"
    (stack / "storage").mkdir(parents=True)
    (stack / "main.tf").write_text(TOFU_ROOT)
    (stack / "storage/main.tf").write_text(TOFU_MODULE)
    cfg = tmp_path / ".config/platform"
    cfg.mkdir(parents=True)
    names = ("OVH_{}_CLIENT_ID", "OVH_{}_CLIENT_SECRET", "PADC_{}_S3_ACCESS_KEY_ID", "PADC_{}_S3_SECRET_ACCESS_KEY")
    lines = [f"{name.format(account)}=synthetic\n" for account in ("PLAN", "APPLY") for name in names]
    (cfg / "ovhcloud-stage.secrets").write_text("".join(lines))
    (cfg / "ovhcloud-stage-backend.hcl").write_text(f'path = "{tmp_path / "stage.tfstate"}"\n')
    tofu = RealTofu(tmp_path)
    tofu.shell("just _padc-tofu stage APPLY apply -input=false -auto-approve")
    return tofu


@pytest.mark.host_tools("tofu")
def test_real_plan_replaces_one_service(real_tofu: RealTofu) -> None:
    """The plan replaces the three objects of one service, and only the key of that service changes."""
    before = real_tofu.keys()
    plan = real_tofu.root / "plan.tfplan"
    arguments = with_tofu_names(plan_arguments("cbs-example"))
    real_tofu.shell(f"just _padc-tofu stage APPLY plan -input=false -out={plan}", TF_CLI_ARGS_plan=arguments)
    shown = json.loads(real_tofu.shell(f"just _padc-tofu stage APPLY show -json {plan}"))
    changes = {c["address"]: c["change"]["actions"] for c in shown["resource_changes"]}
    replaced = {with_tofu_names(address): ["delete", "create"] for address in ADDRESSES}
    assert {a: actions for a, actions in changes.items() if actions != ["no-op"]} == replaced
    real_tofu.shell(f"just _padc-tofu stage APPLY apply -input=false {plan}")
    after = real_tofu.keys()
    assert after["cbs-example"] != before["cbs-example"]
    assert after["hr"] == before["hr"]


@pytest.mark.host_tools("tofu")
def test_real_state_rm_removes_one_object(real_tofu: RealTofu) -> None:
    """The printed command removes only the object of that service from the state."""
    before = real_tofu.state()
    real_tofu.shell(with_tofu_names(state_rm_command("stage", ADDRESSES[0])))
    assert before - real_tofu.state() == {with_tofu_names(ADDRESSES[0])}
