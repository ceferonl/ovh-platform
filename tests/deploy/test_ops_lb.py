# SPDX-License-Identifier: MPL-2.0
"""Check the OpenTofu root of the ops load balancer in the demo project."""

import re

import pytest
from tests.deploy.test_pad_c import REPO_ROOT, run_tofu

pytestmark = pytest.mark.xdist_group("tofu")

OPS_LB_DEV = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "ops-lb" / "envs" / "dev"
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


def test_ops_lb_has_no_floating_ip() -> None:
    """The ops load balancer stays private: no .tf file of the root has a Floating IP."""
    text = "".join(path.read_text() for path in sorted(OPS_LB_DEV.glob("*.tf")))
    assert "ovh_cloud_loadbalancer" in text
    assert "floating_ip" not in text
