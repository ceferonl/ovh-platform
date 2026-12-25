"""Render the local flux-kustomizations chart of the pad C flux module with `helm template`."""

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CHART_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "lakehouse" / "modules" / "flux" / "chart"
LEAF = "deploy/gitops/clusters/ovhcloud/dev"
SOURCE_REF = {"kind": "GitRepository", "name": "flux2-sync"}

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")

Manifest = dict[str, Any]


def render(tmp_path: Path, kustomizations: list[dict[str, Any]]) -> dict[str, Manifest]:
    """Render the chart with the values the module passes and return the manifests by name."""
    values = tmp_path / "values.yaml"
    values.write_text(yaml.safe_dump({"source": "flux2-sync", "interval": "2m", "kustomizations": kustomizations}))
    args = ["helm", "template", "flux-kustomizations", str(CHART_DIR), "--namespace", "flux-system", "-f", str(values)]
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(args, capture_output=True, text=True, check=True)  # noqa: S603
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    return {doc["metadata"]["name"]: doc for doc in docs}


def test_chart_makes_named_kustomizations(tmp_path: Path) -> None:
    """Infra and apps render with their own name, path, source, and apps depends on infra."""
    rendered = render(
        tmp_path,
        [
            {"name": "infra", "path": f"{LEAF}/infra", "depends_on": [], "wait": True, "substitute_from": []},
            {"name": "apps", "path": f"{LEAF}/apps", "depends_on": ["infra"], "wait": False, "substitute_from": []},
        ],
    )
    assert list(rendered) == ["infra", "apps"]
    for name, doc in rendered.items():
        assert doc["apiVersion"] == "kustomize.toolkit.fluxcd.io/v1"
        assert doc["kind"] == "Kustomization"
        assert doc["metadata"]["namespace"] == "flux-system"
        assert doc["spec"]["path"] == f"./{LEAF}/{name}"
        assert doc["spec"]["sourceRef"] == SOURCE_REF
        assert doc["spec"]["interval"] == "2m"
        assert doc["spec"]["prune"] is True
    infra, apps = rendered["infra"]["spec"], rendered["apps"]["spec"]
    assert infra["wait"] is True
    assert "wait" not in apps
    assert apps["dependsOn"] == [{"name": "infra"}]
    assert "dependsOn" not in infra
    assert "postBuild" not in infra


def test_chart_sets_substitute_from(tmp_path: Path) -> None:
    """An item with substitute_from renders postBuild.substituteFrom, as #104 needs."""
    source = {"kind": "Secret", "name": "integration-network"}
    rendered = render(
        tmp_path,
        [{"name": "network", "path": f"{LEAF}/network", "depends_on": [], "wait": False, "substitute_from": [source]}],
    )
    assert rendered["network"]["spec"]["postBuild"] == {"substituteFrom": [source]}
