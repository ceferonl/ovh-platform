# SPDX-License-Identifier: MPL-2.0
"""Check the operator monitoring in deploy/gitops: the shared base, the dev component and the integration-dev leaf."""

import base64
import ipaddress
import os
import shutil
import subprocess
from functools import cache
from pathlib import Path
from unittest.mock import ANY

import pytest
import yaml
from tests.deploy.chart_schemas import helm_template
from tests.deploy.test_chart import Manifest, containers, find, pod_specs
from tests.deploy.test_compose import COMPOSE_FILE
from tests.deploy.test_gitops import (
    GITOPS,
    PRIVATE_CLASS,
    SUBSTITUTION,
    built_documents,
    flux_substitute,
    kustomize_build,
    render_private_traefik,
    render_release,
    selects,
)
from tests.deploy.test_gitops_openmetadata import post_render

MONITORING_BASE = GITOPS / "monitoring/base"
WORKLOADS = [("Deployment", "monitoring-agent"), ("DaemonSet", "node-exporter")]
DEV_APPS = GITOPS / "clusters/ovhcloud/dev/apps"
INTEGRATION_LEAF = GITOPS / "clusters/ovhcloud/integration-dev"
INTEGRATION_MONITORING = INTEGRATION_LEAF / "monitoring"
ALERT_TESTS = Path(__file__).parent / "alerts" / "gateway-certificates.test.yml"
COMPOSE_SCRAPE = GITOPS.parents[1] / "config/prometheus/scrape.d/integration.yml"
METRICS_TARGETS = {
    "gravitee-gateway": ("gravitee-gateway-metrics", 18082),
    "uc3-camel": ("uc3-metrics", 9876),
}


def write_kustomization(folder: Path, content: Manifest) -> None:
    """Write a kustomization.yaml into a folder."""
    (folder / "kustomization.yaml").write_text(yaml.safe_dump(content))


def relative(target: Path, folder: Path) -> str:
    """Return the path of a target relative to a folder, because kustomize takes no absolute path."""
    return str(target.relative_to(folder.resolve(), walk_up=True))


@cache
def base_text() -> str:
    """Return the kustomize build of the base."""
    return kustomize_build(MONITORING_BASE)


def base() -> list[Manifest]:
    """Return every document of the base."""
    return list(yaml.safe_load_all(base_text()))


def scrape_jobs() -> list[Manifest]:
    """Return the scrape jobs in cluster.yml of the ConfigMap that the agent mounts."""
    [config_map] = [d for d in base() if d["kind"] == "ConfigMap"]
    assert config_map["metadata"]["name"].startswith("monitoring-agent-scrape")
    return yaml.safe_load(config_map["data"]["cluster.yml"])["scrape_configs"]


def pod_spec(kind: str, name: str) -> Manifest:
    """Return the pod spec of a workload in the base."""
    return find(base(), kind, name)["spec"]["template"]["spec"]


def images(docs: list[Manifest]) -> set[str]:
    """Return the image of every container in the workloads."""
    specs = [d["spec"]["template"]["spec"] for d in docs if d["kind"] in {"Deployment", "DaemonSet"}]
    return {c["image"] for spec in specs for c in containers(spec)}


def compose_image(service: str) -> str:
    """Return the image of a service in docker-compose.yml."""
    return yaml.safe_load(COMPOSE_FILE.read_text())["services"][service]["image"]


def config_sources(spec: Manifest) -> dict[str, str]:
    """Map each path below /etc/prometheus to the ConfigMap that the agent mounts there."""
    [container] = spec["containers"]
    [mount] = [m for m in container["volumeMounts"] if m["mountPath"] == "/etc/prometheus"]
    assert mount["readOnly"] is True
    [volume] = [v for v in spec["volumes"] if v["name"] == mount["name"]]
    maps = [s["configMap"] for s in volume["projected"]["sources"] if "configMap" in s]
    return {item["path"]: m["name"] for m in maps for item in m["items"]}


def test_agent_cluster_role_is_read_only() -> None:
    """The agent finds nodes and pods and reads kubelet metrics, without nodes/proxy or Secrets."""
    rules = find(base(), "ClusterRole", "monitoring-agent")["rules"]
    assert rules == [
        {"apiGroups": [""], "resources": ["nodes", "pods"], "verbs": ["get", "list", "watch"]},
        {"apiGroups": [""], "resources": ["nodes/metrics"], "verbs": ["get"]},
    ]


def test_agent_role_is_bound_to_its_account() -> None:
    """The ClusterRoleBinding gives the role only to the ServiceAccount that the agent runs as."""
    binding = find(base(), "ClusterRoleBinding", "monitoring-agent")
    assert binding["roleRef"]["name"] == "monitoring-agent"
    assert binding["subjects"] == [{"kind": "ServiceAccount", "name": "monitoring-agent", "namespace": "monitoring"}]
    assert find(base(), "ServiceAccount", "monitoring-agent")["metadata"]["namespace"] == "monitoring"
    assert pod_spec("Deployment", "monitoring-agent")["serviceAccountName"] == "monitoring-agent"


def test_agent_scrapes_nodes_and_kubelets() -> None:
    """The jobs cover the agent itself, node-exporter, the kubelet and cAdvisor, and only the last two skip the TLS check."""
    jobs = {j["job_name"]: j for j in scrape_jobs()}
    assert set(jobs) == {"monitoring-agent", "node", "kubelet", "cadvisor"}
    skipping = {n for n, j in jobs.items() if j.get("tls_config", {}).get("insecure_skip_verify")}
    assert skipping == {"kubelet", "cadvisor"}
    assert jobs["cadvisor"]["metrics_path"] == "/metrics/cadvisor"
    for name in ("kubelet", "cadvisor"):
        assert jobs[name]["scheme"] == "https"
        assert jobs[name]["tls_config"] == {"insecure_skip_verify": True}
        assert jobs[name]["metric_relabel_configs"][0]["action"] == "keep"


def test_agent_scrapes_every_30_seconds() -> None:
    """Each job sets its own interval, so a leaf cannot forget it."""
    assert {j["scrape_interval"] for j in scrape_jobs()} == {"30s"}


def test_node_job_names_the_node() -> None:
    """The node job keeps port 9100 of the node-exporter pods and sets instance to the node name."""
    [job] = [j for j in scrape_jobs() if j["job_name"] == "node"]
    assert job["kubernetes_sd_configs"] == [{"role": "pod", "namespaces": {"names": ["monitoring"]}}]
    keep, instance = job["relabel_configs"]
    assert keep == {
        "source_labels": ["__meta_kubernetes_pod_label_app", "__meta_kubernetes_pod_container_port_number"],
        "regex": "node-exporter;9100",
        "action": "keep",
    }
    assert instance == {"source_labels": ["__meta_kubernetes_pod_node_name"], "target_label": "instance"}
    daemonset = find(base(), "DaemonSet", "node-exporter")["spec"]["template"]
    assert daemonset["metadata"]["labels"] == {"app": "node-exporter"}
    assert [p["containerPort"] for p in daemonset["spec"]["containers"][0]["ports"]] == [9100]


def test_base_has_no_flux_variable() -> None:
    """Flux substitution on integration-dev finds nothing to replace in the base."""
    assert "${" not in base_text()


def test_agent_runs_in_agent_mode() -> None:
    """The agent keeps only a write-ahead log and no TSDB."""
    spec = pod_spec("Deployment", "monitoring-agent")
    [container] = spec["containers"]
    assert "--agent" in container["args"]
    assert not [a for a in container["args"] if a.startswith("--storage.tsdb")]
    assert container["resources"] == {"requests": {"cpu": "25m", "memory": "96Mi"}, "limits": {"memory": "192Mi"}}
    [wal] = [a.split("=")[1] for a in container["args"] if a.startswith("--storage.agent.path=")]
    [mount] = [m for m in container["volumeMounts"] if m["mountPath"] == wal]
    assert {"name": mount["name"], "emptyDir": {}} in spec["volumes"]


def test_agent_config_comes_from_the_leaf(tmp_path: Path) -> None:
    """A leaf generates monitoring-agent-config, and kustomize puts the hashed name in the Deployment."""
    assert config_sources(pod_spec("Deployment", "monitoring-agent"))["prometheus.yml"] == "monitoring-agent-config"
    (tmp_path / "prometheus.yml").write_text("global: {}\n")
    leaf = {
        "resources": [relative(MONITORING_BASE, tmp_path)],
        "configMapGenerator": [
            {"name": "monitoring-agent-config", "namespace": "monitoring", "files": ["prometheus.yml"]}
        ],
    }
    write_kustomization(tmp_path, leaf)
    docs = list(yaml.safe_load_all(kustomize_build(tmp_path)))
    spec = find(docs, "Deployment", "monitoring-agent")["spec"]["template"]["spec"]
    generated = {k: d["metadata"]["name"] for d in docs if d["kind"] == "ConfigMap" for k in d["data"]}
    assert generated["prometheus.yml"].startswith("monitoring-agent-config-")
    assert config_sources(spec) == {
        "prometheus.yml": generated["prometheus.yml"],
        "scrape.d/cluster.yml": generated["cluster.yml"],
    }


def test_node_exporter_runs_on_every_node() -> None:
    """node-exporter tolerates every taint and mounts the host root read-only."""
    spec = pod_spec("DaemonSet", "node-exporter")
    assert spec["tolerations"] == [{"operator": "Exists"}]
    [container] = spec["containers"]
    assert container["args"] == ["--path.rootfs=/host"]
    [mount] = [m for m in container["volumeMounts"] if m["mountPath"] == "/host"]
    assert mount["readOnly"] is True
    assert mount["mountPropagation"] == "HostToContainer"
    assert {"name": mount["name"], "hostPath": {"path": "/"}} in spec["volumes"]
    assert container["resources"] == {"requests": {"cpu": "10m", "memory": "24Mi"}, "limits": {"memory": "64Mi"}}


def test_monitoring_namespace_allows_host_path() -> None:
    """Pod Security admits the hostPath volume of node-exporter, which only the privileged level does."""
    labels = find(base(), "Namespace", "monitoring")["metadata"]["labels"]
    assert labels == {"pod-security.kubernetes.io/enforce": "privileged"}


def test_monitoring_images_equal_compose() -> None:
    """Both images have the tag and the digest of docker-compose.yml."""
    assert images(base()) == {compose_image("prometheus"), compose_image("node-exporter")}


@pytest.mark.parametrize(("kind", "name"), WORKLOADS)
def test_monitoring_base_runs_hardened(kind: str, name: str) -> None:
    """Both workloads run without root, capabilities or a writable root, and pull with dhi-pull."""
    spec = pod_spec(kind, name)
    assert spec["imagePullSecrets"] == [{"name": "dhi-pull"}]
    assert spec["securityContext"]["runAsNonRoot"] is True
    assert spec["automountServiceAccountToken"] is (name == "monitoring-agent")
    for container in spec["containers"]:
        assert container["securityContext"] == {
            "allowPrivilegeEscalation": False,
            "readOnlyRootFilesystem": True,
            "capabilities": {"drop": ["ALL"]},
        }


def dev_apps() -> list[Manifest]:
    """Return every document of the dev apps."""
    return list(yaml.safe_load_all(kustomize_build(DEV_APPS)))


def clients(policy: Manifest) -> set[tuple[str, str]]:
    """Return the namespace and the pod label value of each source in a NetworkPolicy spec."""
    assert policy["policyTypes"] == ["Ingress"]
    found = set()
    for source in [s for rule in policy["ingress"] for s in rule["from"]]:
        [namespace] = source["namespaceSelector"]["matchLabels"].values()
        [label] = source["podSelector"]["matchLabels"].values()
        found.add((namespace, label))
    return found


def agent_config(docs: list[Manifest]) -> Manifest:
    """Return the prometheus.yml that a leaf generates for the agent."""
    [config_map] = [
        d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"].startswith("monitoring-agent-config-")
    ]
    assert config_map["metadata"]["namespace"] == "monitoring"
    return yaml.safe_load(config_map["data"]["prometheus.yml"])


def external_secret(docs: list[Manifest], namespace: str, name: str) -> Manifest:
    """Return the spec of the ExternalSecret with this namespace and name."""
    [found] = [
        d for d in docs if d["kind"] == "ExternalSecret" and d["metadata"] == {"name": name, "namespace": namespace}
    ]
    return found["spec"]


def render_template(template: str, properties: dict[str, str], folder: Path) -> Manifest:
    """Return the JSON that a target template of External Secrets gives for the properties in the store.

    Helm renders it, because both use Go templates with the sprig functions.
    """
    (folder / "templates").mkdir()
    (folder / "Chart.yaml").write_text(yaml.safe_dump({"apiVersion": "v2", "name": "secret", "version": "0.0.0"}))
    (folder / "values.yaml").write_text(yaml.safe_dump(properties))
    (folder / "templates/secret.yaml").write_text("{{ with .Values }}" + template + "{{ end }}")
    return yaml.safe_load(helm_template(str(folder)))


def assert_dhi_login(template: Manifest, folder: Path) -> None:
    """Check that a target template gives a login for dhi.io only, also when both values hold JSON characters."""
    assert (template["engineVersion"], template["type"]) == ("v2", "kubernetes.io/dockerconfigjson")
    [(key, text)] = template["data"].items()
    assert key == ".dockerconfigjson"
    user, token = 'example"user', 'example"to\\ken'
    chart = folder / "chart"
    chart.mkdir()
    config = render_template(text, {"username": user, "token": token}, chart)
    auth = base64.b64encode(f"{user}:{token}".encode()).decode()
    assert config == {"auths": {"dhi.io": {"username": user, "password": token, "auth": auth}}}


def test_dev_leaf_lists_monitoring() -> None:
    """The built dev leaf has the namespace monitoring."""
    docs = yaml.safe_load_all(kustomize_build(DEV_APPS))
    assert "monitoring" in {d["metadata"]["name"] for d in docs if d and d["kind"] == "Namespace"}


def test_dev_component_turns_monitoring_on() -> None:
    """The component adds its values to the release srdp and keeps those of the leaf."""
    values = find(dev_apps(), "HelmRelease", "srdp")["spec"]["values"]
    assert values["monitoring"] == {
        "enabled": True,
        "retention": "7d",
        "prometheus": {"remoteWriteReceiver": True, "alertGroups": ANY},
        "alloy": {"resources": {"limits": {"memory": "256Mi"}}},
        "grafana": {"resources": {"limits": {"memory": "512Mi"}}},
        "postgresExporter": {"enabled": True, "pgMonitor": False},
    }
    assert [group["name"] for group in values["monitoring"]["prometheus"]["alertGroups"]] == ["gateway-certificates"]
    assert values["global"]["imagePullSecrets"] == [{"name": "dhi-pull"}]
    assert values["global"]["domain"] == "dev.hhs.demo-platform.eu"


def test_gateway_certificate_alerts(tmp_path: Path) -> None:
    """The rules of dev warn for each certificate of the gateway entry that expires within 30 days."""
    promtool = shutil.which("promtool")
    if promtool is None:
        if os.environ.get("CI"):
            pytest.fail("promtool is not on PATH, CI must install it")
        pytest.skip("promtool is not on PATH")
    values = find(dev_apps(), "HelmRelease", "srdp")["spec"]["values"]
    groups = values["monitoring"]["prometheus"]["alertGroups"]
    (tmp_path / "alerts.yml").write_text(yaml.safe_dump({"groups": groups}))
    shutil.copy(ALERT_TESTS, tmp_path)
    for args in (["check", "rules", "alerts.yml"], ["test", "rules", ALERT_TESTS.name]):
        result = subprocess.run([promtool, *args], cwd=tmp_path, capture_output=True, text=True, check=False)  # noqa: S603
        assert result.returncode == 0, result.stdout + result.stderr


def test_dev_component_renders_with_chart(tmp_path: Path) -> None:
    """The chart renders the monitoring with these values, and every pod with a dhi.io image pulls with dhi-pull."""
    chart = render_release(find(dev_apps(), "HelmRelease", "srdp"), tmp_path)
    specs = dict(pod_specs(chart))
    assert {name for name in specs if name.startswith("monitoring-")} == {
        "monitoring-prometheus",
        "monitoring-loki",
        "monitoring-alloy",
        "monitoring-grafana",
        "monitoring-postgres-exporter",
    }
    hardened = [s for s in specs.values() if any(c["image"].startswith("dhi.io/") for c in containers(s))]
    assert hardened
    assert all({"name": "dhi-pull"} in s["imagePullSecrets"] for s in hardened)


def test_dev_monitoring_prefers_another_node(tmp_path: Path) -> None:
    """After the postRenderers, only the four monitoring Deployments prefer a node without the search index."""
    release = find(dev_apps(), "HelmRelease", "srdp")
    patches = [p for r in release["spec"]["postRenderers"] for p in r["kustomize"]["patches"]]
    assert {"srdp-traefik", "srdp-dagster-user-deployments-hr"} <= {p["target"]["name"] for p in patches}
    rendered = yaml.safe_dump_all(render_release(release, tmp_path))
    specs = dict(pod_specs([d for d in yaml.safe_load_all(post_render(rendered, patches)) if d]))
    rule = {
        "weight": 100,
        "podAffinityTerm": {
            "topologyKey": "kubernetes.io/hostname",
            "labelSelector": {"matchLabels": {"app.kubernetes.io/instance": "openmetadata-search"}},
        },
    }
    expected = {"podAntiAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [rule]}}
    monitoring = {f"monitoring-{part}" for part in ("prometheus", "loki", "alloy", "grafana")}
    assert {name: specs[name].get("affinity") for name in monitoring} == dict.fromkeys(monitoring, expected)
    assert not [n for n, s in specs.items() if n not in monitoring and "openmetadata-search" in str(s.get("affinity"))]


def test_dev_monitoring_memory_limits(tmp_path: Path) -> None:
    """Alloy and Grafana get the dev memory limit and keep the requests and the CPU limit of the chart."""
    specs = dict(pod_specs(render_release(find(dev_apps(), "HelmRelease", "srdp"), tmp_path)))
    for name, request, limit in (("alloy", "96Mi", "256Mi"), ("grafana", "320Mi", "512Mi")):
        [container] = specs[f"monitoring-{name}"]["containers"]
        assert container["resources"] == {
            "requests": {"cpu": "20m", "memory": request},
            "limits": {"cpu": "500m", "memory": limit},
        }


def test_dev_removes_finished_runs_after_an_hour(tmp_path: Path) -> None:
    """Dagster on dev gives its run Jobs a TTL of one hour and keeps the hardening of the chart."""
    chart = render_release(find(dev_apps(), "HelmRelease", "srdp"), tmp_path)
    instance = yaml.safe_load(find(chart, "ConfigMap", "srdp-dagster-instance")["data"]["dagster.yaml"])
    run_config = instance["run_launcher"]["config"]["run_k8s_config"]
    assert run_config["job_spec_config"] == {"ttlSecondsAfterFinished": 3600}
    assert run_config["pod_spec_config"]["securityContext"]["runAsNonRoot"] is True
    assert run_config["container_config"]["securityContext"]["readOnlyRootFilesystem"] is True


def test_dev_write_route_is_exact_and_private() -> None:
    """Only the private Traefik serves remote write, on one exact path behind basic auth."""
    docs = dev_apps()
    ingress = find(docs, "Ingress", "monitoring-write-ingress")
    assert ingress["metadata"]["namespace"] == "srdp"
    assert ingress["spec"]["ingressClassName"] == PRIVATE_CLASS
    [rule] = ingress["spec"]["rules"]
    assert rule["host"] == "metrics.ops.dev.hhs.demo-platform.eu"
    assert ingress["spec"]["tls"] == [{"hosts": [rule["host"]]}]
    [path] = rule["http"]["paths"]
    assert (path["path"], path["pathType"]) == ("/api/v1/write", "Exact")
    assert path["backend"]["service"] == {"name": "monitoring-prometheus", "port": {"number": 9090}}
    assert ingress["metadata"]["annotations"] == {
        "traefik.ingress.kubernetes.io/router.middlewares": "srdp-monitoring-write-auth@kubernetescrd",
        "traefik.ingress.kubernetes.io/router.entrypoints": "websecure",
        "traefik.ingress.kubernetes.io/router.tls.certresolver": "le-dns",
        "traefik.ingress.kubernetes.io/router.tls.domains.0.main": "*.ops.dev.hhs.demo-platform.eu",
    }
    assert not [d for d in docs if d["apiVersion"].startswith("traefik.io/")]


def test_dev_write_middleware_survives_helm(tmp_path: Path) -> None:
    """The private Traefik release makes the basic auth Middleware in srdp and keeps its own NetworkPolicy."""
    release = find(dev_apps(), "HelmRelease", "srdp-traefik-private")
    extra = release["spec"]["values"]["extraObjects"]
    assert [o["metadata"]["name"] for o in extra if o["kind"] == "NetworkPolicy"] == ["srdp-traefik-private-ingress"]
    [middleware] = [o for o in extra if o["kind"] == "Middleware"]
    assert middleware["metadata"] == {"name": "monitoring-write-auth", "namespace": "srdp"}
    assert middleware["spec"] == {"basicAuth": {"secret": "srdp-monitoring-write", "removeHeader": True}}
    rendered = render_private_traefik(tmp_path, release)
    assert find(rendered, "Middleware", "monitoring-write-auth") == middleware
    [role] = [m for m in rendered if m["kind"] == "ClusterRole"]
    [secrets] = [r for r in role["rules"] if "secrets" in r["resources"]]
    assert "resourceNames" not in secrets
    assert "get" in secrets["verbs"]


def test_dev_metrics_policies() -> None:
    """Prometheus and Loki take traffic only from their own clients."""
    docs = dev_apps()
    prometheus = find(docs, "NetworkPolicy", "monitoring-prometheus")
    loki = find(docs, "NetworkPolicy", "monitoring-loki")
    assert prometheus["metadata"]["namespace"] == loki["metadata"]["namespace"] == "srdp"
    assert clients(prometheus["spec"]) == {
        ("srdp", "monitoring-grafana"),
        ("monitoring", "monitoring-agent"),
        ("traefik-private", "traefik"),
    }
    assert clients(loki["spec"]) == {("srdp", "monitoring-grafana"), ("srdp", "monitoring-alloy")}


def test_dev_policies_match_real_pods(tmp_path: Path) -> None:
    """Each selector picks exactly the pods that it names, by the labels of the rendered workloads."""
    docs = dev_apps()
    workloads = {
        "srdp": render_release(find(docs, "HelmRelease", "srdp"), tmp_path),
        "traefik-private": render_private_traefik(tmp_path, find(docs, "HelmRelease", "srdp-traefik-private")),
        "monitoring": [d for d in docs if d["metadata"].get("namespace") == "monitoring"],
    }

    def picked(namespace: str, selector: Manifest) -> list[str]:
        return [
            d["metadata"]["name"]
            for d in workloads[namespace]
            if d["kind"] in {"Deployment", "DaemonSet", "StatefulSet", "Job"}
            and selects(selector, d["spec"]["template"].get("metadata", {}).get("labels", {}))
        ]

    pods = {"traefik": "srdp-traefik-private"}
    for name in ("monitoring-prometheus", "monitoring-loki"):
        policy = find(docs, "NetworkPolicy", name)["spec"]
        assert picked("srdp", policy["podSelector"]) == [name]
        for source in [s for rule in policy["ingress"] for s in rule["from"]]:
            assert set(source["namespaceSelector"]["matchLabels"]) == {"kubernetes.io/metadata.name"}
            [namespace] = source["namespaceSelector"]["matchLabels"].values()
            [label] = source["podSelector"]["matchLabels"].values()
            assert picked(namespace, source["podSelector"]) == [pods.get(label, label)]


def test_dev_component_secrets() -> None:
    """Every monitoring credential comes from the store, and no document is a Secret."""
    docs = dev_apps()
    keys = {
        ("srdp", "srdp-postgres-monitoring"): "srdp/srdp-postgres-monitoring",
        ("srdp", "srdp-monitoring-write"): "srdp/srdp-monitoring-write",
        ("srdp", "dhi-pull"): "srdp/srdp-dhi-pull",
        ("monitoring", "dhi-pull"): "srdp/srdp-dhi-pull",
    }
    for (namespace, name), key in keys.items():
        spec = external_secret(docs, namespace, name)
        assert spec["secretStoreRef"] == {"kind": "ClusterSecretStore", "name": "ovh-secret-manager"}
        assert spec["target"]["name"] == name
        assert spec["dataFrom"] == [{"extract": {"key": key}}]
    assert not [d for d in docs if d["kind"] == "Secret"]


def test_dev_write_secret_is_basic_auth() -> None:
    """Traefik reads the user integration and the password from a Secret of the basic-auth type."""
    template = external_secret(dev_apps(), "srdp", "srdp-monitoring-write")["target"]["template"]
    assert template == {
        "engineVersion": "v2",
        "type": "kubernetes.io/basic-auth",
        "data": {"username": "integration", "password": "{{ .password }}"},
    }


@pytest.mark.parametrize("namespace", ["srdp", "monitoring"])
def test_dev_pull_secret_is_only_for_dhi(namespace: str, tmp_path: Path) -> None:
    """The kubelet gets a login for dhi.io and for no other registry."""
    template = external_secret(dev_apps(), namespace, "dhi-pull")["target"]["template"]
    assert_dhi_login(template, tmp_path)


def test_dev_agent_writes_in_cluster() -> None:
    """The agent reads the scrape jobs of the base and writes to the Prometheus of the same cluster."""
    docs = dev_apps()
    config = agent_config(docs)
    assert config["global"]["external_labels"] == {"cluster": "dev"}
    assert config["scrape_config_files"] == ["/etc/prometheus/scrape.d/*.yml"]
    assert [w["url"] for w in config["remote_write"]] == ["http://monitoring-prometheus.srdp.svc:9090/api/v1/write"]
    sources = config_sources(find(docs, "Deployment", "monitoring-agent")["spec"]["template"]["spec"])
    assert sources["prometheus.yml"].startswith("monitoring-agent-config-")


def integration_egress() -> list[Manifest]:
    """Return the egress rules of the agent on integration-dev."""
    policy = find(built_documents(INTEGRATION_MONITORING), "CiliumNetworkPolicy", "monitoring-agent")
    return policy["spec"]["egress"]


def test_integration_agent_writes_through_ops_lb() -> None:
    """The agent pushes over TLS with basic auth, and hostAliases points the host at the load balancer."""
    docs = built_documents(INTEGRATION_MONITORING)
    config = agent_config(docs)
    assert config["global"]["external_labels"] == {"cluster": "integration-dev"}
    assert config["scrape_config_files"] == ["/etc/prometheus/scrape.d/*.yml"]
    [write] = config["remote_write"]
    assert write["url"] == "https://metrics.ops.dev.hhs.demo-platform.eu/api/v1/write"
    assert write["basic_auth"] == {"username": "integration", "password_file": "/etc/prometheus/write/password"}
    assert "tls_config" not in write
    spec = find(docs, "Deployment", "monitoring-agent")["spec"]["template"]["spec"]
    assert spec["hostAliases"] == [{"ip": "${OPS_LB_IP}", "hostnames": ["metrics.ops.dev.hhs.demo-platform.eu"]}]


def test_integration_agent_mounts_password() -> None:
    """The write password joins the config volume, next to both ConfigMaps of the agent."""
    spec = find(built_documents(INTEGRATION_MONITORING), "Deployment", "monitoring-agent")["spec"]["template"]["spec"]
    assert set(config_sources(spec)) == {"prometheus.yml", "scrape.d/cluster.yml"}
    [config] = [v for v in spec["volumes"] if v["name"] == "config"]
    secrets = [s["secret"] for s in config["projected"]["sources"] if "secret" in s]
    assert secrets == [
        {"name": "monitoring-write", "items": [{"key": "password", "path": "write/password"}]},
        {"name": "gravitee-node", "items": [{"key": "node-password", "path": "gravitee/node-password"}]},
    ]


def test_integration_monitoring_secrets(tmp_path: Path) -> None:
    """Every credential comes from the integration domain, and no document is a Secret."""
    docs = built_documents(INTEGRATION_MONITORING)
    expected = {
        "dhi-pull": {
            ("username", "integration/dhi-pull", "username"),
            ("token", "integration/dhi-pull", "token"),
        },
        "monitoring-write": {("password", "integration/monitoring-write", "password")},
        "gravitee-node": {("node-password", "integration/srdp-gravitee", "node-password")},
    }
    assert {d["metadata"]["name"] for d in docs if d["kind"] == "ExternalSecret"} == set(expected)
    for name, pairs in expected.items():
        spec = external_secret(docs, "monitoring", name)
        assert spec["secretStoreRef"] == {"kind": "ClusterSecretStore", "name": "ovh-secret-manager"}
        assert spec["target"]["name"] == name
        assert {(i["secretKey"], i["remoteRef"]["key"], i["remoteRef"]["property"]) for i in spec["data"]} == pairs
    assert not [d for d in docs if d["kind"] == "Secret"]
    assert_dhi_login(external_secret(docs, "monitoring", "dhi-pull")["target"]["template"], tmp_path)


def test_integration_scrape_jobs_match_compose() -> None:
    """Both jobs have the name, path and user of Compose, and find their pods through DNS."""
    compose = {j["job_name"]: j for j in yaml.safe_load(COMPOSE_SCRAPE.read_text())["scrape_configs"]}
    config = agent_config(built_documents(INTEGRATION_MONITORING))
    jobs = {j["job_name"]: j for j in config["scrape_configs"]}
    # Compose has no edge proxy.
    assert set(jobs) - {"gateway-edge"} == set(compose) == set(METRICS_TARGETS)
    for name, (service, port) in METRICS_TARGETS.items():
        assert jobs[name]["metrics_path"] == compose[name]["metrics_path"]
        user = compose[name].get("basic_auth", {}).get("username")
        assert jobs[name].get("basic_auth", {}).get("username") == user
        assert "static_configs" not in jobs[name]
        assert jobs[name]["scrape_interval"] == "30s"
        host = f"{service}.integration.svc.cluster.local"
        assert jobs[name]["dns_sd_configs"] == [{"names": [host], "type": "A", "port": port}]
    assert jobs["gravitee-gateway"]["basic_auth"]["password_file"] == "/etc/prometheus/gravitee/node-password"  # noqa: S105


def test_integration_scrapes_gateway_edge() -> None:
    """The agent finds each edge pod through the headless Service and scrapes it without a login."""
    docs = built_documents(INTEGRATION_MONITORING)
    [job] = [j for j in agent_config(docs)["scrape_configs"] if j["job_name"] == "gateway-edge"]
    assert job["scrape_interval"] == "30s"
    assert "basic_auth" not in job
    host = "gateway-edge-metrics.gateway-edge.svc.cluster.local"
    assert job["dns_sd_configs"] == [{"names": [host], "type": "A", "port": 9100}]
    service = find(docs, "Service", "gateway-edge-metrics")
    assert service["metadata"]["namespace"] == "gateway-edge"
    assert service["spec"]["clusterIP"] == "None"
    assert service["spec"]["ports"] == [{"port": 9100}]


def test_integration_metrics_services() -> None:
    """Both Services are headless in integration, and each picks its own pods on the port of its job."""
    docs = built_documents(INTEGRATION_MONITORING)
    gateway = {
        "app.kubernetes.io/name": "apim",
        "app.kubernetes.io/instance": "gravitee",
        "app.kubernetes.io/component": "gateway",
    }
    selectors = {"gravitee-gateway-metrics": gateway, "uc3-metrics": {"app": "uc3"}}
    for service, port in METRICS_TARGETS.values():
        found = find(docs, "Service", service)
        assert found["metadata"]["namespace"] == "integration"
        assert found["spec"] == {"clusterIP": "None", "selector": selectors[service], "ports": [{"port": port}]}


def test_integration_monitoring_one_variable() -> None:
    """Flux substitutes only OPS_LB_IP, so it empties no other text of the leaf."""
    text = kustomize_build(INTEGRATION_MONITORING)
    assert {m.group(0) for m in SUBSTITUTION.finditer(text)} == {"${OPS_LB_IP}"}
    assert text.count("${") == text.count("${OPS_LB_IP}")


def test_integration_monitoring_fails_closed() -> None:
    """An empty OPS_LB_IP gives the invalid CIDR /32 and a host alias without an address."""
    assert [c for rule in integration_egress() for c in rule.get("toCIDR", [])] == ["${OPS_LB_IP}/32"]
    docs = list(yaml.safe_load_all(flux_substitute(kustomize_build(INTEGRATION_MONITORING), {})))
    policy = find(docs, "CiliumNetworkPolicy", "monitoring-agent")
    [cidr] = [c for rule in policy["spec"]["egress"] for c in rule.get("toCIDR", [])]
    with pytest.raises(ValueError, match="does not appear to be an IPv4 or IPv6 network"):
        ipaddress.ip_network(cidr)
    [alias] = find(docs, "Deployment", "monitoring-agent")["spec"]["template"]["spec"]["hostAliases"]
    assert alias["ip"] is None


def test_integration_agent_egress() -> None:
    """The agent reaches DNS, the nodes, the API server, three namespaces and the load balancer, nothing else."""
    namespace = "k8s:io.kubernetes.pod.namespace"

    def ports(number: int, *protocols: str) -> list[Manifest]:
        return [{"ports": [{"port": str(number), "protocol": p} for p in protocols]}]

    # The port of the API server behind its Service is not fixed here.
    assert integration_egress() == [
        {"toEndpoints": [{"matchLabels": {namespace: "kube-system"}}], "toPorts": ports(53, "UDP", "TCP")},
        {"toEntities": ["kube-apiserver"]},
        {"toEntities": ["host", "remote-node"], "toPorts": ports(10250, "TCP")},
        {
            "toEndpoints": [{"matchLabels": {namespace: "monitoring", "app": "node-exporter"}}],
            "toPorts": ports(9100, "TCP"),
        },
        {
            "toEndpoints": [{"matchLabels": {namespace: "integration"}}],
            "toPorts": [{"ports": [{"port": str(p), "protocol": "TCP"} for p in (18082, 9876)]}],
        },
        {"toEndpoints": [{"matchLabels": {namespace: "gateway-edge"}}], "toPorts": ports(9100, "TCP")},
        {"toCIDR": ["${OPS_LB_IP}/32"], "toPorts": ports(443, "TCP")},
    ]


def test_integration_monitoring_denies_egress() -> None:
    """Every pod in monitoring starts without egress, and only the agent gets a policy that opens some."""
    docs = built_documents(INTEGRATION_MONITORING)
    deny = find(docs, "NetworkPolicy", "default-deny-egress")
    assert deny["metadata"]["namespace"] == "monitoring"
    assert deny["spec"] == {"podSelector": {}, "policyTypes": ["Egress"]}
    assert [d["metadata"]["name"] for d in docs if d["kind"] == "NetworkPolicy"] == ["default-deny-egress"]
    [allow] = [d for d in docs if d["kind"] == "CiliumNetworkPolicy"]
    assert allow["metadata"]["namespace"] == "monitoring"
    assert set(allow["spec"]) == {"endpointSelector", "egress"}
    selector = allow["spec"]["endpointSelector"]
    picked = [
        d["metadata"]["name"]
        for d in docs
        if d["kind"] in {"Deployment", "DaemonSet"} and selects(selector, d["spec"]["template"]["metadata"]["labels"])
    ]
    assert picked == ["monitoring-agent"]


def test_integration_leaf_without_monitoring() -> None:
    """The build of the whole leaf leaves monitoring out, because its own Flux Kustomization substitutes OPS_LB_IP."""
    leaf = yaml.safe_load((INTEGRATION_LEAF / "kustomization.yaml").read_text())
    assert leaf["resources"] == ["infra", "config", "network", "apps"]
