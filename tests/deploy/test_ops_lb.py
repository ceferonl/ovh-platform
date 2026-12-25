# SPDX-License-Identifier: MPL-2.0
"""Check the OpenTofu root of the ops load balancer in the demo project."""

import re

import pytest
from tests.deploy.test_pad_c import (
    AMBIENT,
    APPLY_ID,
    APPLY_S3,
    KEYED_SECRETS,
    REPO_ROOT,
    STACK_REL,
    STUB_TOFU,
    Sandbox,
    install_stub_uv,
    run_tofu,
)
from tests.deploy.test_pad_d import (
    DEMO_PROJECT,
    ESO_TOKENS,
    PADD_BACKEND,
    PADD_SECRETS,
    STUB_PADD,
    down_steps,
    padd_calls,
)

pytestmark = pytest.mark.xdist_group("tofu")

OPS_LB_REL = STACK_REL / "ops-lb" / "envs" / "dev"
OPS_LB_DEV = REPO_ROOT / OPS_LB_REL
# tofu test writes this file in the root when its cleanup destroy fails.
ERRORED_STATE = OPS_LB_DEV / "errored_test.tfstate"
STATE_KEY = re.compile(r'^\s*key\s*=\s*"([^"]+)"', re.MULTILINE)


def test_ops_lb_dev_root_tests_pass() -> None:
    """The ops-lb dev root passes its tofu tests offline, with a mock provider."""
    init = run_tofu(OPS_LB_DEV, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    ERRORED_STATE.unlink(missing_ok=True)
    result = run_tofu(OPS_LB_DEV, "test", "-no-color")
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert re.search(r"\b6 passed, 0 failed\b", result.stdout), output
    # tofu test exits 0 when its cleanup destroy fails, so the destroy without mesh router needs its own check.
    assert "error destroying" not in output, output
    assert not ERRORED_STATE.exists(), output


def test_ops_lb_state_key_is_own() -> None:
    """The backend of the ops-lb dev root uses its own state key."""
    keys = STATE_KEY.findall((OPS_LB_DEV / "versions.tf").read_text())
    assert keys == ["ops-lb/dev.tfstate"]


def test_ops_lb_reads_new_state_keys() -> None:
    """The ops-lb root reads the lakehouse and integration states of dev."""
    keys = STATE_KEY.findall((OPS_LB_DEV / "main.tf").read_text())
    assert keys == ["lakehouse/dev.tfstate", "integration/dev.tfstate"]


def test_ops_lb_has_no_floating_ip() -> None:
    """The ops load balancer stays private: no .tf file of the root has a Floating IP."""
    text = "".join(path.read_text() for path in sorted(OPS_LB_DEV.glob("*.tf")))
    assert "ovh_cloud_loadbalancer" in text
    assert "floating_ip" not in text


STUB_OPS_LB = """case "$(pwd)" in */ops-lb/envs/*)
  echo "opslb=$1 dir=$(pwd) client=$OVH_CLIENT_ID aws=$AWS_ACCESS_KEY_ID svc=$TF_VAR_integration_service_name" \\
    "region=$TF_VAR_state_s3_region endpoint=$TF_VAR_state_s3_endpoint" \\
    "eso=$TF_VAR_eso_okms_token ieso=$TF_VAR_integration_eso_okms_token" \\
    "other=$OVH_PLAN_CLIENT_ID|$OVH_APPLY_CLIENT_ID|$PADC_PLAN_S3_ACCESS_KEY_ID|$PADC_APPLY_S3_ACCESS_KEY_ID" \\
    "ambient=$OVH_CONSUMER_KEY$OVH_ACCESS_TOKEN$AWS_PROFILE" >> "$LOG"
  echo "opslb-argv: $*" >> "$LOG"
  if [ "$1" = state ]; then
    case "$OPS_LB_STATE" in
      missing) echo "Error: No state file was found" >&2; exit 1;;
      fail) echo "Error: access denied" >&2; exit 1;;
      empty) ;;
      *) echo module.ops_lb.ovh_cloud_loadbalancer.this;;
    esac
  fi
  exit 0;;
esac
"""


@pytest.fixture
def ops_lb_sandbox(down_sandbox: Sandbox) -> Sandbox:
    """Add the ops-lb dev root to the padd-down sandbox, with a stub tofu that logs the ops-lb inputs."""
    (down_sandbox.root / OPS_LB_REL).mkdir(parents=True)
    stub = down_sandbox.root / "tofu"
    stub.write_text(f"#!/bin/sh\n{STUB_OPS_LB}{STUB_PADD}{STUB_TOFU}")
    return down_sandbox


def ops_lb_calls(sandbox: Sandbox) -> list[dict[str, str]]:
    """Return the logged tofu calls in ops-lb/envs/<env> as key-value maps."""
    return [
        dict(part.split("=", 1) for part in line.split() if "=" in part)
        for line in sandbox.log
        if line.startswith("opslb=")
    ]


def test_ops_lb_recipe_uses_apply_account(ops_lb_sandbox: Sandbox) -> None:
    """ops-lb-apply dev runs each tofu call in ops-lb/envs/dev with the apply account and no ESO token."""
    install_stub_uv(ops_lb_sandbox)
    ops_lb_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + PADD_SECRETS + ESO_TOKENS)
    result = ops_lb_sandbox.just("ops-lb-apply", "dev", extra_env=AMBIENT)
    assert result.returncode == 0, result.stderr
    calls = ops_lb_calls(ops_lb_sandbox)
    assert [call["opslb"] for call in calls] == ["init", "state", "init", "plan", "init", "show", "init", "apply"]
    for call in calls:
        assert call["dir"] == str(ops_lb_sandbox.root / OPS_LB_REL), call
        assert (call["client"], call["aws"], call["svc"]) == (APPLY_ID, APPLY_S3, "demo-project"), call
        assert (call["region"], call["endpoint"]) == ("gra", "https://s3.gra.example"), call
        assert (call["eso"], call["ieso"], call["other"], call["ambient"]) == ("", "", "|||", ""), call
    assert not padd_calls(ops_lb_sandbox)


def test_ops_lb_down_destroys(ops_lb_sandbox: Sandbox) -> None:
    """ops-lb-down dev runs destroy -input=false -auto-approve with the apply account."""
    result = ops_lb_sandbox.just("ops-lb-down", "dev")
    assert result.returncode == 0, result.stderr
    calls = ops_lb_calls(ops_lb_sandbox)
    assert [call["opslb"] for call in calls] == ["init", "destroy"]
    assert all((call["client"], call["aws"]) == (APPLY_ID, APPLY_S3) for call in calls), calls
    assert "opslb-argv: destroy -input=false -auto-approve" in ops_lb_sandbox.log


@pytest.mark.parametrize("recipe", ["ops-lb-apply", "ops-lb-down"])
def test_ops_lb_rejects_env_without_root(ops_lb_sandbox: Sandbox, recipe: str) -> None:
    """An env without a root in ops-lb/envs stops the recipe before any tofu call."""
    install_stub_uv(ops_lb_sandbox)
    result = ops_lb_sandbox.just(recipe, "stage")
    assert result.returncode != 0
    assert "no ops-lb root for stage" in result.stderr
    assert not [line for line in ops_lb_sandbox.log if line.startswith(("opslb=", "call="))]


def test_ops_lb_needs_demo_project(ops_lb_sandbox: Sandbox) -> None:
    """Without TF_VAR_integration_service_name ops-lb-down stops before any tofu call."""
    ops_lb_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + PADD_SECRETS.replace(DEMO_PROJECT, ""))
    result = ops_lb_sandbox.just("ops-lb-down", "dev")
    assert result.returncode != 0
    assert "TF_VAR_integration_service_name missing in" in result.stderr
    assert not ops_lb_sandbox.log


def test_guarded_apply_knows_ops_lb(ops_lb_sandbox: Sandbox) -> None:
    """The plan guard of ops-lb gets just ops-lb-apply dev as retry and no protected prefix."""
    install_stub_uv(ops_lb_sandbox)
    result = ops_lb_sandbox.just("_ovhcloud-guarded-apply", "ops-lb", "dev")
    assert result.returncode == 0, result.stderr
    (guard,) = [line for line in ops_lb_sandbox.log if "srdp.setup.plan_guard" in line]
    assert "just ops-lb-apply dev  client=" in guard


def test_padd_down_stops_on_ops_lb(ops_lb_sandbox: Sandbox) -> None:
    """An ops-lb state with a resource stops padd-down dev before Flux, pad D and destroy."""
    result = ops_lb_sandbox.just("padd-down", "dev")
    assert result.returncode == 1
    assert "run just ops-lb-down dev first" in result.stderr
    assert down_steps(ops_lb_sandbox) == []
    assert not padd_calls(ops_lb_sandbox)
    calls = ops_lb_calls(ops_lb_sandbox)
    assert [call["opslb"] for call in calls] == ["init", "state"]
    assert all((call["client"], call["aws"]) == (APPLY_ID, APPLY_S3) for call in calls), calls


def test_padd_down_stops_on_ops_lb_state_error(ops_lb_sandbox: Sandbox) -> None:
    """A failing read of the ops-lb state stops padd-down dev before Flux, pad D and destroy."""
    result = ops_lb_sandbox.just("padd-down", "dev", extra_env={"OPS_LB_STATE": "fail"})
    assert result.returncode == 1
    assert "cannot read the state of ops-lb/envs/dev" in result.stderr
    assert down_steps(ops_lb_sandbox) == []
    assert not padd_calls(ops_lb_sandbox)


@pytest.mark.parametrize("state", ["missing", "empty"])
def test_padd_down_goes_on_without_ops_lb(ops_lb_sandbox: Sandbox, state: str) -> None:
    """A missing or empty ops-lb state lets padd-down dev go on to its destroy."""
    result = ops_lb_sandbox.just("padd-down", "dev", extra_env={"OPS_LB_STATE": state, "STATE_EMPTY": "1"})
    assert result.returncode == 0, result.stderr
    assert "ops-lb-down" not in result.stderr
    assert down_steps(ops_lb_sandbox) == ["tofu destroy"]


def test_padd_down_stage_skips_ops_lb_check(ops_lb_sandbox: Sandbox) -> None:
    """padd-down stage makes no tofu call in ops-lb."""
    (ops_lb_sandbox.root / STACK_REL / "integration/envs/stage").mkdir(parents=True)
    (ops_lb_sandbox.cfg / "ovhcloud-stage-backend.hcl").write_text(PADD_BACKEND)
    ops_lb_sandbox.write_secrets("ovhcloud-stage.secrets", KEYED_SECRETS + PADD_SECRETS)
    result = ops_lb_sandbox.just("padd-down", "stage", extra_env={"STATE_EMPTY": "1"})
    assert result.returncode == 0, result.stderr
    assert not ops_lb_calls(ops_lb_sandbox)
    assert down_steps(ops_lb_sandbox) == ["tofu destroy"]
