"""Check the Azure test-run OpenTofu root offline, without credentials."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
AZURE_DIR = REPO_ROOT / "deploy" / "opentofu" / "azure"
TOFU = shutil.which("tofu")
TOFU_TIMEOUT_SECONDS = 300
SENSITIVE_OUTPUT_NAME = re.compile(r"kubeconfig|password|secret|key")

needs_tofu = pytest.mark.skipif(TOFU is None, reason="tofu is not installed")
tofu_group = pytest.mark.xdist_group("tofu")


def run_tofu(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run tofu with fixed arguments and return the finished process."""
    assert TOFU
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [TOFU, *args], cwd=cwd, check=False, capture_output=True, text=True, timeout=TOFU_TIMEOUT_SECONDS
    )


@needs_tofu
@tofu_group
def test_azure_root_is_formatted() -> None:
    """Every file in the Azure root passes tofu fmt."""
    result = run_tofu("fmt", "-check", "-recursive", str(AZURE_DIR), cwd=REPO_ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


@needs_tofu
@tofu_group
def test_azure_root_validates(tmp_path: Path) -> None:
    """The Azure root initialises without backend and validates, in a copy."""
    root = tmp_path / "azure"
    shutil.copytree(AZURE_DIR, root, ignore=shutil.ignore_patterns(".terraform", "*.tfstate"))
    init = run_tofu("init", "-backend=false", "-input=false", cwd=root)
    assert init.returncode == 0, init.stdout + init.stderr
    validate = run_tofu("validate", cwd=root)
    assert validate.returncode == 0, validate.stdout + validate.stderr


def test_azure_sensitive_outputs_are_marked() -> None:
    """Every output with kubeconfig, password, secret or key in its name has sensitive = true."""
    outputs = re.findall(
        r'^output "(\w+)" \{(.*?)^\}', (AZURE_DIR / "outputs.tf").read_text(), re.DOTALL | re.MULTILINE
    )
    secret_outputs = [(name, body) for name, body in outputs if SENSITIVE_OUTPUT_NAME.search(name)]
    assert secret_outputs
    exposed = [name for name, body in secret_outputs if not re.search(r"^\s*sensitive\s*=\s*true$", body, re.MULTILINE)]
    assert not exposed, exposed


@pytest.mark.parametrize("local_file", ["terraform.tfstate", "x.tfvars", ".terraform/x"])
def test_azure_state_stays_out_of_git(local_file: str) -> None:
    """State, variable files and the provider cache never reach git."""
    git = shutil.which("git")
    assert git
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [git, "check-ignore", "--quiet", str(AZURE_DIR / local_file)], cwd=REPO_ROOT, check=False
    )
    assert result.returncode == 0, local_file


def test_azure_root_pins_region_and_tier() -> None:
    """The region defaults to westeurope, and AKS uses the Free tier with Cilium."""
    variables = (AZURE_DIR / "variables.tf").read_text()
    location = re.search(r'variable "location" \{(.*?)^\}', variables, re.DOTALL | re.MULTILINE)
    assert location
    assert re.search(r'default\s*=\s*"westeurope"', location[1])
    aks = (AZURE_DIR / "aks.tf").read_text()
    assert re.search(r'^\s*sku_tier\s*=\s*"Free"$', aks, re.MULTILINE)
    assert re.search(r'^\s*network_data_plane\s*=\s*"cilium"$', aks, re.MULTILINE)


def test_azurerm_stays_inside_resource_group() -> None:
    """The provider neither registers resource providers nor purges a soft-deleted vault."""
    versions = (AZURE_DIR / "versions.tf").read_text()
    assert 'resource_provider_registrations = "none"' in versions
    assert "purge_soft_delete_on_destroy = false" in versions
