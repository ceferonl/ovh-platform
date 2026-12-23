"""Check the GitOps tree offline: ESO pin, API versions and leaf builds."""

import json
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml
from tests.deploy.test_chart import PADC_FILES, PADC_SCALARS, find, render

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
    """Infra builds the ESO HelmRelease."""
    assert "kind: HelmRelease" in kustomize_build(ovhcloud(f"{env}/infra"))


@pytest.mark.parametrize("env", PADC_ENVS)
def test_padc_apps_holds_srdp(env: str) -> None:
    """Apps builds the store and the SRDP HelmRelease."""
    apps = kustomize_build(ovhcloud(f"{env}/apps"))
    assert "kind: ClusterSecretStore" in apps
    assert "name: srdp\n" in apps
    assert "kind: HelmRelease" in apps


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


def srdp_chart() -> dict:
    """Load the SRDP HelmChart from the base."""
    return yaml.safe_load((SRDP_BASE / "helmchart.yaml").read_text())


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


def test_srdp_release_uses_helmchart() -> None:
    """The release installs the HelmChart srdp and has no chart template of its own."""
    spec = srdp_release()["spec"]
    assert spec["chartRef"] == {"kind": "HelmChart", "name": "srdp", "namespace": "srdp"}
    assert "chart" not in spec


def test_srdp_chart_layers() -> None:
    """The HelmChart merges the four chart layers in order."""
    values_files = srdp_chart()["spec"]["valuesFiles"]
    assert values_files == ["values.yaml", "values-prod.example.yaml", "values-hhs.yaml", "values-padc.yaml"]


def test_srdp_chart_verifies_cosign() -> None:
    """The HelmChart verifies cosign against the hhs-release workflow."""
    verify = srdp_chart()["spec"]["verify"]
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


SECRETS_TOML = REPO_ROOT / "deploy/secrets.toml"
SRDP_OVHCLOUD = GITOPS / "srdp/ovhcloud"
NO_PADC_SECRETS = {"srdp-garage"}
EXTRA_PADC_SECRETS = {"postgres-ca", "srdp-chart-values"}
DOMAIN_ROOT = "hhs.demo-platform.eu"


def externalsecrets() -> list[dict]:
    """Return the ExternalSecrets of the SRDP namespace."""
    return [
        d
        for d in manifests(SRDP_OVHCLOUD)
        if d.get("kind") == "ExternalSecret" and d["metadata"]["namespace"] == "srdp"
    ]


def built_srdp(env: str, kind: str) -> dict:
    """Return the SRDP object of a kind as a leaf builds it."""
    docs = yaml.safe_load_all(kustomize_build(ovhcloud(f"{env}/apps")))
    return next(d for d in docs if d and d.get("kind") == kind and d["metadata"]["name"] == "srdp")


def built_release(env: str) -> dict:
    """Return the SRDP HelmRelease as a leaf builds it."""
    return built_srdp(env, "HelmRelease")


def test_externalsecrets_cover_secrets_toml() -> None:
    """One ExternalSecret exists for each Secret that pad C uses."""
    declared = {s["secret"] for s in tomllib.loads(SECRETS_TOML.read_text())["secret"]}
    expected = declared - NO_PADC_SECRETS | EXTRA_PADC_SECRETS
    assert {d["metadata"]["name"] for d in externalsecrets()} == expected


def test_externalsecrets_use_okms_store() -> None:
    """Each ExternalSecret reads srdp/<name> from the ovh-secret-manager store into its own Secret."""
    docs = externalsecrets()
    assert docs
    for doc in docs:
        name = doc["metadata"]["name"]
        spec = doc["spec"]
        assert doc["apiVersion"] == "external-secrets.io/v1"
        assert doc["metadata"]["namespace"] == "srdp"
        assert spec["secretStoreRef"] == {"kind": "ClusterSecretStore", "name": "ovh-secret-manager"}
        assert spec["refreshInterval"] == "1h"
        assert spec["target"]["name"] == name
        assert spec["dataFrom"] == [{"extract": {"key": f"srdp/{name}"}}]


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_domain(env: str) -> None:
    """The built release has the domain and the S3 prefix of its environment."""
    values = built_release(env)["spec"]["values"]
    assert values["global"]["domain"] == f"{env}.{DOMAIN_ROOT}"
    assert values["ducklakeStorage"]["s3"]["prefix"] == env


def test_leaf_pins_one_version() -> None:
    """Each leaf pins a release version and dev pins the one of the base."""
    versions = {env: built_srdp(env, "HelmChart")["spec"]["version"] for env in PADC_ENVS}
    assert all(re.fullmatch(r"\d+\.\d+\.\d+(-rc\.\d+)?", v) for v in versions.values())
    assert versions["dev"] == srdp_chart()["spec"]["version"]
    assert len(set(versions.values())) == 1


def render_leaf(env: str, tmp_path: Path) -> list[dict]:
    """Render the chart with the four layers, the valuesFrom scalars and the values of a leaf."""
    values_file = tmp_path / "leaf-values.yaml"
    values_file.write_text(json.dumps(built_release(env)["spec"]["values"]))
    scalars = tuple(s for s in PADC_SCALARS if not s.startswith("global.domain="))
    return render(*PADC_FILES, set_values=scalars, extra_args=("-f", str(values_file)))


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_renders_no_placeholder_domain(env: str, tmp_path: Path) -> None:
    """The render has no placeholder domain and serves Zitadel on auth.<domain>."""
    manifests_ = render_leaf(env, tmp_path)
    text = json.dumps(manifests_)
    assert "LOAD_BALANCER_IP" not in text
    assert "nip.io" not in text
    auth = f"auth.{env}.{DOMAIN_ROOT}"
    zitadel = next(m for m in manifests_ if m["kind"] == "ConfigMap" and "zitadel" in m["metadata"]["name"])
    assert auth in json.dumps(zitadel)
    proxy = next(m for m in manifests_ if m["kind"] == "Deployment" and "oauth2-proxy" in m["metadata"]["name"])
    assert f"--oidc-issuer-url=https://{auth}" in json.dumps(proxy)


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_zitadel_route_target(env: str, tmp_path: Path) -> None:
    """The Zitadel IngressRoute points external-dns at api.<domain>, which an Ingress serves."""
    manifests_ = render_leaf(env, tmp_path)
    route = find(manifests_, "IngressRoute", "zitadel-ingressroute")
    target = route["metadata"]["annotations"]["external-dns.alpha.kubernetes.io/target"]
    assert target == f"api.{env}.{DOMAIN_ROOT}"
    hosts = {
        rule["host"]
        for m in manifests_
        if m["kind"] == "Ingress" and m["spec"].get("ingressClassName") == "srdp-traefik"
        for rule in m["spec"]["rules"]
    }
    assert target in hosts


DNS_CLASS = "srdp-traefik"
DNS_RELEASES = ("ingress", "traefik")


def dns_docs(env: str) -> list[dict]:
    """Return every document of a leaf apps build."""
    return [d for d in yaml.safe_load_all(kustomize_build(ovhcloud(f"{env}/apps"))) if d]


def dns_values(env: str) -> dict[str, dict]:
    """Return the values of both external-dns releases of a leaf, keyed by instance."""
    releases = {d["metadata"]["name"]: d for d in dns_docs(env) if d.get("kind") == "HelmRelease"}
    return {i: releases[f"external-dns-{i}"]["spec"]["values"] for i in DNS_RELEASES}


def test_dns_owner_ids_unique() -> None:
    """The six owner ids over all leaves are all different."""
    ids = [v["txtOwnerId"] for env in PADC_ENVS for v in dns_values(env).values()]
    assert len(ids) == 6
    assert len(set(ids)) == 6
    assert set(ids) == {f"padc-{e}-{i}" for e in PADC_ENVS for i in DNS_RELEASES}


@pytest.mark.parametrize("env", PADC_ENVS)
def test_dns_reads_only_srdp_traefik(env: str) -> None:
    """Each instance reads one source and only the objects of the srdp-traefik class."""
    values = dns_values(env)
    assert values["ingress"]["sources"] == ["ingress"]
    assert f"--ingress-class={DNS_CLASS}" in values["ingress"]["extraArgs"]
    assert values["traefik"]["sources"] == ["traefik-proxy"]
    assert f"--annotation-filter=kubernetes.io/ingress.class={DNS_CLASS}" in values["traefik"]["extraArgs"]


@pytest.mark.parametrize("env", PADC_ENVS)
def test_dns_policy_and_filter(env: str) -> None:
    """Both instances sync, filter on the environment zone and exclude nothing."""
    for values in dns_values(env).values():
        assert values["policy"] == "sync"
        assert values["domainFilters"] == [f"{env}.{DOMAIN_ROOT}"]
        assert "excludeDomains" not in values


@pytest.mark.parametrize("env", PADC_ENVS)
def test_dns_key_from_external_secret(env: str) -> None:
    """The OVH key comes from the Secret srdp-external-dns, which an ExternalSecret makes."""
    for values in dns_values(env).values():
        refs = {e["name"]: e["valueFrom"]["secretKeyRef"] for e in values["env"] if "valueFrom" in e}
        assert refs == {
            "OVH_CLIENT_ID": {"name": "srdp-external-dns", "key": "client-id"},
            "OVH_CLIENT_SECRET": {"name": "srdp-external-dns", "key": "client-secret"},
        }
    secret = next(
        d for d in dns_docs(env) if d.get("kind") == "ExternalSecret" and d["metadata"]["name"] == "srdp-external-dns"
    )
    assert secret["metadata"]["namespace"] == "external-dns"
    assert secret["spec"]["dataFrom"] == [{"extract": {"key": "srdp/srdp-external-dns"}}]


INSTALL_RETRIES = 3


def dns_releases(env: str) -> dict[str, dict]:
    """Return both external-dns HelmReleases of a leaf, keyed by instance."""
    releases = {d["metadata"]["name"]: d for d in dns_docs(env) if d.get("kind") == "HelmRelease"}
    return {i: releases[f"external-dns-{i}"] for i in DNS_RELEASES}


@pytest.mark.parametrize("env", PADC_ENVS)
def test_dns_traefik_waits_for_srdp(env: str) -> None:
    """The traefik-proxy instance starts after SRDP, which brings the Traefik CRDs."""
    release = dns_releases(env)["traefik"]
    assert release["spec"]["dependsOn"] == [{"name": "srdp", "namespace": "srdp"}]
    assert built_release(env)["metadata"]["name"] == "srdp"


@pytest.mark.parametrize("env", PADC_ENVS)
def test_dns_releases_retry_install(env: str) -> None:
    """Both external-dns releases retry a failed install."""
    for release in dns_releases(env).values():
        assert release["spec"]["install"]["remediation"]["retries"] == INSTALL_RETRIES


def test_srdp_release_retries_install() -> None:
    """The SRDP release retries a failed install and keeps the wait off."""
    install = srdp_release()["spec"]["install"]
    assert install["remediation"]["retries"] == INSTALL_RETRIES
    assert install["disableWait"] is True
