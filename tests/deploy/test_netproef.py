"""Check the network trial (#265) OpenTofu roots and recipes offline, without credentials."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

# `tofu init` writes .terraform into a directory of the repo, so the tofu tests share one
# pytest-xdist worker (`--dist loadgroup` in CI).
pytestmark = pytest.mark.xdist_group("tofu")

REPO_ROOT = Path(__file__).resolve().parents[2]
NETPROEF_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "netproef"
ACCESS_DIR = NETPROEF_DIR / "access"
STATE_DIR = "$HOME/.config/srdp-hhs"

DEV_VRACK_ACTIONS = {
    "vrack:apiovh:get",
    "vrack:apiovh:task/get",
    "vrack:apiovh:cloudProject/get",
    "vrack:apiovh:cloudProject/attach",
}
DEMO_VRACK_ACTIONS = DEV_VRACK_ACTIONS | {"vrack:apiovh:cloudProject/detach"}


def policy_block(name: str) -> str:
    """Return the text of one ovh_iam_policy resource in the access root."""
    text = (ACCESS_DIR / "main.tf").read_text()
    block = re.search(rf'resource "ovh_iam_policy" "{name}" \{{.*?\n\}}', text, re.DOTALL)
    assert block, name
    return block[0]


def policy_actions(name: str) -> set[str]:
    """Return the allow list of one ovh_iam_policy resource."""
    allow = re.search(r"allow\s*=\s*\[([^\]]*)\]", policy_block(name), re.DOTALL)
    assert allow, name
    return set(re.findall(r'"([^"]+)"', allow[1]))


def run_tofu(stack: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run tofu in a stack directory, or skip when tofu is not installed."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [tofu, f"-chdir={stack}", *args], capture_output=True, text=True, check=False
    )


def run_just(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a just command in the repo root, or skip when just is not installed."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [just, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False, env=env
    )


def test_dev_vrack_policy_cannot_detach() -> None:
    """The policy on the dev vRack allows read and attach, and no detach."""
    assert policy_actions("dev_vrack") == DEV_VRACK_ACTIONS


def test_demo_vrack_policy_can_move_demo() -> None:
    """The policy on the demo vRack allows read, attach and detach."""
    assert policy_actions("demo_vrack") == DEMO_VRACK_ACTIONS


def test_demo_project_policy_is_demo_only() -> None:
    """The project policy names the demo project URN and project actions only."""
    block = policy_block("demo_project")
    assert re.search(r"resources\s*=\s*\[local\.demo_project_urn\]", block)
    assert policy_actions("demo_project") == {"publicCloudProject:apiovh:*"}


def test_each_vrack_policy_has_one_vrack() -> None:
    """The dev vRack URN appears only in the dev policies, the demo URN only in the demo policy."""
    for name in ("dev_vrack", "dev_vrack_rollback"):
        assert re.search(r"resources\s*=\s*\[local\.dev_vrack_urn\]", policy_block(name)), name
    assert re.search(r"resources\s*=\s*\[local\.demo_vrack_urn\]", policy_block("demo_vrack"))
    text = (ACCESS_DIR / "main.tf").read_text()
    assert text.count("resources   = [local.dev_vrack_urn]") == 2
    assert text.count("local.demo_vrack_urn]") == 1


def test_rollback_policy_is_detach_only() -> None:
    """The rollback policy is off by default and allows only detach."""
    assert policy_actions("dev_vrack_rollback") == {"vrack:apiovh:cloudProject/detach"}
    assert "count = var.rollback ? 1 : 0" in policy_block("dev_vrack_rollback")
    variables = (ACCESS_DIR / "variables.tf").read_text()
    assert re.search(r'variable "rollback" \{[^}]*default\s*=\s*false', variables, re.DOTALL)


def test_policies_bind_only_netproef_client() -> None:
    """Every policy binds only the trial OAuth2 client."""
    text = (ACCESS_DIR / "main.tf").read_text()
    identities = re.findall(r"identities\s*=\s*\[([^\]]*)\]", text)
    assert len(identities) == 4
    assert set(identities) == {"ovh_me_api_oauth2_client.netproef.identity"}


def test_vrack_back_refuses_dev_project(tmp_path: Path) -> None:
    """netproef-vrack-back exits 1 when the demo project ID equals the dev project ID."""
    cfg = tmp_path / ".config" / "srdp-hhs"
    cfg.mkdir(parents=True)
    (cfg / "ovhcloud-dev.secrets").write_text("TF_VAR_service_name=same-project\n")
    (cfg / "ovhcloud-netproef.secrets").write_text(
        "TF_VAR_service_name=same-project\nTF_VAR_demo_vrack_id=pn-1\nTF_VAR_dev_vrack_id=pn-2\n"
    )
    (cfg / "ovhcloud-admin.secrets").write_text("OVH_CLIENT_ID=x\nOVH_CLIENT_SECRET=y\n")
    env = {**os.environ, "HOME": str(tmp_path), "PATH": os.environ["PATH"]}
    result = run_just("netproef-vrack-back", env=env)
    assert result.returncode == 1
    assert "refuse" in result.stderr


def test_netproef_state_is_private() -> None:
    """Both roots keep their state under ~/.config/srdp-hhs, with umask 077."""
    for recipe, state in (
        ("netproef-access", "ovhcloud-netproef-access.tfstate"),
        ("_netproef-tofu", "ovhcloud-netproef.tfstate"),
    ):
        shown = run_just("--show", recipe).stdout
        assert "umask 077" in shown, recipe
        assert f'-backend-config="path={STATE_DIR}/{state}"' in shown or f"path=$cfg/{state}" in shown, recipe


def test_netproef_has_no_public_address() -> None:
    """No floating IP, no public interface and no public IP on the trial resources."""
    text = (NETPROEF_DIR / "main.tf").read_text()
    assert "auto_assign_public_ip" not in text
    assert "floating_ip" not in text


def test_netproef_tofu_tests_pass() -> None:
    """Tofu test passes on the trial root and on its access root."""
    for stack, passed in ((NETPROEF_DIR, 7), (ACCESS_DIR, 4)):
        init = run_tofu(stack, "init", "-backend=false", "-input=false")
        assert init.returncode == 0, init.stderr
        result = run_tofu(stack, "test")
        assert result.returncode == 0, result.stdout + result.stderr
        assert re.search(rf"\b{passed} passed\b", result.stdout), result.stdout
