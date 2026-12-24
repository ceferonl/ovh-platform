# SPDX-License-Identifier: MPL-2.0
"""Check the operator monitoring in deploy/gitops/monitoring: the Prometheus agent and node-exporter."""

import os
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml
from tests.deploy.test_chart import containers, find
from tests.deploy.test_compose import COMPOSE_FILE
from tests.deploy.test_gitops import GITOPS, kustomize_build

MONITORING_BASE = GITOPS / "monitoring/base"
WORKLOADS = [("Deployment", "monitoring-agent"), ("DaemonSet", "node-exporter")]


@cache
def base_text() -> str:
    """Return the kustomize build of the base."""
    return kustomize_build(MONITORING_BASE)


def base() -> list[dict[str, Any]]:
    """Return every document of the base."""
    return list(yaml.safe_load_all(base_text()))


def scrape_jobs() -> list[dict[str, Any]]:
    """Return the scrape jobs in cluster.yml of the ConfigMap that the agent mounts."""
    [config_map] = [d for d in base() if d["kind"] == "ConfigMap"]
    assert config_map["metadata"]["name"].startswith("monitoring-agent-scrape")
    return yaml.safe_load(config_map["data"]["cluster.yml"])["scrape_configs"]


def pod_spec(kind: str, name: str) -> dict[str, Any]:
    """Return the pod spec of a workload in the base."""
    return find(base(), kind, name)["spec"]["template"]["spec"]


def images(docs: list[dict[str, Any]]) -> set[str]:
    """Return the image of every container in the workloads."""
    specs = [d["spec"]["template"]["spec"] for d in docs if d["kind"] in {"Deployment", "DaemonSet"}]
    return {c["image"] for spec in specs for c in containers(spec)}


def compose_image(service: str) -> str:
    """Return the image of a service in docker-compose.yml."""
    return yaml.safe_load(COMPOSE_FILE.read_text())["services"][service]["image"]


def config_sources(spec: dict[str, Any]) -> dict[str, str]:
    """Map each path below /etc/prometheus to the ConfigMap that the agent mounts there."""
    [container] = spec["containers"]
    [mount] = [m for m in container["volumeMounts"] if m["mountPath"] == "/etc/prometheus"]
    assert mount["readOnly"] is True
    [volume] = [v for v in spec["volumes"] if v["name"] == mount["name"]]
    maps = [s["configMap"] for s in volume["projected"]["sources"]]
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
    """The jobs cover the agent itself, node-exporter, the kubelet and cAdvisor, with verified TLS."""
    jobs = {j["job_name"]: j for j in scrape_jobs()}
    assert set(jobs) == {"monitoring-agent", "node", "kubelet", "cadvisor"}
    assert jobs["cadvisor"]["metrics_path"] == "/metrics/cadvisor"
    for name in ("kubelet", "cadvisor"):
        assert jobs[name]["scheme"] == "https"
        assert not jobs[name]["tls_config"].get("insecure_skip_verify", False)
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
        "resources": [os.path.relpath(MONITORING_BASE, tmp_path.resolve())],
        "configMapGenerator": [
            {"name": "monitoring-agent-config", "namespace": "monitoring", "files": ["prometheus.yml"]}
        ],
    }
    (tmp_path / "kustomization.yaml").write_text(yaml.safe_dump(leaf))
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
