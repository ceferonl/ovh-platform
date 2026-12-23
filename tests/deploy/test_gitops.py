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


INTEGRATION_LEAVES = tuple(f"integration-{e}" for e in PADC_ENVS)
PRIVATE_RANGES = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
UNGUARDED = {"flux-system", "external-secrets"}
DATA_CIDR = "${DATA_SUBNET_CIDR}"


def built_documents(path: Path) -> list[dict]:
    """Return every document of a kustomize build."""
    return [d for d in yaml.safe_load_all(kustomize_build(path)) if isinstance(d, dict)]


def egress_policies(leaf: str) -> list[dict]:
    """Return the NetworkPolicies of a leaf build."""
    return [d for d in built_documents(ovhcloud(leaf)) if d["kind"] == "NetworkPolicy"]


@pytest.mark.parametrize(
    "leaf", [f"{leaf}{s}" for leaf in INTEGRATION_LEAVES for s in ("", "/infra", "/config", "/network", "/apps")]
)
def test_integration_leaf_builds(leaf: str) -> None:
    """Kustomize build succeeds on each integration leaf and its four folders."""
    assert kustomize_build(ovhcloud(leaf))


@pytest.mark.parametrize("leaf", INTEGRATION_LEAVES)
def test_every_namespace_denies_egress(leaf: str) -> None:
    """Each Namespace except flux-system and external-secrets has default-deny-egress."""
    docs = built_documents(ovhcloud(leaf))
    namespaces = {d["metadata"]["name"] for d in docs if d["kind"] == "Namespace"} - UNGUARDED
    assert namespaces == {"integration", "srdp"}
    denied = {
        p["metadata"]["namespace"]
        for p in docs
        if p["kind"] == "NetworkPolicy"
        and p["metadata"]["name"] == "default-deny-egress"
        and p["spec"]["podSelector"] == {}
        and p["spec"]["policyTypes"] == ["Egress"]
        and not p["spec"].get("egress")
    }
    assert denied == namespaces


@pytest.mark.parametrize("leaf", INTEGRATION_LEAVES)
def test_allow_policies_per_namespace(leaf: str) -> None:
    """Each namespace holds exactly its policies, and allow-public opens TCP 443 and 22 only."""
    policies = egress_policies(leaf)
    names = {
        ns: {p["metadata"]["name"] for p in policies if p["metadata"]["namespace"] == ns}
        for ns in ("integration", "srdp")
    }
    assert names == {
        "integration": {"default-deny-egress", "allow-dns", "allow-public", "allow-postgres"},
        "srdp": {"default-deny-egress", "allow-dns"},
    }
    public = next(p for p in policies if p["metadata"]["name"] == "allow-public")
    ports = [port for rule in public["spec"]["egress"] for port in rule["ports"]]
    assert ports == [{"protocol": "TCP", "port": 443}, {"protocol": "TCP", "port": 22}]


@pytest.mark.parametrize("leaf", INTEGRATION_LEAVES)
def test_allowlist_opens_no_private_range(leaf: str) -> None:
    """Only ${DATA_SUBNET_CIDR} on ${POSTGRES_PORT} is private; 0.0.0.0/0 excepts the private ranges."""
    rules = [(p, r) for p in egress_policies(leaf) for r in p["spec"].get("egress", [])]
    assert rules
    for _, rule in rules:
        assert rule.get("to")
        for target in rule["to"]:
            block = target.get("ipBlock")
            if block is None:
                continue
            if block["cidr"] == "0.0.0.0/0":
                assert sorted(block["except"]) == sorted(PRIVATE_RANGES)
            else:
                assert block["cidr"] == DATA_CIDR
                assert rule["ports"] == [{"protocol": "TCP", "port": "${POSTGRES_PORT}"}]


@pytest.mark.parametrize("leaf", INTEGRATION_LEAVES)
def test_integration_store_reads_own_okms(leaf: str) -> None:
    """The store of the leaf uses the ovh provider and the token Secret in external-secrets."""
    store = next(d for d in manifests(ovhcloud(f"{leaf}/config")) if d.get("kind") == "ClusterSecretStore")
    assert store["metadata"]["name"] == "ovh-secret-manager"
    provider = store["spec"]["provider"]["ovh"]
    okmsid = provider.pop("okmsid")
    assert re.fullmatch(r"CHANGE_ME_OKMS_ID|[0-9a-f-]{36}", okmsid)
    assert provider == {
        "server": OKMS_SERVER,
        "auth": {
            "token": {"tokenSecretRef": {"name": "ovh-okms-token", "namespace": "external-secrets", "key": "token"}}
        },
    }


@pytest.mark.parametrize("leaf", INTEGRATION_LEAVES)
def test_network_secret_lands_in_flux_system(leaf: str) -> None:
    """ExternalSecret integration-network targets flux-system with both CIDR keys and the Postgres port."""
    secret = next(
        d
        for d in manifests(ovhcloud(f"{leaf}/config"))
        if d.get("kind") == "ExternalSecret" and d["metadata"]["name"] == "integration-network"
    )
    assert secret["metadata"]["namespace"] == "flux-system"
    assert secret["spec"]["secretStoreRef"] == {"kind": "ClusterSecretStore", "name": "ovh-secret-manager"}
    pairs = {(i["secretKey"], i["remoteRef"]["key"], i["remoteRef"]["property"]) for i in secret["spec"]["data"]}
    assert pairs == {
        ("DATA_SUBNET_CIDR", "integration/network", "data-subnet-cidr"),
        ("INTEGRATION_SUBNET_CIDR", "integration/network", "integration-subnet-cidr"),
        ("POSTGRES_PORT", "integration/network", "postgres-port"),
    }


@pytest.mark.parametrize("leaf", INTEGRATION_LEAVES)
def test_db_secret_lands_in_integration(leaf: str) -> None:
    """ExternalSecret integration-db holds the five keys in namespace integration."""
    secret = next(d for d in manifests(ovhcloud(f"{leaf}/apps")) if d.get("kind") == "ExternalSecret")
    assert secret["metadata"] == {"name": "integration-db", "namespace": "integration"}
    pairs = {(i["secretKey"], i["remoteRef"]["key"], i["remoteRef"]["property"]) for i in secret["spec"]["data"]}
    assert pairs == {
        ("ODS_READER_PASSWORD", "integration/srdp-ods-pg-reader", "password"),
        ("UC3_PASSWORD", "integration/srdp-uc3", "db-password"),
        ("PGHOST", "integration/postgres", "host"),
        ("PGPORT", "integration/postgres", "port"),
        ("ca.crt", "integration/postgres", "ca-crt"),
    }


@pytest.mark.parametrize("leaf", INTEGRATION_LEAVES)
def test_no_remote_property_holds_a_dot(leaf: str) -> None:
    """ESO reads a dot in property as a path step, so no integration remoteRef.property has one."""
    refs = [
        item["remoteRef"]
        for d in manifests(ovhcloud(leaf))
        if d.get("kind") == "ExternalSecret"
        for item in d["spec"]["data"]
    ]
    assert refs
    assert not [r for r in refs if "." in r["property"]]
