# SPDX-License-Identifier: MPL-2.0
"""Check the Scaleway recipes of the integration layer and the test set with stub tools, offline."""

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import pytest
from tests.deploy.test_justfile_azure import read_log, write_stubs
from tests.deploy.test_justfile_azure_integration import (
    ACCOUNTS,
    CHART_INSTALL,
    CLIENT_SECRET,
    GATEWAY_URL,
    ROLE_JOB_APPLY,
    SECRETS_CHECK,
    SET_STARTED,
    SOAP_SEND,
    STALE_KUBECONFIG,
    STRIMZI_INSTALL,
    add_integration_stubs,
)
from tests.deploy.test_ovhcloud import run_just, write_stub
from tests.deploy.test_scaleway import (
    ACL_ADDRESS,
    ACL_APPLY,
    REPO_ROOT,
    STACK_STUB_OUTPUTS,
    SYNTHETIC_SCALEWAY_SECRETS,
    first_index,
    leaf_build,
    leaf_chart,
    run_recipe,
    scaleway_sandbox,
)

__all__ = ["leaf_build"]

pytestmark = pytest.mark.skipif(not (shutil.which("just") and shutil.which("jq")), reason="needs just and jq")

UP = "scaleway-integration-up"
TESTSET = "scaleway-testset"
DOMAIN = "192-0-2-20.sslip.example"
FULL_APPLY = "scaleway apply -input=false -auto-approve switch="
INIT = "init -input=false -reconfigure -backend-config="
LOCAL_SECRETS = "local_secrets.py kind srdp"
OVERLAY_APPLY = "kubectl apply -k deploy/kubernetes/kafka-profile/overlays/scaleway"
COST_WARNING = "costs money"
NEEDS_UP = "run 'just scaleway-up' first"
APPLY_EXIT = 7

# Logs the working directory and the switch of each call. STUB_TOFU_FAILS holds the start of the call that fails.
TOFU = f"""call="$(basename "$PWD") $* switch=${{TF_VAR_integration_enabled-unset}}"
echo "$call" >> "$STUB_LOG"
if [ -n "$STUB_TOFU_FAILS" ]; then case "$call" in "$STUB_TOFU_FAILS"*) exit {APPLY_EXIT};; esac; fi
case "$*" in
{STACK_STUB_OUTPUTS}
  "output -json domain") printf '"{DOMAIN}"';;
  "state list") echo {ACL_ADDRESS};;
esac"""
GIT = """case "$1" in
  branch) echo testbranch;;
  ls-remote) printf 'abc123\\trefs/heads/testbranch\\n';;
  rev-parse) echo "${STUB_HEAD:-abc123}";;
esac"""
CURL = """echo "curl $*" >> "$STUB_LOG"
case " $* " in *" --config - "*) cat > /dev/null;; esac
case "$*" in
  *api.ipify.org*) printf 192.0.2.10;;
  *https://api.scaleway.com/*) printf '{"total_count": 0}\\n200';;
  *https://s3.*) printf '<ListAllMyBucketsResult><Buckets></Buckets></ListAllMyBucketsResult>\\n200';;
esac"""


class Sandbox(NamedTuple):
    """The folder, the environment and the call log of one stub run."""

    root: Path
    env: dict[str, str]
    log: Path

    @property
    def config(self) -> Path:
        """Return the folder of the settings, the state and the kubeconfig."""
        return self.root / ".config" / "platform"

    @property
    def secrets(self) -> Path:
        """Return the settings file of the recipes."""
        return self.config / "scaleway.secrets"

    @property
    def kubeconfig(self) -> Path:
        """Return the path where scaleway-up writes the kubeconfig."""
        return self.config / "kubeconfig-scaleway.yaml"

    @property
    def accounts(self) -> Path:
        """Return the accounts file that scaleway-up writes."""
        return self.config / "scaleway" / "zitadel-service-accounts-kind.secrets"

    @property
    def marker(self) -> Path:
        """Return the file that keeps the integration layer on."""
        return self.config / "scaleway-integration.on"

    def run(self, recipe: str, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        """Run one recipe with extra environment variables."""
        return run_recipe(self.root, recipe, {**self.env, **env}, *args)

    def calls(self) -> list[str]:
        """Return the logged calls in order."""
        return read_log(self.log)


@pytest.fixture
def sandbox(tmp_path: Path) -> Sandbox:
    """Give a pushed branch, a running lakehouse and stubs for every tool."""
    env = scaleway_sandbox(tmp_path)
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    write_stubs(stub_dir)
    add_integration_stubs(stub_dir)
    for name, body in (("tofu", TOFU), ("git", GIT), ("curl", CURL)):
        write_stub(stub_dir / name, body)
    (tmp_path / "deploy" / "opentofu" / "scaleway" / "bootstrap").mkdir(parents=True)
    for path in ("deploy/kubernetes", "scripts"):
        (tmp_path / path).symlink_to(REPO_ROOT / path)
    log = tmp_path / "calls.log"
    env = {
        **env,
        "PATH": f"{stub_dir}{os.pathsep}{env['PATH']}",
        "REAL_HOME": os.environ["HOME"],
        "KUBECONFIG": STALE_KUBECONFIG,
        "STUB_DIR": str(tmp_path),
        "STUB_KUBECONFIGS": str(tmp_path / "kubeconfigs"),
        "STUB_LOG": str(log),
        "STUB_HELM_SRDP": str(tmp_path / "helm-srdp-args"),
        "STUB_PYTHON": sys.executable,
    }
    box = Sandbox(tmp_path, env, log)
    box.secrets.write_text(SYNTHETIC_SCALEWAY_SECRETS + "SRDP_BILLING_ALERT=set\n")
    (box.config / "scaleway-bootstrap.tfstate").write_text("synthetic state")
    box.kubeconfig.write_text("synthetic kubeconfig")
    box.accounts.parent.mkdir()
    box.accounts.write_text(ACCOUNTS)
    return box


def test_integration_up_runs_in_order(sandbox: Sandbox) -> None:
    """The steps run from the check of the accounts to the chart, all in the Scaleway cluster."""
    result = sandbox.run(UP)
    assert result.returncode == 0, result.stderr
    assert COST_WARNING not in result.stderr
    calls = sandbox.calls()
    steps = [
        SECRETS_CHECK,
        ACL_APPLY,
        FULL_APPLY,
        LOCAL_SECRETS,
        ROLE_JOB_APPLY,
        STRIMZI_INSTALL,
        OVERLAY_APPLY,
        CHART_INSTALL,
    ]
    indexes = [first_index(calls, step) for step in steps]
    assert indexes == sorted(indexes)
    assert f"--set-string global.domain={DOMAIN}" in calls[indexes[-1]]
    assert calls[first_index(calls, LOCAL_SECRETS)].endswith(f" KUBECONFIG={sandbox.kubeconfig}")
    assert set(read_log(sandbox.root / "kubeconfigs")) == {str(sandbox.kubeconfig)}


@pytest.mark.parametrize("recipe", [UP, TESTSET])
def test_state_reads_follow_the_init(sandbox: Sandbox, recipe: str) -> None:
    """In a fresh worktree both folders get an init before the first read of their state."""
    result = sandbox.run(recipe)
    assert result.returncode == 0, result.stderr
    calls = sandbox.calls()
    bootstrap = first_index(calls, f"bootstrap {INIT}path={sandbox.config}/scaleway-bootstrap.tfstate")
    outputs = first_index(calls, "bootstrap output ")
    stack = first_index(calls, f"scaleway {INIT}{sandbox.config}/scaleway-backend.hcl")
    reads = ("scaleway state list", "scaleway output ", "scaleway apply ")
    first_read = next(index for index, call in enumerate(calls) if call.startswith(reads))
    assert bootstrap < outputs < stack < first_read


@pytest.mark.parametrize("recipe", [UP, TESTSET])
@pytest.mark.parametrize("step", ["bootstrap init", "bootstrap output -raw region", "scaleway init"])
def test_failed_init_stops_the_recipe(sandbox: Sandbox, recipe: str, step: str) -> None:
    """A failed step of init_stack gives code 1, and no tofu call follows it."""
    result = sandbox.run(recipe, STUB_TOFU_FAILS=step)
    assert result.returncode == 1
    assert NEEDS_UP in result.stderr
    tofu_calls = [call for call in sandbox.calls() if call.startswith(("bootstrap ", "scaleway "))]
    assert tofu_calls[-1].startswith(step)
    assert not sandbox.marker.exists()


def test_integration_up_turns_the_switch_on(sandbox: Sandbox) -> None:
    """The full apply sees TF_VAR_integration_enabled=true, and the marker keeps it on."""
    result = sandbox.run(UP)
    assert result.returncode == 0, result.stderr
    assert f"{FULL_APPLY}true" in sandbox.calls()
    assert sandbox.marker.exists()


def scaleway_up_switch(sandbox: Sandbox) -> str:
    """Run scaleway-up until its full apply, which fails, and return the switch of that apply."""
    result = sandbox.run("scaleway-up", STUB_TOFU_FAILS=FULL_APPLY)
    assert result.returncode == APPLY_EXIT, result.stderr
    calls = sandbox.calls()
    return calls[first_index(calls, FULL_APPLY)].removeprefix(FULL_APPLY)


def test_up_keeps_integration_on(sandbox: Sandbox) -> None:
    """With the marker, a second scaleway-up does not remove the integration layer."""
    sandbox.marker.touch()
    assert scaleway_up_switch(sandbox) == "true"


def test_up_alone_leaves_the_switch_off(sandbox: Sandbox) -> None:
    """Without the marker the switch is off, also with another value in scaleway.secrets."""
    with sandbox.secrets.open("a") as secrets:
        secrets.write("TF_VAR_integration_enabled=true\n")
    assert scaleway_up_switch(sandbox) == "false"


def drop_uc3_client(sandbox: Sandbox) -> None:
    """Leave only the client secret in the accounts file."""
    sandbox.accounts.write_text(f"CLIENT_SECRET_UC3={CLIENT_SECRET}\n")


@pytest.mark.parametrize(
    ("break_it", "env", "message"),
    [
        (lambda box: box.kubeconfig.unlink(), {}, NEEDS_UP),
        (lambda box: box.kubeconfig.write_text(""), {}, NEEDS_UP),
        (lambda box: box.secrets.write_text(SYNTHETIC_SCALEWAY_SECRETS), {}, "billing alert missing"),
        (lambda _: None, {"STUB_HEAD": "def456"}, "HEAD differs from testbranch on origin"),
        (lambda _: None, {"STUB_TOFU_FAILS": "scaleway output -json domain"}, "no domain in the state"),
        (drop_uc3_client, {}, "nothing was changed"),
    ],
    ids=["no-kubeconfig", "empty-kubeconfig", "no-billing-alert", "not-pushed", "no-domain", "no-uc3-client"],
)
def test_integration_up_stops_before_apply(
    sandbox: Sandbox, break_it: Callable[[Sandbox], object], env: dict[str, str], message: str
) -> None:
    """A failed check stops the recipe before any paid change and without a marker."""
    break_it(sandbox)
    result = sandbox.run(UP, **env)
    assert result.returncode == 1
    assert message in result.stderr
    assert COST_WARNING not in result.stderr
    assert CLIENT_SECRET not in result.stdout + result.stderr
    assert not [call for call in sandbox.calls() if " apply " in call]
    assert not sandbox.marker.exists()


def test_failed_apply_warns_about_costs(sandbox: Sandbox) -> None:
    """A failed apply keeps its exit code, names the costs and the way out, and keeps the marker."""
    result = sandbox.run(UP, STUB_TOFU_FAILS=FULL_APPLY)
    assert result.returncode == APPLY_EXIT
    assert COST_WARNING in result.stderr
    assert "just scaleway-down" in result.stderr
    assert sandbox.marker.exists()


def test_platform_version_matches_the_leaf(leaf_build: list[dict]) -> None:  # imported fixture
    """The integration chart has the version of the lakehouse that Flux installs."""
    assert run_just("--evaluate", "scaleway_platform_version") == leaf_chart(leaf_build)["spec"]["version"]


def test_scaleway_testset_forwards_the_gateway(sandbox: Sandbox) -> None:
    """Profile integratie reaches the gateway through a forward, and sends SOAP after the set."""
    result = sandbox.run(TESTSET, "integratie")
    assert result.returncode == 0, result.stderr
    calls = sandbox.calls()
    assert f"testset SRDP_TESTSET_GATEWAY_URL={GATEWAY_URL}" in calls
    assert first_index(calls, f"{SET_STARTED}{DOMAIN} ") < first_index(calls, SOAP_SEND)
    assert set(read_log(sandbox.root / "kubeconfigs")) == {str(sandbox.kubeconfig)}


def test_scaleway_testset_lakehouse_is_default(sandbox: Sandbox) -> None:
    """Without an argument the profile is lakehouse, without a forward and a SOAP message."""
    result = sandbox.run(TESTSET)
    assert result.returncode == 0, result.stderr
    calls = sandbox.calls()
    assert "testset SRDP_TESTSET_GATEWAY_URL=unset" in calls
    assert f"testset DEMO_CLIENTS_FILE={sandbox.accounts}" in calls
    assert not [call for call in calls if "port-forward" in call or "create job" in call]


def test_scaleway_testset_opens_the_api_first(sandbox: Sandbox) -> None:
    """The ACL gets the current operator IP before the first kubectl call."""
    result = sandbox.run(TESTSET)
    assert result.returncode == 0, result.stderr
    calls = sandbox.calls()
    assert first_index(calls, ACL_APPLY) < first_index(calls, "kubectl ")


@pytest.mark.parametrize("kubeconfig", [None, ""], ids=["missing", "empty"])
def test_scaleway_testset_needs_a_cluster(sandbox: Sandbox, kubeconfig: str | None) -> None:
    """Without a usable kubeconfig the recipe names scaleway-up before any call."""
    sandbox.kubeconfig.unlink()
    if kubeconfig is not None:
        sandbox.kubeconfig.write_text(kubeconfig)
    result = sandbox.run(TESTSET)
    assert result.returncode == 1
    assert NEEDS_UP in result.stderr
    assert sandbox.calls() == []


def test_scaleway_testset_refuses_a_profile(sandbox: Sandbox) -> None:
    """Another profile stops the recipe with code 2 before any call."""
    result = sandbox.run(TESTSET, "pad-a")
    assert result.returncode == 2
    assert "unknown profile 'pad-a', use lakehouse or integratie" in result.stderr
    assert sandbox.calls() == []


@pytest.mark.parametrize(("env", "kept"), [({}, False), ({"STUB_TOFU_FAILS": "scaleway destroy"}, True)])
def test_down_clears_the_marker(sandbox: Sandbox, env: dict[str, str], *, kept: bool) -> None:
    """Marker and accounts file go after a destroy of the stack, and stay after a failed one."""
    sandbox.marker.touch()
    result = sandbox.run("scaleway-down", **env)
    assert any(call.startswith("scaleway destroy ") for call in sandbox.calls())
    assert result.returncode == int(kept), result.stderr
    assert sandbox.marker.exists() is kept
    assert sandbox.accounts.exists() is kept
