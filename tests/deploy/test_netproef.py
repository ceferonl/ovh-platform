"""Check the network trial (#274) OpenTofu roots and recipes offline, without credentials."""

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


def write_secrets(home: Path, name: str, **values: str) -> None:
    """Write a KEY=value file in the config directory of a temporary home."""
    cfg = home / ".config" / "srdp-hhs"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / name).write_text("".join(f"{key}={value}\n" for key, value in values.items()))


def test_access_root_has_no_vrack_right() -> None:
    """The access root holds one policy and no vRack action or vRack URN."""
    text = "".join(path.read_text() for path in ACCESS_DIR.glob("*.tf"))
    assert text.count('resource "ovh_iam_policy"') == 1
    assert "vrack" not in text.lower()


def test_apply_refuses_dev_project(tmp_path: Path) -> None:
    """netproef-apply exits 1 when the demo project ID equals the dev project ID."""
    write_secrets(tmp_path, "ovhcloud-dev.secrets", TF_VAR_service_name="same-project")
    write_secrets(tmp_path, "ovhcloud-netproef.secrets", TF_VAR_service_name="same-project")
    result = run_just("netproef-apply", "0", env={**os.environ, "HOME": str(tmp_path)})
    assert result.returncode == 1
    assert "refuse" in result.stderr


def test_demo_project_policy_is_demo_only() -> None:
    """The project policy names the demo project URN and project actions only."""
    block = policy_block("demo_project")
    assert re.search(r"resources\s*=\s*\[local\.demo_project_urn\]", block)
    assert policy_actions("demo_project") == {"publicCloudProject:apiovh:*"}


def test_policies_bind_only_netproef_client() -> None:
    """Every policy binds only the trial OAuth2 client."""
    text = (ACCESS_DIR / "main.tf").read_text()
    identities = re.findall(r"identities\s*=\s*\[([^\]]*)\]", text)
    assert len(identities) == 1
    assert set(identities) == {"ovh_me_api_oauth2_client.netproef.identity"}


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


def test_probe_line_has_trial_fields() -> None:
    """The probe reports address, Postgres, TLS, Traefik and egress."""
    text = (NETPROEF_DIR / "cloud-init.yaml.tftpl").read_text()
    line = re.search(r'echo "NETPROEF ([^"]*)" > /dev/ttyS0', text)
    assert line
    assert re.findall(r"(\w+)=", line[1]) == ["ts", "addr", "pg", "pgtls", "traefik", "egress"]


def test_netproef_tofu_tests_pass() -> None:
    """Tofu test passes on the trial root and on its access root."""
    for stack, passed in ((NETPROEF_DIR, 6), (ACCESS_DIR, 1)):
        init = run_tofu(stack, "init", "-backend=false", "-input=false")
        assert init.returncode == 0, init.stderr
        result = run_tofu(stack, "test")
        assert result.returncode == 0, result.stdout + result.stderr
        assert re.search(rf"\b{passed} passed\b", result.stdout), result.stdout
