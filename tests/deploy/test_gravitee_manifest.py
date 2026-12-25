"""Test the script that derives the Gravitee values and kustomization from the HelmRelease, offline."""

import importlib.util
import re
import shutil
import subprocess
from pathlib import Path
from types import ModuleType

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "gravitee_manifest.py"
HELMRELEASE = ROOT / "deploy" / "gitops" / "integration" / "base" / "helmrelease-gravitee.yaml"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gravitee_manifest", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_output_equals_the_helmrelease(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The values file and the printed chart reference come from the HelmRelease."""
    _load().main([str(tmp_path)])
    release = yaml.safe_load(HELMRELEASE.read_text())["spec"]
    assert yaml.safe_load((tmp_path / "values.yaml").read_text()) == release["values"]
    assert capsys.readouterr().out == f"https://helm.gravitee.io apim {release['chart']['spec']['version']}\n"


def test_images_keep_their_digest(tmp_path: Path) -> None:
    """The kustomization pins the rendered manifest to the images of the postRenderers."""
    _load().main([str(tmp_path)])
    kustomization = yaml.safe_load((tmp_path / "kustomization.yaml").read_text())
    release = yaml.safe_load(HELMRELEASE.read_text())["spec"]
    assert kustomization["resources"] == ["gravitee.yaml"]
    assert kustomization["namespace"] == "integration"
    assert kustomization["images"] == release["postRenderers"][0]["kustomize"]["images"]
    assert len(kustomization["images"]) == 3
    assert all(re.fullmatch(r"sha256:[0-9a-f]{64}", image["digest"]) for image in kustomization["images"])


def test_unknown_post_renderer_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A post renderer that the script cannot copy stops it, so no change is lost without a message."""
    module = _load()
    release = yaml.safe_load(HELMRELEASE.read_text())
    release["spec"]["postRenderers"][0]["kustomize"]["patches"] = [{"patch": "[]"}]
    changed = tmp_path / "helmrelease.yaml"
    changed.write_text(yaml.safe_dump(release))
    monkeypatch.setattr(module, "HELMRELEASE", changed)
    with pytest.raises(ValueError, match="patches"):
        module.main([str(tmp_path)])
    assert not (tmp_path / "kustomization.yaml").exists()


def test_kustomize_pins_a_rendered_image(tmp_path: Path) -> None:
    """``kubectl kustomize`` accepts the kustomization and sets the namespace and the digest."""
    kubectl = shutil.which("kubectl")
    if kubectl is None:
        pytest.skip("kubectl not installed")
    module = _load()
    module.main([str(tmp_path)])
    (tmp_path / "gravitee.yaml").write_text(
        "apiVersion: v1\nkind: Pod\nmetadata:\n  name: gateway\n"
        "spec:\n  containers:\n    - name: gateway\n      image: graviteeio/apim-gateway:4.14.17\n"
    )
    result = subprocess.run(  # noqa: S603
        [kubectl, "kustomize", str(tmp_path)], capture_output=True, text=True, check=True
    )
    pod = yaml.safe_load(result.stdout)
    assert pod["metadata"]["namespace"] == "integration"
    assert re.fullmatch(r"graviteeio/apim-gateway:4\.14\.17@sha256:[0-9a-f]{64}", pod["spec"]["containers"][0]["image"])
