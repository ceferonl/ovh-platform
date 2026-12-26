"""Check the GitOps tree offline: ESO pin, API versions and leaf builds."""

import json
import re
import shutil
import subprocess
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml
from tests.deploy.chart_schemas import helm_template, offline_chart
from tests.deploy.hub_env import hub_active, serves
from tests.deploy.test_chart import (
    CHART_DIR,
    CLASS_ANNOTATION,
    MIDDLEWARES,
    NO_SLASH,
    PADC_FILES,
    PADC_SCALARS,
    containers,
    find,
    hub_environment,
    render,
)
from tests.deploy.test_integration_chart import (
    INTEGRATION_CHART,
    KAFKA_DEPLOYMENTS,
    assert_hardened,
    compose_service,
    container,
    workloads,
)

from srdp.hub.catalog import ENTRIES, Component
from srdp.setup.local_secrets import load_secrets
from srdp.setup.okms_integration import COPIES
from srdp.setup.okms_paths import GATEWAY_ENTRY_PATH, expected_paths
from srdp.setup.okms_secrets import LAKE_SERVICES, LAKEKEEPER_SECRETS
from srdp.setup.padc_env import MADE_BY_LABEL
from srdp.setup.padc_oidc import OIDC_PATH

REPO_ROOT = Path(__file__).resolve().parents[2]
GITOPS = REPO_ROOT / "deploy" / "gitops"
PAD_C_PROD_PATH = "clusters/ovhcloud/prod"
PADC_ENVS = ("dev", "stage", "prod")
PRIVATE_CLASS = "srdp-traefik-private"
OKMS_SERVER = "https://eu-west-rbx.okms.ovh.net"
PAD_C_PROD_FILES = {
    "deploy/opentofu/ovhcloud/lakehouse/envs/prod/main.tf",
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


def test_public_ingresses_refuse_encoded_slash() -> None:
    """A GitOps Ingress outside the private class refuses %2F first."""
    ingresses = [d for d in manifests(GITOPS) if d.get("kind") == "Ingress"]
    assert ingresses, "no Ingress found under deploy/gitops"
    open_ingresses = [
        ingress["metadata"]["name"]
        for ingress in ingresses
        if ingress["spec"].get("ingressClassName") != PRIVATE_CLASS
        and ingress["metadata"].get("annotations", {}).get(MIDDLEWARES, "").split(",")[0] != NO_SLASH
    ]
    assert not open_ingresses, open_ingresses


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
SECRETS_TF = REPO_ROOT / "deploy/opentofu/ovhcloud/lakehouse/modules/secrets/main.tf"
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
    """The HelmChart merges the five chart layers in order."""
    values_files = srdp_chart()["spec"]["valuesFiles"]
    assert tuple(values_files) == PADC_FILES


def test_srdp_chart_verifies_cosign() -> None:
    """The HelmChart accepts only a platform-v* tag of platform-release.yml in ceferonl/polder."""
    verify = srdp_chart()["spec"]["verify"]
    assert verify["provider"] == "cosign"
    (identity,) = verify["matchOIDCIdentity"]
    workflows = "https://github.com/ceferonl/polder/.github/workflows"
    assert re.search(identity["subject"], f"{workflows}/platform-release.yml@refs/tags/platform-v0.1.0-rc.7")
    for refused in (
        f"{workflows}/platform-release.yml@refs/heads/main",
        f"{workflows}/images.yml@refs/tags/platform-v0.1.0",
        "https://github.com/ceferonl/srdp-hhs-demo/.github/workflows/hhs-release.yml@refs/tags/hhs-v0.1.0-rc.5",
    ):
        assert not re.search(identity["subject"], refused)


def opentofu_chart_values() -> set[str]:
    """Return the keys of the srdp-chart-values secret in OpenTofu."""
    block = re.search(r'"srdp-chart-values"\s*=\s*\{(.*?)\n\s*\}', SECRETS_TF.read_text(), re.DOTALL)
    assert block, "srdp-chart-values block not found"
    return set(re.findall(r'"([a-z0-9-]+)"\s*=', block.group(1)))


def chart_values_template() -> dict:
    """Return the template of the ExternalSecret srdp-chart-values."""
    docs = yaml.safe_load_all((GITOPS / "srdp/ovhcloud/externalsecrets.yaml").read_text())
    secret = next(d for d in docs if d and d["metadata"]["name"] == "srdp-chart-values")
    return secret["spec"]["target"].get("template", {})


def test_values_from_keys_exist() -> None:
    """Every valuesKey comes from the srdp-chart-values secret in OpenTofu or from its ExternalSecret template."""
    keys = opentofu_chart_values() | set(chart_values_template().get("data", {}))
    wanted = {item["valuesKey"] for item in srdp_release()["spec"]["valuesFrom"]}
    assert len(srdp_release()["spec"]["valuesFrom"]) == 12
    assert wanted <= keys


def test_chart_values_template_keeps_keys() -> None:
    """The template adds its keys to the OpenTofu keys and reads only OpenTofu keys."""
    template = chart_values_template()
    assert template["mergePolicy"] == "Merge"
    used = set(re.findall(r'index \. "([a-z0-9-]+)"', json.dumps(template["data"]).replace('\\"', '"')))
    assert used
    assert used <= opentofu_chart_values()


# valuesFrom replaces these lists of values-padc.yaml on purpose. The HelmRelease sets what the list held.
REPLACED_LAYER_LISTS = {"traefik.additionalArguments"}


def test_values_from_paths_not_in_layer() -> None:
    """No valuesFrom targetPath is also set in values-padc.yaml, except a list that the HelmRelease replaces."""
    layer = yaml.safe_load(PADC_VALUES.read_text())
    paths = {re.sub(r"\[\d+\]$", "", item["targetPath"]) for item in srdp_release()["spec"]["valuesFrom"]}
    assert {p for p in paths if has_path(layer, p)} == REPLACED_LAYER_LISTS


def test_srdp_repo_is_oci() -> None:
    """The HelmRepository platform points at the OCI chart registry."""
    repo = yaml.safe_load((SRDP_BASE / "helmrepository.yaml").read_text())
    assert repo["metadata"]["name"] == "platform"
    assert srdp_chart()["spec"]["sourceRef"] == {"kind": "HelmRepository", "name": "platform"}
    assert repo["spec"]["type"] == "oci"
    assert repo["spec"]["url"] == "oci://ghcr.io/ceferonl/charts"


def test_srdp_base_builds() -> None:
    """Kustomize build succeeds on the SRDP base."""
    repos = [d for d in yaml.safe_load_all(kustomize_build(SRDP_BASE)) if d["kind"] == "HelmRepository"]
    assert [repo["metadata"]["name"] for repo in repos] == ["platform"]


SECRETS_TOML = REPO_ROOT / "deploy/secrets.toml"
SRDP_OVHCLOUD = GITOPS / "srdp/ovhcloud"
# Pad C has one S3 key per service, so it has no shared DuckLake writer or reader key.
SHARED_S3_SECRETS = {"srdp-ducklake-s3-writer", "srdp-ducklake-s3-reader"}
NO_PADC_SECRETS = {"srdp-garage", "srdp-backup-s3-writer"} | SHARED_S3_SECRETS
# The dev component of the monitoring holds the ExternalSecrets of these, not srdp/ovhcloud.
DEV_MONITORING_SECRETS = {"srdp-postgres-monitoring", "srdp-monitoring-write"}
EXTRA_PADC_SECRETS = {"postgres-ca", "srdp-chart-values"} | {f"srdp-ducklake-s3-{name}" for name in LAKE_SERVICES}
KAFKA_SECRETS = {
    "kafka-cdc-reader": "cdc-reader",
    "kafka-publisher": "publisher",
    "kafka-lineage": "lineage",
    "kafka-subscriber": "subscriber",
}
DOMAIN_ROOT = "platform.cefero.nl"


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
    entries = tomllib.loads(SECRETS_TOML.read_text())["secret"]
    declared = {s["secret"] for s in entries if not s.get("scope")}
    assert {s["secret"] for s in entries} >= DEV_MONITORING_SECRETS
    expected = (
        declared - LAKEKEEPER_SECRETS - NO_PADC_SECRETS - DEV_MONITORING_SECRETS
        | EXTRA_PADC_SECRETS
        | set(KAFKA_SECRETS)
    )
    assert {d["metadata"]["name"] for d in externalsecrets()} == expected


def test_externalsecrets_name_no_shared_key() -> None:
    """The ExternalSecrets of OVHcloud name no shared DuckLake writer or reader key."""
    text = (SRDP_OVHCLOUD / "externalsecrets.yaml").read_text()
    assert not [name for name in SHARED_S3_SECRETS if name in text]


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
        if name not in KAFKA_SECRETS:
            assert spec["dataFrom"] == [{"extract": {"key": f"srdp/{name}"}}]


def remote_paths(secret: dict) -> set[str]:
    """Return the Secret Manager paths that an ExternalSecret reads."""
    spec = secret["spec"]
    return {i["remoteRef"]["key"] for i in spec.get("data", [])} | {
        i["extract"]["key"] for i in spec.get("dataFrom", [])
    }


@pytest.mark.parametrize("env", PADC_ENVS)
def test_made_by_label_marks_later_paths(env: str) -> None:
    """Exactly the ExternalSecrets whose path padc-apply and padc-secrets do not complete name a later recipe."""
    early = set(expected_paths(load_secrets())) - {GATEWAY_ENTRY_PATH, OIDC_PATH}
    docs = [d for d in built_documents(ovhcloud(f"{env}/apps")) if d["kind"] == "ExternalSecret"]
    assert docs
    recipes = re.findall(r"^([a-z][a-z0-9-]*)[^\n:]*:(?!=)", (REPO_ROOT / "Justfile").read_text(), re.MULTILINE)
    for doc in docs:
        label = doc["metadata"].get("labels", {}).get(MADE_BY_LABEL)
        late = remote_paths(doc) - early
        assert bool(label) == bool(late), f"{doc['metadata']['name']}: label {label}, later paths {late}"
        assert label is None or label in recipes, label


def test_kafka_secrets_map_okms_fields() -> None:
    """Each kafka- ExternalSecret reads the shared path and the path of its own user."""
    docs = {d["metadata"]["name"]: d for d in externalsecrets()}
    for name, user in KAFKA_SECRETS.items():
        pairs = {
            (i["secretKey"], i["remoteRef"]["key"], i["remoteRef"]["property"]) for i in docs[name]["spec"]["data"]
        }
        assert pairs == {
            ("bootstrap", "srdp/kafka", "bootstrap"),
            ("ca.crt", "srdp/kafka", "ca-crt"),
            ("client.crt", f"srdp/kafka-{user}", "cert"),
            ("client.key", f"srdp/kafka-{user}", "key"),
        }


def test_kafka_secrets_keep_retain() -> None:
    """No ExternalSecret whose target starts with kafka- sets a deletionPolicy."""
    kafka = [d for d in externalsecrets() if d["spec"]["target"]["name"].startswith("kafka-")]
    assert len(kafka) == len(KAFKA_SECRETS)
    assert not [d for d in kafka if "deletionPolicy" in d["spec"]["target"]]


def test_gitops_domain_matches_justfile() -> None:
    """The recipes and the Flux leaves use the same parent zone."""
    zone = re.search(r'^padc_zone := "([^"]+)"$', (REPO_ROOT / "Justfile").read_text(), re.MULTILINE)
    assert zone is not None
    assert zone.group(1) == DOMAIN_ROOT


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


def render_release(release: dict, tmp_path: Path) -> list[dict]:
    """Render the chart with the five layers, the valuesFrom scalars and the values of a SRDP HelmRelease."""
    values_file = tmp_path / "leaf-values.yaml"
    values_file.write_text(json.dumps(release["spec"]["values"]))
    scalars = tuple(s for s in PADC_SCALARS if not s.startswith("global.domain="))
    return render(*PADC_FILES, set_values=scalars, extra_args=("-f", str(values_file)))


def render_leaf(env: str, tmp_path: Path) -> list[dict]:
    """Render the chart with the values of a leaf."""
    return render_release(built_release(env), tmp_path)


@pytest.mark.parametrize("env", PADC_ENVS)
def test_no_service_reads_kafka_subscriber(env: str, tmp_path: Path) -> None:
    """The release names the Secret of the publisher, and never the one of the access check."""
    text = json.dumps(render_leaf(env, tmp_path))
    assert "kafka-publisher" in text
    assert "kafka-subscriber" not in text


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
    target = route["metadata"]["annotations"]["external-dns.kubernetes.io/target"]
    assert target == f"api.{env}.{DOMAIN_ROOT}"
    hosts = {
        rule["host"]
        for m in manifests_
        if m["kind"] == "Ingress" and m["spec"].get("ingressClassName") == "srdp-traefik"
        for rule in m["spec"]["rules"]
    }
    assert target in hosts


def ingress_hosts(manifest: dict) -> list[str]:
    """Return the hosts of the rules of an Ingress."""
    return [rule["host"] for rule in manifest["spec"]["rules"]]


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_public_ingress_filter(env: str, tmp_path: Path) -> None:
    """The public Traefik reads only Ingresses of class srdp-traefik."""
    args = traefik_args(render_leaf(env, tmp_path))
    assert "--providers.kubernetesingress.ingressClass=srdp-traefik" in args
    assert "--providers.kubernetescrd.ingressClass=srdp-traefik" in args


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_public_class_not_default(env: str, tmp_path: Path) -> None:
    """The IngressClass srdp-traefik is not the default of the cluster."""
    ingress_class = find(render_leaf(env, tmp_path), "IngressClass", "srdp-traefik")
    annotations = ingress_class["metadata"].get("annotations", {})
    assert annotations.get("ingressclass.kubernetes.io/is-default-class") == "false"


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_zitadel_route_class(env: str, tmp_path: Path) -> None:
    """The Zitadel IngressRoute of each leaf carries the class annotation srdp-traefik."""
    route = find(render_leaf(env, tmp_path), "IngressRoute", "zitadel-ingressroute")
    assert route["metadata"]["annotations"][CLASS_ANNOTATION] == "srdp-traefik"


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_chart_ops_routes_private(env: str, tmp_path: Path) -> None:
    """An ops host is served only with class srdp-traefik-private, and every IngressRoute has a class."""
    manifests_ = render_leaf(env, tmp_path)
    ops = f".ops.{env}.{DOMAIN_ROOT}"
    for m in manifests_:
        if m["kind"] == "Ingress" and any(h.endswith(ops) for h in ingress_hosts(m)):
            assert m["spec"]["ingressClassName"] == PRIVATE_CLASS
        if m["kind"] == "IngressRoute":
            annotation = m["metadata"].get("annotations", {}).get(CLASS_ANNOTATION)
            assert annotation
            assert ops not in json.dumps(m["spec"]) or annotation == PRIVATE_CLASS


def route_rules(manifests_: list[dict]) -> list[str]:
    """Return one Traefik rule for each path of an Ingress and each route of an IngressRoute."""
    ingresses = [
        f"Host(`{rule['host']}`) && PathPrefix(`{path['path']}`)"
        for m in manifests_
        if m["kind"] == "Ingress"
        for rule in m["spec"]["rules"]
        for path in rule["http"]["paths"]
    ]
    routes = [r["match"] for m in manifests_ if m["kind"] == "IngressRoute" for r in m["spec"]["routes"]]
    return ingresses + routes


def unrouted_links(manifests_: list[dict], active: frozenset[Component], domain: str) -> set[tuple[str, str]]:
    """Return (host, path) of every active link that no single route of the render serves."""
    rules = route_rules(manifests_)
    links = {
        (f"{entry.host}.{domain}" if entry.host else domain, entry.path)
        for entry in ENTRIES
        if entry.component in active
    }
    return {(host, path) for host, path in links if not any(serves(rule, host, path, domain) for rule in rules)}


def test_every_chart_link_has_a_route(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each link that the chart can turn on has a route for its host and path, also Grafana on the bare domain."""
    manifests_ = render("values.yaml", set_values=("quarto.enabled=true", "monitoring.enabled=true"))
    environment = hub_environment(manifests_)
    active = hub_active(environment, monkeypatch)

    assert {Component.QUARTO, Component.GRAFANA} <= active
    assert unrouted_links(manifests_, active, environment["HUB_DOMAIN"]) == set()


def test_hub_on_dev_has_only_public_apps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Dev shows no app without a public address, and each link has a route for its host and path."""
    manifests_ = render_leaf("dev", tmp_path)
    environment = hub_environment(manifests_)
    active = hub_active(environment, monkeypatch)
    domain = f"dev.{DOMAIN_ROOT}"

    assert environment["HUB_DOMAIN"] == domain
    assert active == {"dagster", "marimo", "streamlit", "api", "duckdb", "marquez", "zitadel", "portal", "grafana"}
    assert unrouted_links(manifests_, active, domain) == set()


class StrictLoader(yaml.SafeLoader):
    """A YAML loader that rejects a duplicate mapping key."""


def construct_unique_mapping(loader: StrictLoader, node: yaml.MappingNode) -> dict:
    """Build a mapping, or raise ConstructorError when a key repeats."""
    loader.flatten_mapping(node)
    keys = [loader.construct_object(key) for key, _ in node.value]
    repeated = sorted({str(key) for key in keys if keys.count(key) > 1})
    if repeated:
        msg = f"duplicate keys {repeated}"
        raise yaml.constructor.ConstructorError(None, None, msg, node.start_mark)
    return loader.construct_mapping(node)


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct_unique_mapping)


def merge_values(base: dict, overlay: dict) -> dict:
    """Merge two values trees: maps merge, every other overlay value replaces the base value."""
    merged = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_values(merged[key], value)
        else:
            merged[key] = value
    return merged


def chart_with_layers(tmp_path: Path) -> Path:
    """Copy the chart with the five layers merged into its values.yaml, as the HelmChart srdp packages it.

    The copy reads the external schemas from the repo.
    """
    chart = offline_chart(CHART_DIR, tmp_path / "srdp-chart")
    merged: dict = {}
    for name in PADC_FILES:
        merged = merge_values(merged, yaml.safe_load((CHART_DIR / name).read_text()))
    (chart / "values.yaml").write_text(yaml.safe_dump(merged))
    return chart


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_render_has_unique_keys(env: str, tmp_path: Path) -> None:
    """The render of the packaged chart with the leaf values has no duplicate key, which helm-controller rejects."""
    values_file = tmp_path / "leaf-values.yaml"
    values_file.write_text(json.dumps(built_release(env)["spec"]["values"]))
    args = ["srdp", str(chart_with_layers(tmp_path)), "--namespace", "srdp", "-f", str(values_file)]
    for scalar in PADC_SCALARS:
        args += ["--set", scalar]
    docs = [doc for doc in yaml.load_all(helm_template(*args), Loader=StrictLoader) if doc]
    assert find(docs, "Service", "srdp-traefik")["spec"]["type"] == "NodePort"


TRAEFIK_NODE_PORTS = {"web": 30080, "websecure": 30443}
FLOATING_IP = "192.0.2.10"
SUBNET_CIDR = "10.99.0.0/20"
INTEGRATION_RANGE = "10.99.12.0/22"
OPS_LB_IP = "10.99.15.253"
FAKE_CHART_VALUES = {
    "postgres-host": "pg.example.internal",
    "postgres-port": "25432",
    "s3-host": "s3.example.internal",
    "s3-region": "gra",
    "ducklake-bucket": "lake-example",
    "public-ip": FLOATING_IP,
    "subnet-cidr": SUBNET_CIDR,
    "ops-lb-ip": OPS_LB_IP,
    "ops-lb-source-cidr": INTEGRATION_RANGE,
}


def set_path(tree: dict, path: str, text: str) -> None:
    """Set a value at a Helm --set path, where only the last part may carry a list index.

    Like Helm --set, a value of only digits becomes a number.
    """
    value: str | int = int(text) if text.isdigit() else text
    *parents, last = path.split(".")
    node = tree
    for part in parents:
        node = node.setdefault(part, {})
    indexed = re.fullmatch(r"([\w-]+)\[(\d+)\]", last)
    if indexed is None:
        node[last] = value
        return
    items = node.setdefault(indexed[1], [])
    index = int(indexed[2])
    items.extend([None] * (index + 1 - len(items)))
    items[index] = value


def secret_from_template() -> dict[str, str]:
    """Return the srdp-chart-values Secret that ESO builds from the fake OpenTofu keys and the template."""
    rendered = {
        key: re.sub(r'\{\{\s*index \. "([a-z0-9-]+)"\s*\}\}', lambda m: FAKE_CHART_VALUES[m[1]], value)
        for key, value in chart_values_template()["data"].items()
    }
    return {**FAKE_CHART_VALUES, **rendered}


def flux_values(env: str, node_addresses: tuple[str, ...] = ()) -> dict:
    """Merge the values of a leaf as helm-controller does: valuesFrom first, then spec.values on top."""
    release = built_release(env)
    secret = secret_from_template()
    values: dict = {}
    for ref in release["spec"]["valuesFrom"]:
        if "targetPath" in ref:
            assert ref["name"] == "srdp-chart-values"
            set_path(values, ref["targetPath"], secret[ref["valuesKey"]])
            continue
        entry = {"kind": "Secret", "name": "integration-gateway-entry", "valuesKey": "helm-values", "optional": True}
        assert ref == entry
        if node_addresses:
            values = merge_values(values, {"global": {"integrationNodeAddresses": list(node_addresses)}})
    return merge_values(values, release["spec"]["values"])


def render_flux(env: str, tmp_path: Path, node_addresses: tuple[str, ...] = ()) -> list[dict]:
    """Render the packaged chart with the values that helm-controller gives a leaf."""
    values_file = tmp_path / "flux-values.yaml"
    values_file.write_text(json.dumps(flux_values(env, node_addresses)))
    args = ["srdp", str(chart_with_layers(tmp_path)), "--namespace", "srdp", "-f", str(values_file)]
    return [doc for doc in yaml.safe_load_all(helm_template(*args)) if doc]


def traefik_args(manifests_: list[dict]) -> list[str]:
    """Return the arguments of the public Traefik container."""
    deployment = find(manifests_, "Deployment", "srdp-traefik")
    (container,) = [c for c in deployment["spec"]["template"]["spec"]["containers"] if c["name"] == "srdp-traefik"]
    return container["args"]


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_ingress_status_is_floating_ip(env: str, tmp_path: Path) -> None:
    """Traefik writes the Floating IP into the Ingress status, and not the status of its NodePort Service."""
    args = traefik_args(render_flux(env, tmp_path))
    assert f"--providers.kubernetesingress.ingressendpoint.ip={FLOATING_IP}" in args
    assert not [a for a in args if "ingressendpoint.publishedservice" in a]


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_traefik_keeps_acme_resolver(env: str, tmp_path: Path) -> None:
    """The ACME resolver le with the TLS challenge and its storage stays, although valuesFrom sets the arguments."""
    args = {a.lower() for a in traefik_args(render_flux(env, tmp_path))}
    assert "--certificatesresolvers.le.acme.tlschallenge=true" in args
    assert "--certificatesresolvers.le.acme.storage=/data/acme.json" in args


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_proxy_protocol_from_subnet(env: str, tmp_path: Path) -> None:
    """Both entry points read the PROXY header, and trust it only from the subnet of the environment."""
    args = traefik_args(render_flux(env, tmp_path))
    for entry_point in TRAEFIK_NODE_PORTS:
        assert f"--entryPoints.{entry_point}.proxyProtocol.trustedIPs={SUBNET_CIDR}" in args
    assert not [a for a in args if "proxyProtocol.insecure" in a]


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_traefik_rollout_frees_volume(env: str, tmp_path: Path) -> None:
    """A Traefik rollout stops the old pod first, because the ACME volume attaches to one node only."""
    manifests_ = render_flux(env, tmp_path)
    claim = find(manifests_, "PersistentVolumeClaim", "srdp-traefik")
    assert claim["spec"]["accessModes"] == ["ReadWriteOnce"]
    deployment = find(manifests_, "Deployment", "srdp-traefik")
    assert deployment["spec"]["strategy"]["rollingUpdate"] == {"maxUnavailable": 1, "maxSurge": 0}


def apply_json_patch(document: dict, operations: list[dict]) -> dict:
    """Apply the add and replace operations of a JSON patch to a copy of a document."""
    patched = json.loads(json.dumps(document))
    for operation in operations:
        assert operation["op"] in {"add", "replace"}
        *parents, last = operation["path"].lstrip("/").split("/")
        node = patched
        for part in parents:
            node = node[part]
        node[last] = operation["value"]
    return patched


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_traefik_keeps_lb_source(env: str, tmp_path: Path) -> None:
    """The post-renderer sends NodePort traffic only to a node with Traefik, so no node hop hides the source."""
    service = find(render_flux(env, tmp_path), "Service", "srdp-traefik")
    renderers = built_release(env)["spec"]["postRenderers"]
    patches = [
        p
        for r in renderers
        for p in r["kustomize"]["patches"]
        if p["target"] == {"kind": "Service", "name": "srdp-traefik"}
    ]
    assert len(patches) == 1
    patched = apply_json_patch(service, yaml.safe_load(patches[0]["patch"]))
    assert patched["spec"]["externalTrafficPolicy"] == "Local"
    assert patched["spec"]["type"] == "NodePort"


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_traefik_fixed_node_ports(env: str, tmp_path: Path) -> None:
    """The public Traefik is a NodePort Service on 30080 and 30443, the targets of the OpenTofu load balancer."""
    service = find(render_leaf(env, tmp_path), "Service", "srdp-traefik")
    assert service["spec"]["type"] == "NodePort"
    assert {port["name"]: port["nodePort"] for port in service["spec"]["ports"]} == TRAEFIK_NODE_PORTS


def test_padc_layer_public_traefik_class() -> None:
    """The layer values-padc.yaml limits the public Traefik to its class, which is not the default."""
    traefik = yaml.safe_load(PADC_VALUES.read_text())["traefik"]
    assert traefik["providers"]["kubernetesIngress"]["ingressClass"] == "srdp-traefik"
    assert traefik["ingressClass"]["isDefaultClass"] is False


def test_padc_layer_api_reads_only_dagster() -> None:
    """The layer values-padc.yaml points the API at the read-only webserver, and the dev leaf keeps it."""
    assert yaml.safe_load(PADC_VALUES.read_text())["api"]["dagsterReadOnlyWebserver"] is True
    release = built_release("dev")["spec"]
    assert "api" not in release["values"]
    patches = [p for r in release["postRenderers"] for p in r["kustomize"]["patches"]]
    assert {p["target"]["name"] for p in patches} == {
        "srdp-traefik",
        "srdp-dagster-user-deployments-hr",
        "monitoring-(prometheus|loki|alloy|grafana)",
    }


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
def test_dns_txt_name_stays_in_zone(env: str) -> None:
    """The TXT record of the zone apex, which the hub uses, is a name inside the zone."""
    for values in dns_values(env).values():
        (zone,) = values["domainFilters"]
        txt_name = values.get("txtPrefix", "%{record_type}-").replace("%{record_type}", "a") + zone
        assert txt_name == f"extdns-a.{zone}"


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


INTEGRATION_LEAVES = tuple(f"integration-{e}" for e in PADC_ENVS)
PRIVATE_RANGES = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
UNGUARDED = {"flux-system", "external-secrets"}
DATA_CIDR = "${DATA_SUBNET_CIDR}"
POSTGRES_PORT = "${POSTGRES_PORT:=0}"
KAFKA_PORT = "${KAFKA_PORT:=0}"
BASE_POLICIES = {"default-deny-egress", "allow-dns", "allow-public", "allow-postgres"}
EXPECTED_INTEGRATION_POLICIES = {
    "integration-dev": BASE_POLICIES | {"allow-kafka", "allow-same-namespace"},
    "integration-stage": BASE_POLICIES,
    "integration-prod": BASE_POLICIES,
}
# Only dev has the edge proxy of the public gateway (#444).
EDGE_NAMESPACES = {"integration-dev": {"gateway-edge"}}
EDGE_POLICIES = {"default-deny-egress", "allow-dns", "allow-gravitee", "allow-data-cluster", "allow-metrics"}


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
    assert namespaces == {"integration", "srdp"} | EDGE_NAMESPACES.get(leaf, set())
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
        for ns in {p["metadata"]["namespace"] for p in policies}
    }
    assert names == {
        "integration": EXPECTED_INTEGRATION_POLICIES[leaf],
        "srdp": {"default-deny-egress", "allow-dns"},
    } | dict.fromkeys(EDGE_NAMESPACES.get(leaf, set()), EDGE_POLICIES)
    public = next(p for p in policies if p["metadata"]["name"] == "allow-public")
    ports = [port for rule in public["spec"]["egress"] for port in rule["ports"]]
    assert ports == [{"protocol": "TCP", "port": 443}, {"protocol": "TCP", "port": 22}]


@pytest.mark.parametrize("leaf", INTEGRATION_LEAVES)
def test_allowlist_opens_no_private_range(leaf: str) -> None:
    """Only ${DATA_SUBNET_CIDR} is private, on Postgres and in dev on Kafka; 0.0.0.0/0 excepts private ranges."""
    ports = {"allow-postgres": POSTGRES_PORT}
    if leaf == "integration-dev":
        ports["allow-kafka"] = KAFKA_PORT
    rules = [(p, r) for p in egress_policies(leaf) for r in p["spec"].get("egress", [])]
    assert rules
    for policy, rule in rules:
        assert rule.get("to")
        for target in rule["to"]:
            block = target.get("ipBlock")
            if block is None:
                continue
            if block["cidr"] == "0.0.0.0/0":
                assert sorted(block["except"]) == sorted(PRIVATE_RANGES)
            else:
                assert block["cidr"] == DATA_CIDR
                assert rule["ports"] == [{"protocol": "TCP", "port": ports.get(policy["metadata"]["name"])}]


SUBSTITUTION = re.compile(r"\$\{(\w+)(?::=([^}]*))?\}")


def flux_substitute(text: str, values: dict[str, str]) -> str:
    """Replace ${NAME} and ${NAME:=default} like Flux postBuild without strict mode.

    Args:
        text: Manifest text with variables.
        values: Variable values by name.

    Returns:
        The text, where a missing ${NAME} is empty and a missing ${NAME:=default} is the default.
    """
    return SUBSTITUTION.sub(lambda m: values.get(m.group(1), m.group(2) or ""), text)


@pytest.mark.parametrize("leaf", INTEGRATION_LEAVES)
def test_postgres_port_missing_opens_no_port(leaf: str) -> None:
    """Without POSTGRES_PORT the port is invalid, so the API server rejects allow-postgres."""
    ports = ports_without_port_variables(leaf, "allow-postgres")
    assert len(ports) == 1
    assert isinstance(ports[0], int)
    assert ports[0] not in range(1, 65536)


def ports_without_port_variables(leaf: str, name: str) -> list[int]:
    """Return the ports of a policy that Flux renders with both CIDRs and no port variable."""
    values = {"DATA_SUBNET_CIDR": "10.0.1.0/24", "INTEGRATION_SUBNET_CIDR": "10.0.2.0/24"}
    text = flux_substitute(kustomize_build(ovhcloud(leaf)), values)
    policy = next(d for d in yaml.safe_load_all(text) if isinstance(d, dict) and d["metadata"]["name"] == name)
    return [port["port"] for rule in policy["spec"]["egress"] for port in rule["ports"]]


def test_kafka_port_missing_opens_no_port() -> None:
    """Without KAFKA_PORT, allow-kafka renders port 0 in integration-dev."""
    assert ports_without_port_variables("integration-dev", "allow-kafka") == [0]


def test_kafka_policy_opens_one_port() -> None:
    """allow-kafka opens only TCP ${KAFKA_PORT:=0} on ${DATA_SUBNET_CIDR}."""
    policy = next(p for p in egress_policies("integration-dev") if p["metadata"]["name"] == "allow-kafka")
    assert policy["metadata"]["namespace"] == "integration"
    assert policy["spec"] == {
        "podSelector": {},
        "policyTypes": ["Egress"],
        "egress": [{"to": [{"ipBlock": {"cidr": DATA_CIDR}}], "ports": [{"protocol": "TCP", "port": KAFKA_PORT}]}],
    }


def test_same_namespace_policy_stays_inside() -> None:
    """allow-same-namespace selects only pods of its own namespace, with no ipBlock or namespaceSelector."""
    policy = next(p for p in egress_policies("integration-dev") if p["metadata"]["name"] == "allow-same-namespace")
    assert policy["metadata"]["namespace"] == "integration"
    assert policy["spec"] == {
        "podSelector": {},
        "policyTypes": ["Egress"],
        "egress": [{"to": [{"podSelector": {}}]}],
    }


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
    """ExternalSecret integration-network targets flux-system with the CIDRs, ports and addresses of its leaf."""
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
    } | (
        {
            ("KAFKA_PORT", "integration/network", "kafka-port"),
            ("OPS_LB_IP", "integration/network", "ops-lb-ip"),
        }
        if leaf == "integration-dev"
        else set()
    )


DB_PAIRS = {
    ("ODS_READER_PASSWORD", "integration/srdp-ods-pg-reader", "password"),
    ("UC3_PASSWORD", "integration/srdp-uc3", "db-password"),
    ("PGHOST", "integration/postgres", "host"),
    ("PGPORT", "integration/postgres", "port"),
    ("ca.crt", "integration/postgres", "ca-crt"),
}
# Only dev runs Gravitee and Kafka Connect.
DEV_DB_PAIRS = {
    ("GRAVITEE_DB_PASSWORD", "integration/srdp-gravitee", "db-password"),
    ("HR_CDC_PASSWORD", "integration/srdp-hr-cdc", "password"),
}


def remote_pairs(secret: dict) -> set[tuple[str, str, str]]:
    """Return (key, OKMS path, property) of each entry of an ExternalSecret."""
    return {(i["secretKey"], i["remoteRef"]["key"], i["remoteRef"]["property"]) for i in secret["spec"]["data"]}


@pytest.mark.parametrize("leaf", INTEGRATION_LEAVES)
def test_db_secret_lands_in_integration(leaf: str) -> None:
    """ExternalSecret integration-db holds the keys of its environment in namespace integration."""
    secret = find(manifests(ovhcloud(f"{leaf}/apps")), "ExternalSecret", "integration-db")
    assert secret["metadata"] == {"name": "integration-db", "namespace": "integration"}
    assert remote_pairs(secret) == (DB_PAIRS | DEV_DB_PAIRS if leaf == "integration-dev" else DB_PAIRS)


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


INTEGRATION_NAMESPACE = "integration"
KAFKA_USERS = {
    "kafka-cdc-connect": "cdc-connect",
    "kafka-uc3": "uc3",
    "kafka-camel-soap": "camel-soap",
    "kafka-verify": "verify",
}
# (key in the Secret, OKMS path, OKMS property) of each ExternalSecret of the dev leaf.
INTEGRATION_SECRETS = {
    "integration-db": DB_PAIRS | DEV_DB_PAIRS,
    "integration-gravitee": {
        ("admin-password", "integration/srdp-gravitee", "admin-password"),
        ("jwt-secret", "integration/srdp-gravitee", "jwt-secret"),
        ("node-password", "integration/srdp-gravitee", "node-password"),
        ("properties-encryption-secret", "integration/srdp-gravitee", "properties-encryption-secret"),
    },
    "integration-uc3": {
        ("client-id", "integration/uc3-client", "client-id"),
        ("client-secret", "integration/uc3-client", "client-secret"),
        ("project-id", "integration/uc3-client", "project-id"),
        ("client-private-key", "integration/srdp-uc3-sftp", "client-private-key"),
        ("host-private-key", "integration/srdp-uc3-sftp", "host-private-key"),
        ("known_hosts", "integration/srdp-uc3-sftp-public", "known-hosts"),
        ("authorized_keys", "integration/srdp-uc3-sftp-public", "authorized-keys"),
    },
    "integration-soap": {
        ("sender-keystore-password", "integration/srdp-soap", "sender-keystore-password"),
        ("truststore-password", "integration/srdp-soap", "truststore-password"),
        ("sender.p12", "integration/srdp-soap-keys", "sender-p12"),
        ("untrusted.p12", "integration/srdp-soap-keys", "untrusted-p12"),
        ("truststore.p12", "integration/srdp-soap-keys", "truststore-p12"),
    },
    **{
        name: {
            ("bootstrap", "integration/kafka", "bootstrap"),
            ("ca.crt", "integration/kafka", "ca-crt"),
            ("client.crt", f"integration/kafka-{user}", "cert"),
            ("client.key", f"integration/kafka-{user}", "key"),
        }
        for name, user in KAFKA_USERS.items()
    },
}
# padd-netcheck reads this key, no chart does.
NETCHECK_KEYS = {("integration-db", "ODS_READER_PASSWORD")}
GRAVITEE_SERVICES = {
    "api": "gravitee-management-api",
    "gateway": "gravitee-gateway",
    "portal": "gravitee-portal",
}
GRAVITEE_VERSION = "4.14.17"
JDBC_URL = "jdbc:postgresql://$(PGHOST):$(PGPORT)/gravitee?sslmode=verify-full&sslrootcert=/etc/pg/ca.crt"
RELEASE_VERSION = re.compile(r"\d+\.\d+\.\d+(-rc\.\d+)?")


def integration_docs() -> list[dict]:
    """Return every document of the apps build of the dev integration leaf."""
    return built_documents(ovhcloud("integration-dev/apps"))


def integration_object(kind: str, name: str) -> dict:
    """Return one object of the dev integration leaf, which must be in namespace integration."""
    document = find(integration_docs(), kind, name)
    assert document["metadata"]["namespace"] == INTEGRATION_NAMESPACE
    return document


def gravitee_values() -> dict:
    """Return the values of the HelmRelease gravitee."""
    return integration_object("HelmRelease", "gravitee")["spec"]["values"]


def secret_refs(env: list[dict]) -> dict[str, tuple[str, str]]:
    """Return {variable: (Secret, key)} of the variables that come from a Secret."""
    refs = {e["name"]: e["valueFrom"]["secretKeyRef"] for e in env if "valueFrom" in e}
    return {name: (ref["name"], ref["key"]) for name, ref in refs.items()}


def render_integration(tmp_path: Path, replicas: dict | None = None) -> list[dict]:
    """Render the integration chart as helm-controller does: the ConfigMap values below spec.values."""
    values = merge_values(replicas or {}, integration_object("HelmRelease", "integration")["spec"]["values"])
    values_file = tmp_path / "integration-values.yaml"
    values_file.write_text(json.dumps(values))
    return render(chart=INTEGRATION_CHART, extra_args=("-f", str(values_file)))


def test_integration_release_reads_replicas_configmap(tmp_path: Path) -> None:
    """The optional ConfigMap sets the replicas of Kafka workloads, which stay at 0 without it."""
    assert integration_object("HelmRelease", "integration")["spec"]["valuesFrom"] == [
        {"kind": "ConfigMap", "name": "integration-kafka-replicas", "valuesKey": "values.yaml", "optional": True}
    ]
    on = {"kafkaConnect": {"replicas": 1}, "uc3": {"replicas": 1}, "camelSoap": {"replicas": 1}}
    for source, expected in ((None, 0), (on, 1)):
        docs = render_integration(tmp_path, source)
        assert {find(docs, "Deployment", name)["spec"]["replicas"] for name in KAFKA_DEPLOYMENTS} == {expected}


def test_integration_release_waits_for_gravitee() -> None:
    """The release starts after gravitee, whose Ready status includes ready pods."""
    spec = integration_object("HelmRelease", "integration")["spec"]
    assert spec["dependsOn"] == [{"name": "gravitee"}]
    assert spec["install"]["remediation"]["retries"] == INSTALL_RETRIES
    gravitee = integration_object("HelmRelease", "gravitee")["spec"]
    assert not [a for a in ("install", "upgrade") if gravitee.get(a, {}).get("disableWait")]


def test_integration_release_skips_pod_wait() -> None:
    """A Debezium connector that does not run cannot hold back the post-upgrade hook gravitee-setup."""
    spec = integration_object("HelmRelease", "integration")["spec"]
    assert spec["install"]["disableWait"] is True
    assert spec["upgrade"]["disableWait"] is True


def test_integration_timeout_fits_the_hook(tmp_path: Path) -> None:
    """The time limit leaves room for the pauses between the attempts of gravitee-setup, 300 seconds each."""
    attempts = find(render_integration(tmp_path), "Job", "gravitee-setup")["spec"]["backoffLimit"] + 1
    assert attempts * 300 == 15 * 60
    assert integration_object("HelmRelease", "integration")["spec"]["timeout"] == "20m"


def test_integration_chart_is_verified() -> None:
    """The release installs the chart from ghcr.io that platform-release.yml in ceferonl/polder signed."""
    release = integration_object("HelmRelease", "integration")["spec"]
    assert release["chartRef"] == {"kind": "HelmChart", "name": "integration-chart"}
    assert "chart" not in release
    chart = integration_object("HelmChart", "integration-chart")["spec"]
    assert chart["chart"] == yaml.safe_load((INTEGRATION_CHART / "Chart.yaml").read_text())["name"]
    assert chart["sourceRef"] == {"kind": "HelmRepository", "name": "platform"}
    repository = integration_object("HelmRepository", "platform")["spec"]
    assert (repository["type"], repository["url"]) == ("oci", "oci://ghcr.io/ceferonl/charts")
    assert chart["verify"]["provider"] == "cosign"
    (identity,) = chart["verify"]["matchOIDCIdentity"]
    assert re.search(identity["issuer"], "https://token.actions.githubusercontent.com")
    workflows = "https://github.com/ceferonl/polder/.github/workflows"
    assert (REPO_ROOT / ".github/workflows/platform-release.yml").is_file()
    assert re.search(identity["subject"], f"{workflows}/platform-release.yml@refs/tags/platform-v0.1.0-rc.8")
    for other in ("platform-release.yml@refs/heads/main", "images.yml@refs/tags/platform-v0.1.0"):
        assert not re.search(identity["subject"], f"{workflows}/{other}")


def test_integration_leaf_pins_a_release() -> None:
    """The dev leaf itself sets the chart version, and the version is a release."""
    patch = find(manifests(ovhcloud("integration-dev/apps")), "HelmChart", "integration-chart")
    assert RELEASE_VERSION.fullmatch(patch["spec"]["version"])
    assert integration_object("HelmChart", "integration-chart")["spec"]["version"] == patch["spec"]["version"]


def test_gateway_has_no_public_entry() -> None:
    """No object and no Gravitee value opens an entry from outside the cluster."""
    assert not {d["kind"] for d in integration_docs()} & {"Ingress", "IngressRoute", "HTTPRoute", "Service"}
    values = gravitee_values()
    # The chart turns these four on by default.
    assert values["api"]["ingress"]["management"]["enabled"] is False
    assert values["api"]["ingress"]["portal"]["enabled"] is False
    assert values["gateway"]["ingress"]["enabled"] is False
    assert values["portal"]["ingress"]["enabled"] is False
    assert {values[part]["service"]["type"] for part in GRAVITEE_SERVICES} == {"ClusterIP"}
    assert not re.search("LoadBalancer|NodePort|httpRoute|extraObjects", json.dumps(values))


def test_gravitee_has_no_mongo_or_elastic() -> None:
    """Gravitee keeps its data in Postgres and sends no analytics."""
    values = gravitee_values()
    assert (values["management"]["type"], values["ratelimit"]["type"]) == ("jdbc", "jdbc")
    assert values["mongodb"]["enabled"] is False
    assert values["elasticsearch"]["enabled"] is False
    assert values["es"]["enabled"] is False
    assert values["api"]["analytics"]["type"] == "none"
    # The chart keeps the reporter of the gateway on, also with es.enabled false.
    assert values["gateway"]["reporters"]["elasticsearch"]["enabled"] is False


def test_gravitee_runs_the_compose_version() -> None:
    """The chart version and the three images with their digests are the ones of Compose, without the console."""
    spec = integration_object("HelmRelease", "gravitee")["spec"]
    chart = spec["chart"]["spec"]
    assert (chart["chart"], chart["version"]) == ("apim", GRAVITEE_VERSION)
    assert chart["sourceRef"] == {"kind": "HelmRepository", "name": "graviteeio"}
    assert integration_object("HelmRepository", "graviteeio")["spec"]["url"] == "https://helm.gravitee.io"
    images = {
        f"{i['name']}:{i['newTag']}@{i['digest']}"
        for r in spec["postRenderers"]
        for i in r["kustomize"].get("images", [])
    }
    assert images == {compose_service(name)["image"] for name in GRAVITEE_SERVICES.values()}
    assert {part: spec["values"][part]["enabled"] for part in ("api", "gateway", "portal", "ui")} == {
        "api": True,
        "gateway": True,
        "portal": True,
        "ui": False,
    }


def test_gravitee_admin_password_from_secret() -> None:
    """The passwords and the JWT secret come from integration-gravitee, for the only user admin."""
    values = gravitee_values()
    refs = secret_refs(values["api"]["env"])
    assert refs["gravitee_security_providers_0_users_0_password"] == ("integration-gravitee", "admin-password")
    assert refs["gravitee_jwt_secret"] == ("integration-gravitee", "jwt-secret")
    for part in ("api", "gateway"):
        node_password = secret_refs(values[part]["env"])["gravitee_services_core_http_authentication_users_admin"]
        assert node_password == ("integration-gravitee", "node-password")
    # Without these values the chart writes its default node password to the ConfigMap.
    for services in (values["api"]["http"]["services"], values["gateway"]["services"]):
        assert services["core"]["http"]["authentication"]["password"] == "set-by-the-environment"  # noqa: S105
    # Index 0 in the name of the variable is the memory provider. The chart adds its own providers after this list.
    compose = yaml.safe_load((REPO_ROOT / "config/gravitee/management-api.yml").read_text())
    assert values["security"]["providers"] == compose["security"]["providers"]
    assert values["inMemoryAuth"]["enabled"] is False
    assert values["graviteeRepoAuth"]["enabled"] is False


def test_gravitee_shares_the_encryption_secret() -> None:
    """The management API encrypts the API properties and the gateway decrypts them, so both read one Secret key."""
    values = gravitee_values()
    refs = {
        part: secret_refs(values[part]["env"]).get("gravitee_api_properties_encryption_secret")
        for part in ("api", "gateway")
    }
    assert refs == dict.fromkeys(refs, ("integration-gravitee", "properties-encryption-secret"))


def test_gravitee_values_hold_no_secret() -> None:
    """Each variable with a secret in its name comes from a Secret."""
    values = gravitee_values()
    literal = [
        entry["name"]
        for part in GRAVITEE_SERVICES
        for entry in values[part].get("env", [])
        if re.search("password|secret|users", entry["name"]) and "valueFrom" not in entry
    ]
    assert not literal
    assert "password" not in values["jdbc"]
    # With an optional reference the pod starts with the default password of the chart.
    assert '"optional"' not in json.dumps(values)


def test_gravitee_probes_need_no_password() -> None:
    """The HTTP probes of the chart send the default node password, which the gateway refuses."""
    deployment = gravitee_values()["gateway"]["deployment"]
    for name in ("startupProbe", "readinessProbe", "livenessProbe"):
        assert deployment[name]["enabled"] is False
        custom = deployment[f"custom{name[0].upper()}{name[1:]}"]
        assert custom["tcpSocket"] == {"port": "http"}


def test_gravitee_gateway_metrics_match_compose() -> None:
    """The gateway has the metrics variables of Compose, with the same values."""
    env = {e["name"]: e.get("value") for e in gravitee_values()["gateway"]["env"]}
    compose = compose_service("gravitee-gateway")["environment"]
    prefix = "gravitee_services_metrics_"
    expected = {name: value for name, value in compose.items() if name.startswith(prefix)}
    assert expected
    assert {name: value for name, value in env.items() if name.startswith(prefix)} == expected


@pytest.mark.parametrize(("part", "scopes"), [("api", ("management",)), ("gateway", ("management", "ratelimit"))])
def test_gravitee_jdbc_url_in_env(part: str, scopes: tuple[str, ...]) -> None:
    """Kubernetes expands $(PGHOST) only in an env entry after PGHOST and PGPORT."""
    values = gravitee_values()
    env = values[part]["env"]
    names = [e["name"] for e in env]
    refs = secret_refs(env)
    assert refs["PGHOST"] == ("integration-db", "PGHOST")
    assert refs["PGPORT"] == ("integration-db", "PGPORT")
    for scope in scopes:
        url = next(e for e in env if e["name"] == f"gravitee_{scope}_jdbc_url")
        assert url["value"] == JDBC_URL
        assert names.index(url["name"]) > max(names.index("PGHOST"), names.index("PGPORT"))
        assert refs[f"gravitee_{scope}_jdbc_password"] == ("integration-db", "GRAVITEE_DB_PASSWORD")
    # Every other value lands in a ConfigMap. The postgresql prefix stops the chart from a MySQL driver download.
    without_env = {k: {i: j for i, j in v.items() if i != "env"} for k, v in values.items() if isinstance(v, dict)}
    assert "$(" not in json.dumps(without_env)
    assert values["jdbc"]["url"].startswith("jdbc:postgresql:")
    (volume,) = yaml.safe_load(values[part]["extraVolumes"])
    (volume_mount,) = yaml.safe_load(values[part]["extraVolumeMounts"])
    assert volume["secret"] == {"secretName": "integration-db", "items": [{"key": "ca.crt", "path": "ca.crt"}]}
    assert volume_mount == {"name": volume["name"], "mountPath": "/etc/pg", "readOnly": True}


def test_gravitee_pods_are_restricted() -> None:
    """The pods drop every capability, as on Compose, and get no Role that reads Secrets."""
    values = gravitee_values()
    for part in GRAVITEE_SERVICES:
        context = values[part]["deployment"]["securityContext"]
        assert context == {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}}
        # One node has 8 GB, so no part scales out.
        assert values[part]["autoscaling"]["enabled"] is False
    assert values["apim"]["managedServiceAccount"] is False


def test_integration_secrets_map_okms_fields() -> None:
    """Each ExternalSecret of the dev leaf reads exactly its OKMS properties into its own Secret."""
    docs = {d["metadata"]["name"]: d for d in integration_docs() if d["kind"] == "ExternalSecret"}
    # The Secret of the edge has another namespace and type. test_gateway_entry checks it.
    del docs["gateway-edge-tls"]
    assert {name: remote_pairs(doc) for name, doc in docs.items()} == INTEGRATION_SECRETS
    for name, doc in docs.items():
        assert doc["metadata"]["namespace"] == INTEGRATION_NAMESPACE
        assert doc["spec"]["secretStoreRef"] == {"kind": "ClusterSecretStore", "name": "ovh-secret-manager"}
        # Without a deletionPolicy, the Secrets of Kafka stay when padd-kafka-down removes the OKMS paths.
        assert doc["spec"]["target"] == {"name": name}


def test_integration_secrets_read_copied_keys() -> None:
    """Each property on a path that padd-secrets copies is one of the copied keys."""
    copied = {item.target: set(item.keys) for item in COPIES}
    monitoring = [d for d in built_documents(ovhcloud("integration-dev/monitoring")) if d["kind"] == "ExternalSecret"]
    pairs = set().union(*INTEGRATION_SECRETS.values(), *map(remote_pairs, monitoring))
    read = [(path, prop) for _, path, prop in pairs if path in copied]
    assert {path for path, _ in read} == set(copied)
    assert not [(path, prop) for path, prop in read if prop not in copied[path]]


def test_soap_keystores_decode_base64() -> None:
    """Only the binary keystores are decoded, because the apps decode the SFTP keys themselves."""
    decoded = {
        (d["metadata"]["name"], i["secretKey"]): i["remoteRef"]["decodingStrategy"]
        for d in integration_docs()
        if d["kind"] == "ExternalSecret"
        for i in d["spec"]["data"]
        if "decodingStrategy" in i["remoteRef"]
    }
    assert decoded == {("integration-soap", key): "Base64" for key in ("sender.p12", "untrusted.p12", "truststore.p12")}


def chart_secret_keys(docs: list[dict]) -> set[tuple[str, str]]:
    """Return each (Secret, key) that a workload reads as a variable or as a file."""
    keys = set()
    for name, spec in workloads(docs).items():
        one = container(docs, name)
        keys |= set(secret_refs(one["env"]).values())
        mounts = {m["name"]: m["mountPath"] for m in one["volumeMounts"]}
        for volume in (v for v in spec["volumes"] if "secret" in v):
            secret = volume["secret"]
            # A volume without items holds every key, and the env names the files that the app reads.
            prefix = f"{mounts[volume['name']]}/"
            files = [e["value"].removeprefix(prefix) for e in one["env"] if e.get("value", "").startswith(prefix)]
            used = [item["key"] for item in secret["items"]] if "items" in secret else files
            assert used, (name, volume["name"])
            keys |= {(secret["secretName"], key) for key in used}
    return keys


def gravitee_secret_keys() -> set[tuple[str, str]]:
    """Return each (Secret, key) that the HelmRelease gravitee reads as a variable or as a file."""
    keys = set()
    values = gravitee_values()
    for part in ("api", "gateway"):
        keys |= set(secret_refs(values[part]["env"]).values())
        keys |= {
            (v["secret"]["secretName"], i["key"])
            for v in yaml.safe_load(values[part]["extraVolumes"])
            for i in v["secret"]["items"]
        }
    return keys


def test_secret_keys_match_the_charts(tmp_path: Path) -> None:
    """The ExternalSecrets make exactly the keys that the integration chart and Gravitee read."""
    read = chart_secret_keys(render_integration(tmp_path)) | gravitee_secret_keys()
    made = {
        (d["spec"]["target"]["name"], i["secretKey"])
        for d in integration_docs()
        # The edge is no workload of these charts. test_gateway_entry checks its keys.
        if d["kind"] == "ExternalSecret" and d["metadata"]["name"] != "gateway-edge-tls"
        for i in d["spec"]["data"]
    }
    assert made - NETCHECK_KEYS == read


def test_leaf_values_render_the_chart(tmp_path: Path) -> None:
    """The values of the dev leaf turn on every part, and each container is hardened."""
    docs = render_integration(tmp_path)
    for name in ("soap-stub", "uc3-replay", "kafka-verify"):
        assert find(docs, "CronJob", name)["spec"]["suspend"] is True
    assert find(docs, "Deployment", "uc3-sftp-receiver")["spec"]["replicas"] == 1
    assert_hardened(docs)
    env = {
        name: {e["name"]: e.get("value") for e in container(docs, name)["env"]} for name in ("uc3", "gravitee-setup")
    }
    # The names and ports of the Services in the render of apim.
    assert env["uc3"]["UC3_OEAPI_BASE_URL"] == "http://gravitee-apim-gateway:82/v2/oeapi"
    assert env["uc3"]["UC3_CA_FILE"] == "/etc/uc3-ca/ca.pem"
    assert env["uc3"]["UC3_TOKEN_URL"] == f"https://auth.dev.{DOMAIN_ROOT}/oauth/v2/token"
    assert env["gravitee-setup"]["GRAVITEE_MANAGEMENT_URL"] == "http://gravitee-apim-api:83"
    assert env["gravitee-setup"]["GRAVITEE_UPSTREAM"] == f"https://api.dev.{DOMAIN_ROOT}"


TRAEFIK_PRIVATE = GITOPS / "srdp/ovhcloud/traefik-private"
PRIVATE_NAMESPACE = "traefik-private"
PRIVATE_VALUES_NAME = "srdp-traefik-private-values"
PRIVATE_DNS_NAME = "srdp-traefik-private-dns"
INTERNAL_LB_ANNOTATION = "service.beta.kubernetes.io/openstack-internal-load-balancer"
TRAEFIK_UID = 65532


def private_docs() -> list[dict]:
    """Return every document of the traefik-private build."""
    return built_documents(TRAEFIK_PRIVATE)


def private_release() -> dict:
    """Return the HelmRelease srdp-traefik-private of the traefik-private build."""
    return next(
        d for d in private_docs() if d["kind"] == "HelmRelease" and d["metadata"]["name"] == "srdp-traefik-private"
    )


def render_private_traefik(tmp_path: Path, release: dict | None = None) -> list[dict]:
    """Render the Traefik chart with the values that helm-controller gives a srdp-traefik-private release.

    Without a release, it renders the release of the shared traefik-private build.
    """
    release = release or private_release()
    values: dict = {}
    for ref in release["spec"]["valuesFrom"]:
        assert ref["name"] == PRIVATE_VALUES_NAME
        set_path(values, ref["targetPath"], FAKE_CHART_VALUES[ref["valuesKey"]])
    values_file = tmp_path / "private-traefik-values.yaml"
    values_file.write_text(json.dumps(merge_values(values, release["spec"]["values"])))
    (dependency,) = [
        d for d in yaml.safe_load((CHART_DIR / "Chart.yaml").read_text())["dependencies"] if d["name"] == "traefik"
    ]
    chart = CHART_DIR / f"charts/traefik-{dependency['version']}.tgz"
    release_name = release["spec"].get("releaseName", release["metadata"]["name"])
    namespace = release["spec"].get("targetNamespace", release["metadata"]["namespace"])
    args = [
        release_name,
        str(chart),
        "--namespace",
        namespace,
        "-f",
        str(values_file),
    ]
    return [doc for doc in yaml.safe_load_all(helm_template(*args)) if doc]


def private_pod_spec(manifests_: list[dict]) -> dict:
    """Return the pod spec of the rendered private Traefik Deployment."""
    return find(manifests_, "Deployment", "srdp-traefik-private")["spec"]["template"]["spec"]


def gateway_edge_release() -> dict:
    """Return the HelmRelease gateway-edge of integration-dev."""
    return find(built_documents(ovhcloud("integration-dev/apps")), "HelmRelease", "gateway-edge")


@pytest.mark.parametrize("release", [private_release, gateway_edge_release])
def test_traefik_release_pins_subchart(release: Callable[[], dict]) -> None:
    """The private Traefik and the edge use the chart version and image of the SRDP subchart."""
    chart = yaml.safe_load((CHART_DIR / "Chart.yaml").read_text())
    (dependency,) = [d for d in chart["dependencies"] if d["name"] == "traefik"]
    subchart_tag = yaml.safe_load((CHART_DIR / "values.yaml").read_text())["traefik"]["image"]["tag"]
    spec = release()["spec"]
    assert spec["chart"]["spec"]["version"] == dependency["version"]
    assert spec["values"]["image"]["tag"] == subchart_tag


def test_private_traefik_ingress_class(tmp_path: Path) -> None:
    """The private Traefik owns the default IngressClass srdp-traefik-private and filters on it."""
    manifests_ = render_private_traefik(tmp_path)
    ingress_class = find(manifests_, "IngressClass", PRIVATE_CLASS)
    assert ingress_class["metadata"]["annotations"]["ingressclass.kubernetes.io/is-default-class"] == "true"
    (container,) = private_pod_spec(manifests_)["containers"]
    assert f"--providers.kubernetesingress.ingressClass={PRIVATE_CLASS}" in container["args"]
    assert f"--providers.kubernetescrd.ingressClass={PRIVATE_CLASS}" in container["args"]


def test_private_traefik_redirects_to_https(tmp_path: Path) -> None:
    """The entrypoint web of the private Traefik redirects permanently to websecure."""
    args = private_traefik_container(tmp_path)["args"]
    prefix = "--entryPoints.web.http.redirections.entryPoint."
    assert {f"{prefix}to=:443", f"{prefix}scheme=https", f"{prefix}permanent=true"} <= set(args)


def test_private_traefik_private_lb(tmp_path: Path) -> None:
    """The rendered Service is a private load balancer on the fixed IP, open to the pad C subnet only."""
    service = find(render_private_traefik(tmp_path), "Service", "srdp-traefik-private")
    assert service["spec"]["type"] == "LoadBalancer"
    assert service["metadata"]["annotations"][INTERNAL_LB_ANNOTATION] == "true"
    assert service["spec"]["loadBalancerIP"] == OPS_LB_IP
    assert service["spec"]["loadBalancerSourceRanges"] == [SUBNET_CIDR]
    spec = private_release()["spec"]
    assert {(r["kind"], r["name"], r["valuesKey"]) for r in spec["valuesFrom"]} == {
        ("Secret", PRIVATE_VALUES_NAME, "ops-lb-ip"),
        ("Secret", PRIVATE_VALUES_NAME, "subnet-cidr"),
    }
    assert not {"loadBalancerIP", "loadBalancerSourceRanges"} & set(spec["values"]["service"]["spec"])


def test_private_traefik_acme_volume(tmp_path: Path) -> None:
    """The rendered Deployment can write acme.json and never runs two pods on the RWO volume."""
    manifests_ = render_private_traefik(tmp_path)
    pod = private_pod_spec(manifests_)
    context = pod["securityContext"]
    assert context["fsGroup"] == context["runAsUser"] == context["runAsGroup"] == TRAEFIK_UID
    assert context["runAsNonRoot"] is True
    (init,) = [c for c in pod["initContainers"] if c["name"] == "fix-acme-perms"]
    assert "chmod 600 /data/acme.json" in " ".join(init["command"])
    assert [m["name"] for m in init["volumeMounts"]] == ["data"]
    deployment = find(manifests_, "Deployment", "srdp-traefik-private")
    assert deployment["spec"]["strategy"]["rollingUpdate"] == {"maxUnavailable": 1, "maxSurge": 0}
    assert [m for m in manifests_ if m["kind"] == "PersistentVolumeClaim"]


def test_private_traefik_after_srdp() -> None:
    """The release waits for srdp and skips the Traefik CRDs that srdp installs."""
    spec = private_release()["spec"]
    assert spec["dependsOn"] == [{"name": "srdp", "namespace": "srdp"}]
    assert spec["install"]["crds"] == "Skip"
    assert spec["upgrade"]["crds"] == "Skip"


def test_private_traefik_dns_challenge() -> None:
    """The resolver le-dns uses DNS-01 with the OVH key from an ExternalSecret."""
    values = private_release()["spec"]["values"]
    assert values["certificatesResolvers"]["le-dns"]["acme"]["dnsChallenge"]["provider"] == "ovh"
    env = {e["name"]: e for e in values["env"]}
    assert env["OVH_ENDPOINT"]["value"] == "ovh-eu"
    assert env["OVH_CLIENT_ID"]["valueFrom"]["secretKeyRef"] == {"name": PRIVATE_DNS_NAME, "key": "client-id"}
    assert env["OVH_CLIENT_SECRET"]["valueFrom"]["secretKeyRef"] == {"name": PRIVATE_DNS_NAME, "key": "client-secret"}
    secrets = {
        d["metadata"]["name"]: d
        for d in private_docs()
        if d["kind"] == "ExternalSecret" and d["metadata"]["namespace"] == PRIVATE_NAMESPACE
    }
    assert secrets[PRIVATE_DNS_NAME]["spec"]["dataFrom"] == [{"extract": {"key": "srdp/srdp-external-dns"}}]
    assert secrets[PRIVATE_VALUES_NAME]["spec"]["dataFrom"] == [{"extract": {"key": "srdp/srdp-chart-values"}}]


OPS_PLACEHOLDER = "example.invalid"
OAUTH_ERRORS_AND_AUTH = "srdp-oauth-errors@kubernetescrd,srdp-oauth-auth@kubernetescrd"
MIDDLEWARES_KEY = "traefik.ingress.kubernetes.io/router.middlewares"


def ops_build(env: str) -> list[dict]:
    """Return every document of the ops build of a leaf."""
    return built_documents(GITOPS / f"clusters/ovhcloud/{env}/apps/ops")


def ops_ingresses(env: str) -> dict[str, dict]:
    """Return the Ingresses of the ops build of a leaf by name."""
    return {d["metadata"]["name"]: d for d in ops_build(env) if d["kind"] == "Ingress"}


def selects(selector: dict, labels: dict) -> bool:
    """Return True when every matchLabels pair of the selector is in the labels."""
    return all(labels.get(key) == value for key, value in selector["matchLabels"].items())


def ingress_paths(manifest: dict) -> list[tuple[str, str, str, int]]:
    """Return the (host, path, service, port) tuples of an Ingress."""
    return [
        (rule["host"], path["path"], path["backend"]["service"]["name"], path["backend"]["service"]["port"]["number"])
        for rule in manifest["spec"]["rules"]
        for path in rule["http"]["paths"]
    ]


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_ops_routes_are_private(env: str) -> None:
    """Every Ingress in the ops build has class srdp-traefik-private and a host of its leaf."""
    ingresses = ops_ingresses(env)
    assert ingresses
    for ingress in ingresses.values():
        assert ingress["spec"]["ingressClassName"] == PRIVATE_CLASS
        assert all(host.endswith(f".ops.{env}.{DOMAIN_ROOT}") for host in ingress_hosts(ingress))
    assert OPS_PLACEHOLDER not in yaml.safe_dump(ops_build(env))


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_dagster_ops_route(env: str) -> None:
    """dagster.ops.<domain> goes to the read-write webserver behind the login."""
    host = f"dagster.ops.{env}.{DOMAIN_ROOT}"
    ingresses = ops_ingresses(env)
    expected = {
        "dagster-ops-ingress": ("/", OAUTH_ERRORS_AND_AUTH),
        "dagster-ops-graphql-ingress": ("/graphql", "srdp-oauth-auth@kubernetescrd"),
    }
    for name, (path, middlewares) in expected.items():
        ingress = ingresses[name]
        annotations = ingress["metadata"]["annotations"]
        assert ingress_paths(ingress) == [(host, path, "srdp-dagster-webserver", 80)]
        assert annotations[MIDDLEWARES_KEY] == middlewares
        assert annotations["traefik.ingress.kubernetes.io/router.tls.certresolver"] == "le-dns"
        assert annotations["traefik.ingress.kubernetes.io/router.tls.domains.0.main"] == f"*.ops.{env}.{DOMAIN_ROOT}"
        assert annotations["traefik.ingress.kubernetes.io/router.entrypoints"] == "websecure"


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_ops_oauth2_route(env: str) -> None:
    """The /oauth2 route of dagster.ops goes to oauth2-proxy without forward-auth."""
    ingresses = ops_ingresses(env)
    auth = ingresses["dagster-ops-auth-ingress"]
    assert ingress_paths(auth) == [(f"dagster.ops.{env}.{DOMAIN_ROOT}", "/oauth2", "srdp-oauth2-proxy", 80)]
    assert MIDDLEWARES_KEY not in auth["metadata"].get("annotations", {})
    assert auth["metadata"]["labels"]["srdp-oauth2-callback"] == "true"
    others = [i for name, i in ingresses.items() if name != "dagster-ops-auth-ingress"]
    assert all(path != "/oauth2" for i in others for _, path, _, _ in ingress_paths(i))


@pytest.mark.parametrize("env", PADC_ENVS)
def test_leaf_rw_dagster_policy(env: str, tmp_path: Path) -> None:
    """Only the private Traefik reaches the read-write Dagster, and the read-only one stays open."""
    policy = find(ops_build(env), "NetworkPolicy", "dagster-webserver-read-write")
    chart = render_leaf(env, tmp_path)
    rw = find(chart, "Deployment", "srdp-dagster-webserver")["spec"]["template"]["metadata"]["labels"]
    ro = find(chart, "Deployment", "srdp-dagster-webserver-read-only")["spec"]["template"]["metadata"]["labels"]
    assert policy["metadata"]["namespace"] == "srdp"
    assert selects(policy["spec"]["podSelector"], rw)
    assert not selects(policy["spec"]["podSelector"], ro)
    assert policy["spec"]["policyTypes"] == ["Ingress"]
    (rule,) = policy["spec"]["ingress"]
    assert rule["from"] == [
        {
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": PRIVATE_NAMESPACE}},
            "podSelector": {"matchLabels": {"app.kubernetes.io/name": "traefik"}},
        }
    ]
    assert "ports" not in rule


@pytest.mark.parametrize("env", PADC_ENVS)
def test_policy_source_matches_traefik_pods(env: str, tmp_path: Path) -> None:
    """The policy source selector matches the pod labels of the rendered private Traefik."""
    policy = find(ops_build(env), "NetworkPolicy", "dagster-webserver-read-write")
    deployment = next(d for d in render_private_traefik(tmp_path) if d["kind"] == "Deployment")
    labels = deployment["spec"]["template"]["metadata"]["labels"]
    assert selects(policy["spec"]["ingress"][0]["from"][0]["podSelector"], labels)


def private_traefik_container(tmp_path: Path) -> dict:
    """Return the Traefik container of the rendered private Traefik Deployment."""
    deployment = next(d for d in render_private_traefik(tmp_path) if d["kind"] == "Deployment")
    return deployment["spec"]["template"]["spec"]["containers"][0]


def test_private_traefik_resolver_args(tmp_path: Path) -> None:
    """The render gives le-dns the OVH DNS-01 provider and the ACME store on the volume."""
    args = private_traefik_container(tmp_path)["args"]
    assert "--certificatesresolvers.le-dns.acme.dnsChallenge.provider=ovh" in args
    assert "--certificatesresolvers.le-dns.acme.storage=/data/acme.json" in args


def test_private_traefik_ovh_env(tmp_path: Path) -> None:
    """The render sets the three OVH variables on the Traefik container."""
    names = {e["name"] for e in private_traefik_container(tmp_path)["env"]}
    assert {"OVH_ENDPOINT", "OVH_CLIENT_ID", "OVH_CLIENT_SECRET"} <= names


DEV_OPS = GITOPS / "clusters/ovhcloud/dev/apps/ops"
OPS_NODE_PORT = 30444


def dev_private_release() -> dict:
    """Return the HelmRelease srdp-traefik-private of the dev ops build."""
    return next(
        d
        for d in built_documents(DEV_OPS)
        if d["kind"] == "HelmRelease" and d["metadata"]["name"] == "srdp-traefik-private"
    )


def test_dev_private_traefik_nodeport(tmp_path: Path) -> None:
    """In dev the private Traefik Service is a NodePort with only websecure on 30444."""
    service = find(render_private_traefik(tmp_path, dev_private_release()), "Service", "srdp-traefik-private")
    assert service["spec"]["type"] == "NodePort"
    assert INTERNAL_LB_ANNOTATION not in (service["metadata"].get("annotations") or {})
    assert service["spec"]["externalTrafficPolicy"] == "Local"
    ports = {p["name"]: p for p in service["spec"]["ports"]}
    assert set(ports) == {"websecure"}
    assert ports["websecure"]["nodePort"] == OPS_NODE_PORT


@pytest.mark.parametrize("release", [private_release, dev_private_release], ids=["shared", "dev"])
def test_private_traefik_refuses_encoded(release: Callable[[], dict], tmp_path: Path) -> None:
    """The private Traefik has no Marquez, so its entrypoints refuse all seven encoded characters."""
    (container,) = private_pod_spec(render_private_traefik(tmp_path, release()))["containers"]
    assert_refuses_all_encoded(container["args"])


def assert_refuses_all_encoded(args: list[str]) -> None:
    """Assert that the entrypoints web and websecure refuse all seven encoded characters."""
    for entrypoint in ("web", "websecure"):
        prefix = f"--entryPoints.{entrypoint}.http.encodedCharacters."
        options = [a for a in args if a.startswith(prefix)]
        assert len(options) == 7
        assert all(option.endswith("=false") for option in options)


def test_dev_private_websecure_keeps_filter() -> None:
    """The dev patch adds the NodePort to websecure and keeps the filter of the shared base."""
    websecure = dev_private_release()["spec"]["values"]["ports"]["websecure"]
    assert websecure["nodePort"] == OPS_NODE_PORT
    options = websecure["http"]["encodedCharacters"]
    assert len(options) == 7
    assert not any(options.values())


def test_release_upgrades_crds() -> None:
    """Flux skips CRDs on an upgrade by default, and the new Middleware field needs them."""
    assert srdp_release()["spec"]["upgrade"]["crds"] == "CreateReplace"


def test_dev_private_traefik_network_policy(tmp_path: Path) -> None:
    """In dev one NetworkPolicy lets only the demo range reach the Traefik pods on websecure."""
    manifests_ = render_private_traefik(tmp_path, dev_private_release())
    (policy,) = [m for m in manifests_ if m["kind"] == "NetworkPolicy"]
    assert policy["metadata"]["namespace"] == PRIVATE_NAMESPACE
    deployment = find(manifests_, "Deployment", "srdp-traefik-private")
    labels = deployment["spec"]["template"]["metadata"]["labels"]
    selector = policy["spec"]["podSelector"]
    assert selector["matchLabels"]
    assert selects(selector, labels)
    assert policy["spec"]["policyTypes"] == ["Ingress"]
    (rule,) = policy["spec"]["ingress"]
    assert rule["from"] == [{"ipBlock": {"cidr": INTEGRATION_RANGE}}]
    assert rule["ports"] == [{"protocol": "TCP", "port": "websecure"}]
    (container,) = deployment["spec"]["template"]["spec"]["containers"]
    assert "websecure" in {p["name"] for p in container["ports"]}


def test_private_traefik_resources(tmp_path: Path) -> None:
    """Every container of the private Traefik, shared and in dev, sets CPU and memory requests and limits."""
    missing = [
        f"{release_name}/{container['name']}: {kind}.{unit}"
        for release_name, release in (("shared", private_release()), ("dev", dev_private_release()))
        for container in containers(private_pod_spec(render_private_traefik(tmp_path, release)))
        for kind in ("requests", "limits")
        for unit in ("cpu", "memory")
        if not (container.get("resources") or {}).get(kind, {}).get(unit)
    ]
    assert missing == []


def test_dev_private_traefik_values_from() -> None:
    """In dev valuesFrom only reads ops-lb-source-cidr, a key of the OpenTofu chart values."""
    value_refs = dev_private_release()["spec"]["valuesFrom"]
    assert {(r["kind"], r["name"], r["valuesKey"]) for r in value_refs} == {
        ("Secret", PRIVATE_VALUES_NAME, "ops-lb-source-cidr"),
    }
    assert [r["targetPath"] for r in value_refs] == ["global.opsLbSourceCidr"]
    assert "ops-lb-source-cidr" in opentofu_chart_values()


def test_dev_ops_patch_targets_release() -> None:
    """The NodePort patch of the dev ops folder targets only the HelmRelease srdp-traefik-private."""
    kustomization = yaml.safe_load((DEV_OPS / "kustomization.yaml").read_text())
    (patch,) = [p for p in kustomization["patches"] if p["path"] == "traefik-private-nodeport.yaml"]
    assert patch["target"] == {"kind": "HelmRelease", "name": "srdp-traefik-private"}


@pytest.mark.parametrize("env", [e for e in PADC_ENVS if e != "dev"])
def test_leaf_apps_without_ops(env: str) -> None:
    """The apps build of stage and prod holds no part of the ops layer."""
    for doc in built_documents(GITOPS / f"clusters/ovhcloud/{env}/apps"):
        name = doc["metadata"]["name"]
        assert doc["metadata"].get("namespace") != PRIVATE_NAMESPACE
        assert not (doc["kind"] == "HelmRelease" and name == "srdp-traefik-private")
        assert doc["kind"] != "NetworkPolicy"
        assert doc["kind"] != "Ingress"


def test_dev_leaf_apps_with_ops() -> None:
    """The apps build of dev holds the private Traefik on its NodePort, the ops route and the Dagster policy."""
    docs = built_documents(GITOPS / "clusters/ovhcloud/dev/apps")
    release = find(docs, "HelmRelease", "srdp-traefik-private")
    assert "ops-lb-source-cidr" in {r["valuesKey"] for r in release["spec"]["valuesFrom"]}
    assert release["spec"]["values"]["service"]["spec"]["type"] == "NodePort"
    ingress = find(docs, "Ingress", "dagster-ops-ingress")
    assert ingress["spec"]["ingressClassName"] == "srdp-traefik-private"
    assert {rule["host"] for rule in ingress["spec"]["rules"]} == {f"dagster.ops.dev.{DOMAIN_ROOT}"}
    assert find(docs, "NetworkPolicy", "dagster-webserver-read-write")["metadata"]["namespace"] == "srdp"


def test_only_ovhcloud_skips_the_group_check() -> None:
    """The ConfigMap that skips the group check exists for OVHcloud and in no other deploy file."""
    found = [d for d in manifests(SRDP_OVHCLOUD) if d.get("metadata", {}).get("name") == "kafka-access-check"]
    assert [(d["kind"], d["metadata"]["namespace"], d["data"]) for d in found] == [
        ("ConfigMap", "srdp", {"skip-foreign-group-check": "true"})
    ]
    kustomization = yaml.safe_load((SRDP_OVHCLOUD / "kustomization.yaml").read_text())
    assert "kafka-access-check.yaml" in kustomization["resources"]
    deploy = SRDP_OVHCLOUD.parents[2]
    hits = {
        path.relative_to(deploy).as_posix()
        for path in deploy.rglob("*")
        if path.is_file()
        and ".terraform" not in path.parts
        and path.suffix in {".yaml", ".yml", ".tf", ".toml", ".env", ".example"}
        and any(n in path.read_text() for n in ("skip-foreign-group-check", "SKIP_FOREIGN_GROUP_CHECK"))
    }
    assert hits == {"gitops/srdp/ovhcloud/kafka-access-check.yaml"}
