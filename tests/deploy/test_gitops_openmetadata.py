"""Check the OpenMetadata base of the GitOps tree: render the pinned upstream charts offline."""

import base64
import copy
import re
import shutil
import tempfile
import tomllib
from pathlib import Path

import pytest
import yaml
from tests.deploy.chart_schemas import external_schemas, helm_template, unpack_chart
from tests.deploy.test_gitops import (
    DEV_MONITORING_SECRETS,
    DOMAIN_ROOT,
    FAKE_CHART_VALUES,
    GITOPS,
    PADC_ENVS,
    PADC_VALUES,
    PRIVATE_CLASS,
    SECRETS_TOML,
    built_release,
    kustomize_build,
    ovhcloud,
    set_path,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BASE = GITOPS / "openmetadata/base"
CHARTS = GITOPS / "openmetadata/charts"
NAMESPACE = "srdp"
RELEASE_FILES = {"openmetadata": "helmrelease.yaml", "openmetadata-search": "helmrelease-search.yaml"}
SERVER = "docker.io/openmetadata/server:2.1.2@sha256:0a9eebfc52f076373d3e4b2fb7cc9986b638f0ee3d75a2ef532ee3eee2ced515"
SEARCH = (
    "docker.io/opensearchproject/opensearch:3.4.0"
    "@sha256:1647ce2e07371f1ac8bbad28890a64ef77c5a694a61f656120f0ace09e66bf48"
)
OUTSIDE_SECRETS = {"srdp-openmetadata", "srdp-openmetadata-jwt", "postgres-ca"}
SERVER_CONTAINERS = {"run-db-migrations", "openmetadata", "cron-reindex"}


def has_component(env: str) -> bool:
    """Return whether the apps folder of a leaf names the Component."""
    leaf = yaml.safe_load((ovhcloud(f"{env}/apps") / "kustomization.yaml").read_text())
    return any(component.endswith("openmetadata/base") for component in leaf.get("components", []))


OPENMETADATA_LEAVES = tuple(env for env in PADC_ENVS if has_component(env))

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")


@pytest.fixture(scope="module", autouse=True)
def _upstream_charts() -> None:
    """Fail rather than skip without the chart archives, so CI cannot pass by testing nothing."""
    if not all((CHARTS / f"{chart}-{version}.tgz").is_file() for chart, version in pinned_charts()):
        pytest.fail("charts missing, run `just openmetadata-charts`")


def release(name: str) -> dict:
    """Return the HelmRelease of a release name."""
    return yaml.safe_load((BASE / RELEASE_FILES[name]).read_text())


def pinned_charts() -> list[tuple[str, str]]:
    """Return the chart name and version of every HelmRelease."""
    specs = [release(name)["spec"]["chart"]["spec"] for name in RELEASE_FILES]
    return [(spec["chart"], spec["version"]) for spec in specs]


def chart_pins() -> dict[str, str]:
    """Return the chart version per release name."""
    return {name: release(name)["spec"]["chart"]["spec"]["version"] for name in RELEASE_FILES}


def leaf_release(env: str, name: str) -> dict:
    """Return the HelmRelease of a release name as the apps folder of a leaf builds it."""
    [found] = [d for d in built_docs(f"{env}/apps") if d["kind"] == "HelmRelease" and d["metadata"]["name"] == name]
    return found


def render_release(env: str, name: str) -> list[dict]:
    """Render a HelmRelease of a leaf: pinned chart, fake valuesFrom values and its postRenderers."""
    spec = leaf_release(env, name)["spec"]
    values = copy.deepcopy(spec["values"])
    for ref in spec.get("valuesFrom", []):
        set_path(values, ref["targetPath"], FAKE_CHART_VALUES[ref["valuesKey"]])
    chart = spec["chart"]["spec"]
    archive = CHARTS / f"{chart['chart']}-{chart['version']}.tgz"
    args = [spec["releaseName"], str(archive), "--namespace", NAMESPACE, "--values", "-"]
    rendered = helm_template(*args, stdin=yaml.safe_dump(values))
    patches = [p for r in spec.get("postRenderers", []) for p in r["kustomize"]["patches"]]
    return [doc for doc in yaml.safe_load_all(post_render(rendered, patches) if patches else rendered) if doc]


def post_render(manifests: str, patches: list[dict]) -> str:
    """Apply the Kustomize patches of postRenderers to rendered manifests, as helm-controller does."""
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "rendered.yaml").write_text(manifests)
        kustomization = {"resources": ["rendered.yaml"], "patches": patches}
        (Path(folder) / "kustomization.yaml").write_text(yaml.safe_dump(kustomization))
        return kustomize_build(Path(folder))


def pod_specs(docs: list[dict]) -> list[dict]:
    """Return every pod spec in the render."""
    specs = []
    for doc in docs:
        if doc["kind"] == "Pod":
            specs.append(doc["spec"])
        elif doc["kind"] == "CronJob":
            specs.append(doc["spec"]["jobTemplate"]["spec"]["template"]["spec"])
        elif "template" in doc.get("spec", {}):
            specs.append(doc["spec"]["template"]["spec"])
    return specs


def containers(docs: list[dict]) -> list[dict]:
    """Return every container and init container in the render."""
    return [c for pod in pod_specs(docs) for c in [*pod.get("initContainers", []), *pod["containers"]]]


def images(docs: list[dict]) -> list[str]:
    """Return the image of every container."""
    return [c["image"] for c in containers(docs)]


def secret_names(docs: list[dict]) -> set[str]:
    """Return the name of every Secret that a pod reads or mounts."""
    names = set()
    for pod in pod_specs(docs):
        names |= {ref["name"] for ref in pod.get("imagePullSecrets", [])}
        for volume in pod.get("volumes", []):
            if "secret" in volume:
                names.add(volume["secret"]["secretName"])
            names |= {s["secret"]["name"] for s in volume.get("projected", {}).get("sources", []) if "secret" in s}
    for container in containers(docs):
        names |= {s["secretRef"]["name"] for s in container.get("envFrom", []) if "secretRef" in s}
        refs = [e.get("valueFrom", {}) for e in container.get("env", [])]
        names |= {r["secretKeyRef"]["name"] for r in refs if "secretKeyRef" in r}
    return names


def server_containers(docs: list[dict]) -> list[dict]:
    """Return the migration, server and reindex containers."""
    found = [c for c in containers(docs) if c["name"] in SERVER_CONTAINERS]
    assert sorted(c["name"] for c in found) == sorted(SERVER_CONTAINERS)
    return found


def chart_secret_env(docs: list[dict]) -> dict[str, str]:
    """Decode the Secrets of the chart, without the double quotes that the chart encodes too."""
    return {
        key: base64.b64decode(value).decode().strip('"')
        for doc in docs
        if doc["kind"] == "Secret"
        for key, value in doc.get("data", {}).items()
    }


def test_charts_are_pinned() -> None:
    assert chart_pins() == {"openmetadata": "2.1.2", "openmetadata-search": "3.4.0"}


def test_charts_use_no_external_schema(tmp_path: Path) -> None:
    """The renders check the schemas, so a schema on another host would make them depend on that host."""
    for chart, version in pinned_charts():
        unpack_chart(CHARTS / f"{chart}-{version}.tgz", tmp_path)
    assert external_schemas(tmp_path) == set()


def test_justfile_pulls_the_pinned_charts() -> None:
    """`just openmetadata-charts` pulls the chart, version and repository that each HelmRelease names."""
    repositories = {
        doc["metadata"]["name"]: doc["spec"]["url"]
        for doc in yaml.safe_load_all((BASE / "helmrepository.yaml").read_text())
    }
    specs = [release(name)["spec"]["chart"]["spec"] for name in RELEASE_FILES]
    wanted = {(s["chart"], repositories[s["sourceRef"]["name"]], s["version"]) for s in specs}
    pulls = re.findall(r"helm pull (\S+) --repo (\S+) --version (\S+)", (REPO_ROOT / "Justfile").read_text())
    assert set(pulls) == wanted


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
@pytest.mark.parametrize(("name", "image"), [("openmetadata", SERVER), ("openmetadata-search", SEARCH)])
def test_every_image_has_the_digest(env: str, name: str, image: str) -> None:
    assert set(images(render_release(env, name))) == {image}


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_secret_refs_exist(env: str) -> None:
    """Every Secret that a pod of either chart reads comes from the chart or from an ExternalSecret."""
    outside = {}
    for name in RELEASE_FILES:
        docs = render_release(env, name)
        made = {d["metadata"]["name"] for d in docs if d["kind"] == "Secret"}
        outside[name] = secret_names(docs) - made
    assert outside == {"openmetadata": OUTSIDE_SECRETS, "openmetadata-search": set()}


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_server_mounts_ca_and_keys(env: str) -> None:
    """The server, the migration and the reindex job mount the CA and the own key pair."""
    for container in server_containers(render_release(env, "openmetadata")):
        mounts = {m["mountPath"]: m["name"] for m in container["volumeMounts"]}
        assert mounts == {"/pg-ca": "postgres-ca", "/jwt": "jwt"}


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_server_uses_own_keys(env: str) -> None:
    env = chart_secret_env(render_release(env, "openmetadata"))
    assert env["RSA_PUBLIC_KEY_FILE_PATH"] == "/jwt/public_key.der"
    assert env["RSA_PRIVATE_KEY_FILE_PATH"] == "/jwt/private_key.der"
    assert env["DB_PARAMS"] == "sslmode=verify-full&sslrootcert=/pg-ca/ca.crt"
    assert env["DB_HOST"] == FAKE_CHART_VALUES["postgres-host"]
    assert env["ELASTICSEARCH_HOST"] == "openmetadata-search"


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_fernet_key_from_secret(env: str) -> None:
    """Every server container reads the Fernet key and the database password from srdp-openmetadata."""
    for container in server_containers(render_release(env, "openmetadata")):
        refs = {e["name"]: e["valueFrom"]["secretKeyRef"] for e in container["env"] if "valueFrom" in e}
        assert refs["FERNET_KEY"] == {"name": "srdp-openmetadata", "key": "fernet-key"}
        assert refs["DB_USER_PASSWORD"] == {"name": "srdp-openmetadata", "key": "db-password"}


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_reindex_is_manual_and_forced(env: str) -> None:
    [job] = [d for d in render_release(env, "openmetadata") if d["kind"] == "CronJob"]
    assert job["spec"]["suspend"] is True
    [container] = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"]
    words = " ".join([*container.get("command", []), *container.get("args", [])]).split()
    assert "--force" in words


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_search_service_name(env: str) -> None:
    services = {d["metadata"]["name"] for d in render_release(env, "openmetadata-search") if d["kind"] == "Service"}
    assert "openmetadata-search" in services
    assert not any("opensearch-cluster-master" in name for name in services)


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_search_needs_no_privilege(env: str) -> None:
    """No search container is privileged or root, and the index needs no sysctl and has no security plugin."""
    docs = render_release(env, "openmetadata-search")
    for pod in pod_specs(docs):
        for container in [*pod.get("initContainers", []), *pod["containers"]]:
            security = {**pod.get("securityContext", {}), **container.get("securityContext", {})}
            assert not security.get("privileged", False), container["name"]
            assert security.get("runAsUser", 0) != 0, container["name"]
            assert security["allowPrivilegeEscalation"] is False, container["name"]
            assert security["seccompProfile"] == {"type": "RuntimeDefault"}, container["name"]
            assert security["capabilities"] == {"drop": ["ALL"]}, container["name"]
            assert security["runAsNonRoot"] is True, container["name"]
            assert security["runAsUser"] == 1000, container["name"]
        assert pod["securityContext"]["fsGroup"] == 1000
    [config] = [d["data"]["opensearch.yml"] for d in docs if "opensearch.yml" in d.get("data", {})]
    settings = yaml.safe_load(config)
    assert settings["node.store.allow_mmap"] is False
    assert settings["plugins.security.disabled"] is True


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_server_is_hardened(env: str) -> None:
    """Every server pod runs as 65532 without capabilities, escalation or token, and nobody can sign up."""
    docs = render_release(env, "openmetadata")
    for pod in pod_specs(docs):
        assert pod["automountServiceAccountToken"] is False
        for container in [*pod.get("initContainers", []), *pod["containers"]]:
            security = {**pod["securityContext"], **container["securityContext"]}
            assert security["runAsUser"] == 65532, container["name"]
            assert security["runAsNonRoot"] is True, container["name"]
            assert security["allowPrivilegeEscalation"] is False, container["name"]
            assert security["capabilities"] == {"drop": ["ALL"]}, container["name"]
    assert chart_secret_env(docs)["AUTHENTICATION_ENABLE_SELF_SIGNUP"] == "false"


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
@pytest.mark.parametrize(("name", "kind"), [("openmetadata", "Deployment"), ("openmetadata-search", "StatefulSet")])
def test_prefers_a_node_without_srdp(env: str, name: str, kind: str) -> None:
    """The big pod prefers, and does not require, a node without pods of the release srdp."""
    [workload] = [d for d in render_release(env, name) if d["kind"] == kind]
    anti_affinity = workload["spec"]["template"]["spec"]["affinity"]["podAntiAffinity"]
    assert anti_affinity["preferredDuringSchedulingIgnoredDuringExecution"] == [
        {
            "weight": 100,
            "podAffinityTerm": {
                "topologyKey": "kubernetes.io/hostname",
                "labelSelector": {"matchLabels": {"app.kubernetes.io/instance": "srdp"}},
            },
        }
    ]
    if kind == "StatefulSet":
        assert "requiredDuringSchedulingIgnoredDuringExecution" not in anti_affinity


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_server_avoids_the_search_node(env: str) -> None:
    """The server never runs on the node of the search index."""
    [workload] = [d for d in render_release(env, "openmetadata") if d["kind"] == "Deployment"]
    anti_affinity = workload["spec"]["template"]["spec"]["affinity"]["podAntiAffinity"]
    assert anti_affinity["requiredDuringSchedulingIgnoredDuringExecution"] == [
        {
            "topologyKey": "kubernetes.io/hostname",
            "labelSelector": {"matchLabels": {"app.kubernetes.io/instance": "openmetadata-search"}},
        }
    ]


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_server_update_needs_no_second_pod(env: str) -> None:
    """An update stops the old server pod before it starts the new one."""
    [workload] = [d for d in render_release(env, "openmetadata") if d["kind"] == "Deployment"]
    assert workload["spec"]["replicas"] == 1
    assert workload["spec"]["strategy"] == {
        "type": "RollingUpdate",
        "rollingUpdate": {"maxSurge": 0, "maxUnavailable": 1},
    }


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_reindex_job_shares_the_search_node(env: str) -> None:
    """The reindex job has no required rule and keeps the preferred rule against SRDP pods."""
    [job] = [d for d in render_release(env, "openmetadata") if d["kind"] == "CronJob"]
    anti_affinity = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]["affinity"]["podAntiAffinity"]
    assert set(anti_affinity) == {"preferredDuringSchedulingIgnoredDuringExecution"}


def test_releases_wait_in_order() -> None:
    """The server waits for the search index and for SRDP, which creates the database."""
    assert release("openmetadata")["spec"]["dependsOn"] == [
        {"name": "openmetadata-search", "namespace": "srdp"},
        {"name": "srdp", "namespace": "srdp"},
    ]
    for name in RELEASE_FILES:
        found = release(name)
        assert found["metadata"]["namespace"] == "srdp"
        assert found["spec"]["releaseName"] == found["metadata"]["name"] == name
        assert found["spec"]["timeout"] == "15m"
        assert found["spec"]["install"]["remediation"]["retries"] == 3


def built_docs(leaf: str) -> list[dict]:
    """Return every document of a leaf build."""
    return [d for d in yaml.safe_load_all(kustomize_build(ovhcloud(leaf))) if d]


def releases(leaf: str) -> set[str]:
    """Return the names of the HelmReleases that a leaf builds."""
    return {d["metadata"]["name"] for d in built_docs(leaf) if d["kind"] == "HelmRelease"}


def component_docs(env: str, kind: str) -> dict[str, dict]:
    """Return the OpenMetadata objects of a kind that a leaf builds, keyed by name."""
    found = {d["metadata"]["name"]: d for d in built_docs(f"{env}/apps") if d["kind"] == kind}
    return {name: doc for name, doc in found.items() if "openmetadata" in name}


def env_patch(env: str) -> dict:
    """Return the post-renderer patch of a leaf for the user code Deployments."""
    patches = [p for r in built_release(env)["spec"]["postRenderers"] for p in r["kustomize"]["patches"]]
    [patch] = [p for p in patches if "user-deployments" in p["target"]["name"]]
    return patch


def test_only_dev_has_openmetadata() -> None:
    """Dev builds both releases. Stage, prod and the pad B leaf build none."""
    assert OPENMETADATA_LEAVES == ("dev",)
    assert releases("dev/apps") >= {"openmetadata", "openmetadata-search"}
    for leaf in ("stage/apps", "prod/apps", "demo"):
        assert not releases(leaf) & {"openmetadata", "openmetadata-search"}


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_setup_adds_only_openmetadata(env: str) -> None:
    """Helm replaces a list, so the leaf repeats every row of values-padc.yaml."""
    layer = yaml.safe_load(PADC_VALUES.read_text())["setup"]
    setup = built_release(env)["spec"]["values"]["setup"]
    row = {"name": "openmetadata", "role": "openmetadata", "ducklake_catalog": False}
    assert setup["databases"] == [*layer["databases"], row]
    assert setup["extraPasswords"] == [
        *layer["extraPasswords"],
        {"role": "openmetadata", "secret": "srdp-openmetadata", "key": "db-password"},
    ]


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_env_patch_hits_code_location(env: str) -> None:
    """The post-renderer matches the Deployment of the code location hr, and no other."""
    patch = env_patch(env)
    assert re.fullmatch(patch["target"]["name"], "srdp-dagster-user-deployments-hr")
    assert not re.fullmatch(patch["target"]["name"], "srdp-dagster-user-deployments-hhs-hr")
    assert not re.fullmatch(patch["target"]["name"], "srdp-dagster-user-deployments-cbs-example")
    added = {op["value"]["name"]: op["value"] for op in yaml.safe_load(patch["patch"])}
    assert {k: v["value"] for k, v in added.items() if "value" in v} == {
        "OPENMETADATA_ENABLED": "true",
        "OPENMETADATA_URL": "http://openmetadata:8585",
        "OPENMETADATA_SENSOR_AUTOSTART": "false",
    }
    assert added["OPENMETADATA_ADMIN_PASSWORD"]["valueFrom"]["secretKeyRef"] == {
        "name": "srdp-openmetadata",
        "key": "admin-password",
    }
    assert {op["path"] for op in yaml.safe_load(patch["patch"])} == {"/spec/template/spec/containers/0/env/-"}


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_externalsecrets_cover_padc_scope(env: str) -> None:
    """One ExternalSecret reads srdp/<name> for each Secret with scope padc, and only the key pair is decoded."""
    entries = tomllib.loads(SECRETS_TOML.read_text())["secret"]
    docs = component_docs(env, "ExternalSecret")
    assert set(docs) == {s["secret"] for s in entries if s.get("scope") == "padc"} - DEV_MONITORING_SECRETS
    for name, doc in docs.items():
        extract = {"key": f"srdp/{name}"}
        if name == "srdp-openmetadata-jwt":
            extract["decodingStrategy"] = "Base64"
        assert doc["apiVersion"] == "external-secrets.io/v1"
        assert doc["metadata"]["namespace"] == "srdp"
        assert doc["spec"] == {
            "refreshInterval": "1h",
            "secretStoreRef": {"kind": "ClusterSecretStore", "name": "ovh-secret-manager"},
            "target": {"name": name},
            "dataFrom": [{"extract": extract}],
        }


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_routes_are_private(env: str) -> None:
    """Three Ingresses of the private class serve the ops host of the environment, with its wildcard certificate."""
    host = f"openmetadata.ops.{env}.{DOMAIN_ROOT}"
    ingresses = component_docs(env, "Ingress")
    assert set(ingresses) == {
        "openmetadata-ops-auth-ingress",
        "openmetadata-ops-api-ingress",
        "openmetadata-ops-ingress",
    }
    for ingress in ingresses.values():
        assert ingress["spec"]["ingressClassName"] == PRIVATE_CLASS
        assert ingress["spec"]["tls"] == [{"hosts": [host]}]
        assert [rule["host"] for rule in ingress["spec"]["rules"]] == [host]
        annotations = ingress["metadata"]["annotations"]
        assert annotations["traefik.ingress.kubernetes.io/router.entrypoints"] == "websecure"
        assert annotations["traefik.ingress.kubernetes.io/router.tls.certresolver"] == "le-dns"
        wildcard = annotations["traefik.ingress.kubernetes.io/router.tls.domains.0.main"]
        assert wildcard == f"*.ops.{env}.{DOMAIN_ROOT}"
    assert "example.invalid" not in kustomize_build(ovhcloud(f"{env}/apps"))


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_route_middlewares(env: str) -> None:
    """The callback has no login, the API gets no error page and the UI gets both middlewares."""
    routes = {}
    for ingress in component_docs(env, "Ingress").values():
        [rule] = ingress["spec"]["rules"]
        [path] = rule["http"]["paths"]
        service = path["backend"]["service"]
        routes[path["path"]] = (
            f"{service['name']}:{service['port']['number']}",
            ingress["metadata"]["annotations"].get("traefik.ingress.kubernetes.io/router.middlewares"),
            ingress["metadata"].get("labels", {}).get("srdp-oauth2-callback"),
        )
    assert routes == {
        "/oauth2": ("srdp-oauth2-proxy:80", None, "true"),
        "/api": ("openmetadata:8585", "srdp-oauth-auth@kubernetescrd", None),
        "/": ("openmetadata:8585", "srdp-oauth-errors@kubernetescrd,srdp-oauth-auth@kubernetescrd", None),
    }


def pod_labels(docs: list[dict]) -> list[dict[str, str]]:
    """Return the labels of every pod template in the render."""
    templates = []
    for doc in docs:
        if doc["kind"] == "CronJob":
            templates.append(doc["spec"]["jobTemplate"]["spec"]["template"])
        elif "template" in doc.get("spec", {}):
            templates.append(doc["spec"]["template"])
    return [template["metadata"]["labels"] for template in templates]


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_policies_select_rendered_pods(env: str) -> None:
    """Each policy restricts ingress of pods that the charts render, so no policy selects nothing."""
    rendered = [labels for name in RELEASE_FILES for labels in pod_labels(render_release(env, name))]
    policies = component_docs(env, "NetworkPolicy")
    assert policies
    for name, policy in policies.items():
        selector = policy["spec"]["podSelector"]
        assert set(selector) == {"matchLabels"}, name
        assert selector["matchLabels"], name
        assert any(selector["matchLabels"].items() <= labels.items() for labels in rendered), name
        assert policy["spec"]["policyTypes"] == ["Ingress"], name


@pytest.mark.parametrize("env", OPENMETADATA_LEAVES)
def test_policy_sources(env: str) -> None:
    """Only OpenMetadata pods reach the index, and only Traefik and the hr code location reach the server."""
    policies = component_docs(env, "NetworkPolicy").values()
    by_app = {p["spec"]["podSelector"]["matchLabels"]["app.kubernetes.io/name"]: p["spec"] for p in policies}
    assert len(by_app) == len(policies)
    assert by_app["opensearch"]["ingress"] == [
        {
            "from": [{"podSelector": {"matchLabels": {"app.kubernetes.io/name": "openmetadata"}}}],
            "ports": [{"protocol": "TCP", "port": 9200}],
        }
    ]
    assert by_app["openmetadata"]["ingress"] == [
        {
            "from": [
                {
                    "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "traefik-private"}},
                    "podSelector": {"matchLabels": {"app.kubernetes.io/name": "traefik"}},
                },
                {
                    "podSelector": {
                        "matchLabels": {"component": "user-deployments"},
                        "matchExpressions": [{"key": "deployment", "operator": "In", "values": ["hr"]}],
                    }
                },
            ],
            "ports": [{"protocol": "TCP", "port": 8585}],
        }
    ]
