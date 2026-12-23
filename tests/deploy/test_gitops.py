"""Check the GitOps tree offline: ESO pin, API versions and leaf builds."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GITOPS = REPO_ROOT / "deploy" / "gitops"
PAD_C_PROD_PATH = "clusters/ovhcloud/prod"
PADC_ENVS = ("dev", "stage", "prod")
OKMS_SERVER = "https://eu-west-rbx.okms.ovh.net"
PAD_C_PROD_FILES = {
    "deploy/opentofu/ovhcloud/pad-c/envs/prod/main.tf",
    "docs/specs/2026-12-22-pad-c-ovhcloud-productie-design.md",
    "tests/deploy/test_gitops.py",
}


def kustomize_build(path: Path) -> str:
    """Render a kustomization with kustomize or kubectl, skip when neither exists."""
    if shutil.which("kustomize"):
        command = ["kustomize", "build", str(path)]
    elif shutil.which("kubectl"):
        command = ["kubectl", "kustomize", str(path)]
    else:
        pytest.skip("needs kustomize or kubectl")
    result = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0, result.stderr
    return result.stdout


def manifests(path: Path) -> list[dict]:
    """Load every YAML document under a directory."""
    documents: list[dict] = []
    for file in sorted([*path.rglob("*.yaml"), *path.rglob("*.yml")]):
        documents.extend(d for d in yaml.safe_load_all(file.read_text()) if isinstance(d, dict))
    return documents


def test_eso_pin_is_at_least_2_3() -> None:
    """platform/base pins an ESO 2.x chart that has the ovh provider."""
    release = yaml.safe_load((GITOPS / "platform/base/helmrelease.yaml").read_text())
    version = tuple(int(p) for p in release["spec"]["chart"]["spec"]["version"].split("."))
    assert (2, 3, 0) <= version < (3, 0, 0)


def test_no_eso_v1beta1_manifest() -> None:
    """No manifest under deploy/gitops uses an API that ESO 2.x dropped."""
    old = [d for d in manifests(GITOPS) if d.get("apiVersion", "").startswith("external-secrets.io/v1beta")]
    assert not old


def test_demo_leaf_builds() -> None:
    """Kustomize build succeeds on the pad B leaf."""
    assert "kind: HelmRelease" in kustomize_build(GITOPS / "clusters/ovhcloud/demo")


def test_prod_path_names_only_pad_c() -> None:
    """Git grep for the old leaf path hits only pad C files."""
    result = subprocess.run(  # noqa: S603
        ["git", "grep", "-l", PAD_C_PROD_PATH],  # noqa: S607
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode in (0, 1), result.stderr
    hits = set(result.stdout.split())
    leaf = "deploy/gitops/clusters/ovhcloud/prod/"
    assert {h for h in hits if not h.startswith(leaf)} <= PAD_C_PROD_FILES


def ovhcloud(path: str) -> Path:
    """Return a path below clusters/ovhcloud."""
    return GITOPS / "clusters/ovhcloud" / path


@pytest.mark.parametrize("leaf", [f"{e}{s}" for e in PADC_ENVS for s in ("", "/infra", "/apps")])
def test_padc_leaf_builds(leaf: str) -> None:
    """Kustomize build succeeds on each pad C leaf and its two folders."""
    assert kustomize_build(ovhcloud(leaf))


@pytest.mark.parametrize("env", PADC_ENVS)
def test_padc_infra_holds_platform_base(env: str) -> None:
    """Infra builds the ESO HelmRelease, apps builds the store and no HelmRelease."""
    assert "kind: HelmRelease" in kustomize_build(ovhcloud(f"{env}/infra"))
    apps = kustomize_build(ovhcloud(f"{env}/apps"))
    assert "kind: ClusterSecretStore" in apps
    assert "kind: HelmRelease" not in apps


@pytest.mark.parametrize("env", PADC_ENVS)
def test_store_reads_okms_with_token(env: str) -> None:
    """The ClusterSecretStore uses the ovh provider and the token Secret in external-secrets."""
    store = next(d for d in manifests(ovhcloud(f"{env}/apps")) if d.get("kind") == "ClusterSecretStore")
    provider = store["spec"]["provider"]["ovh"]
    okmsid = provider.pop("okmsid")
    assert re.fullmatch(r"CHANGE_ME_OKMS_ID|[0-9a-f-]{36}", okmsid)
    assert provider == {
        "server": OKMS_SERVER,
        "auth": {
            "token": {"tokenSecretRef": {"name": "ovh-okms-token", "namespace": "external-secrets", "key": "token"}}
        },
    }


def test_no_leaf_holds_a_secret_value() -> None:
    """No document under clusters/ is a Secret or carries data or stringData."""
    docs = manifests(GITOPS / "clusters")
    assert docs
    assert not [d for d in docs if d.get("kind") == "Secret" or "stringData" in d or "data" in d]


SRDP_BASE = GITOPS / "srdp/base"
SECRETS_TF = REPO_ROOT / "deploy/opentofu/ovhcloud/pad-c/modules/secrets/main.tf"
PADC_VALUES = REPO_ROOT / "deploy/kubernetes/srdp-chart/values-padc.yaml"


def srdp_release() -> dict:
    """Load the SRDP HelmRelease from the base."""
    return yaml.safe_load((SRDP_BASE / "helmrelease.yaml").read_text())


def has_path(tree: dict, path: str) -> bool:
    """Return whether a dotted path exists in a nested mapping."""
    node = tree
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def test_srdp_release_disables_wait() -> None:
    """Install and upgrade skip the wait, so the setup Job is not blocked."""
    spec = srdp_release()["spec"]
    assert spec["install"]["disableWait"] is True
    assert spec["upgrade"]["disableWait"] is True


def test_srdp_release_layers() -> None:
    """The release applies the four chart layers in order."""
    values_files = srdp_release()["spec"]["chart"]["spec"]["valuesFiles"]
    assert values_files == ["values.yaml", "values-prod.example.yaml", "values-hhs.yaml", "values-padc.yaml"]


def test_srdp_release_verifies_cosign() -> None:
    """The chart is verified with cosign against the hhs-release workflow."""
    verify = srdp_release()["spec"]["chart"]["spec"]["verify"]
    assert verify["provider"] == "cosign"
    assert "hhs-release\\.yml" in verify["matchOIDCIdentity"][0]["subject"]


def test_values_from_keys_exist() -> None:
    """Every valuesKey is a key of the srdp-chart-values secret in OpenTofu."""
    block = re.search(r'"srdp-chart-values"\s*=\s*\{(.*?)\n\s*\}', SECRETS_TF.read_text(), re.DOTALL)
    assert block, "srdp-chart-values block not found"
    keys = set(re.findall(r'"([a-z0-9-]+)"\s*=', block.group(1)))
    wanted = {item["valuesKey"] for item in srdp_release()["spec"]["valuesFrom"]}
    assert len(srdp_release()["spec"]["valuesFrom"]) == 9
    assert wanted <= keys


def test_values_from_paths_not_in_layer() -> None:
    """No valuesFrom targetPath is also set in values-padc.yaml."""
    layer = yaml.safe_load(PADC_VALUES.read_text())
    paths = [item["targetPath"] for item in srdp_release()["spec"]["valuesFrom"]]
    assert not [p for p in paths if has_path(layer, p)]


def test_srdp_repo_is_oci() -> None:
    """The HelmRepository points at the OCI chart registry."""
    repo = yaml.safe_load((SRDP_BASE / "helmrepository.yaml").read_text())
    assert repo["spec"]["type"] == "oci"
    assert repo["spec"]["url"] == "oci://ghcr.io/ceferonl/charts"


def test_srdp_base_builds() -> None:
    """Kustomize build succeeds on the SRDP base."""
    assert "name: srdp-hhs" in kustomize_build(SRDP_BASE)
