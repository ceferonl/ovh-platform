"""Check the OVHcloud reference deployment files offline, without credentials."""

from pathlib import Path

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
