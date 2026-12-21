"""Check the OVHcloud reference deployment files offline, without credentials."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
OVHCLOUD_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud"
GITOPS_CLUSTERS = REPO_ROOT / "deploy" / "gitops" / "clusters"
FLUX_LEAF = GITOPS_CLUSTERS / "ovhcloud" / "prod"


def test_flux_leaf_holds_only_platform_base() -> None:
    """The OVHcloud leaf reconciles the shared platform base and nothing else."""
    kustomization = yaml.safe_load((FLUX_LEAF / "kustomization.yaml").read_text())
    assert kustomization["resources"] == ["../../../platform/base"]


def test_no_scaleway_gitops_leaf_is_left() -> None:
    """Only the OVHcloud leaves remain under clusters/."""
    assert sorted(path.name for path in GITOPS_CLUSTERS.iterdir()) == ["ovhcloud"]


PLACEHOLDER = re.compile(r"CHANGE_ME_[A-Z0-9_]+")
SECRETS_EXAMPLE = OVHCLOUD_DIR / "secrets.sh.example"
BACKEND_EXAMPLE = OVHCLOUD_DIR / "backend.hcl.example"
PROVIDER_VARIABLES = {
    "OVH_ENDPOINT",
    "OVH_CLIENT_ID",
    "OVH_CLIENT_SECRET",
    "TF_VAR_service_name",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
}


def test_secrets_example_has_only_placeholders() -> None:
    """Every variable the providers and the backend need is there, with a CHANGE_ME_ value."""
    exports = dict(re.findall(r'^export (\w+)="([^"]*)"$', SECRETS_EXAMPLE.read_text(), re.MULTILINE))
    assert set(exports) == PROVIDER_VARIABLES
    assert all(PLACEHOLDER.fullmatch(value) for value in exports.values()), exports


def test_backend_example_has_only_placeholders() -> None:
    """Bucket, region and endpoint come from the bootstrap outputs, never from git."""
    text = BACKEND_EXAMPLE.read_text()
    assert {"bucket", "region", "endpoints"} <= set(re.findall(r"^(\w+)\s*=", text, re.MULTILINE))
    values = re.findall(r'"([^"]*)"', text)
    assert values
    assert all(PLACEHOLDER.fullmatch(value) for value in values), values


def test_flux_reconciles_an_existing_leaf() -> None:
    """The path in flux.tf is a leaf that exists in this repo."""
    flux_path = re.search(r'flux_path\s*=\s*"([^"]+)"', (OVHCLOUD_DIR / "flux.tf").read_text())
    assert flux_path
    assert (REPO_ROOT / flux_path[1] / "kustomization.yaml").is_file()


@pytest.mark.parametrize(
    "local_file",
    ["backend.hcl", "secrets.sh", "kubeconfig.yaml", "terraform.tfstate", "bootstrap/terraform.tfstate"],
)
def test_local_stack_files_are_ignored(local_file: str) -> None:
    """Files with keys, endpoints or state never reach git."""
    git = shutil.which("git")
    assert git
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [git, "check-ignore", "--quiet", str(OVHCLOUD_DIR / local_file)], cwd=REPO_ROOT, check=False
    )
    assert result.returncode == 0, local_file
