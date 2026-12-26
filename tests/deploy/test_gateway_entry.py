"""Check the public entry of the gateway and the portal of dev: the edge proxy and the public URLs."""

import re
from pathlib import Path

import pytest
import yaml
from tests.deploy.test_chart import find, hub_environment
from tests.deploy.test_gitops import (
    assert_refuses_all_encoded,
    built_documents,
    kustomize_build,
    ovhcloud,
    render_flux,
    render_private_traefik,
    selects,
    unrouted_links,
)

from srdp.hub.catalog import Component


def edge_release() -> dict:
    """Return the HelmRelease gateway-edge of integration-dev."""
    return find(built_documents(ovhcloud("integration-dev/apps")), "HelmRelease", "gateway-edge")


def edge_values() -> dict:
    """Return the values of the HelmRelease gateway-edge of integration-dev."""
    return edge_release()["spec"]["values"]


def render_edge(tmp_path: Path) -> list[dict]:
    """Render the packaged Traefik chart for the edge, with the postRenderers that helm-controller applies."""
    release = edge_release()
    spec = {**release["spec"], "values": edge_values(), "valuesFrom": []}
    rendered = render_private_traefik(tmp_path, {**release, "spec": spec})
    (tmp_path / "rendered.yaml").write_text(yaml.safe_dump_all(rendered))
    patches = [p for r in spec.get("postRenderers", []) for p in r["kustomize"]["patches"]]
    (tmp_path / "kustomization.yaml").write_text(yaml.safe_dump({"resources": ["rendered.yaml"], "patches": patches}))
    return [d for d in yaml.safe_load_all(kustomize_build(tmp_path)) if d]


def load_edge_file(text: str) -> dict:
    """Parse the file of the edge as Traefik does, with d.test as the domain."""
    # helm can fold a long line inside the template action.
    return yaml.safe_load(re.sub(r'\{\{\s*env\s+"SRDP_DOMAIN"\s*\}\}', "d.test", text))


def edge_config() -> dict:
    """Return the dynamic configuration of the edge, with d.test as the domain."""
    return load_edge_file(yaml.safe_dump(edge_values()["providers"]["file"]["content"]))


def test_edge_routes() -> None:
    """The edge knows the gateway, the portal and /portal/ only, and refuses the management paths."""
    http = edge_config()["http"]
    assert {name: r["rule"] for name, r in http["routers"].items()} == {
        "gateway": "Host(`gateway.d.test`)",
        "portal-api": "Host(`portal.d.test`) && PathPrefix(`/portal/`)",
        "portal": "Host(`portal.d.test`) && !PathPrefix(`/portal`) && !PathPrefix(`/management`) && !PathPrefix(`/_node`)",
    }
    urls = {name: s["loadBalancer"]["servers"][0]["url"] for name, s in http["services"].items()}
    assert urls == {
        "gateway": "http://gravitee-apim-gateway.integration.svc:82",
        "portal-api": "http://gravitee-apim-api.integration.svc:83",
        "portal": "http://gravitee-apim-portal.integration.svc:8003",
    }


def test_edge_strips_credentials() -> None:
    """No login header reaches the portal, and no cookie reaches the gateway."""
    http = edge_config()["http"]
    headers = {n: m["headers"]["customRequestHeaders"] for n, m in http["middlewares"].items()}
    assert headers == {"no-cookie": {"Cookie": ""}, "anonymous": {"Authorization": "", "Cookie": ""}}
    assert {n: r["middlewares"] for n, r in http["routers"].items()} == {
        "gateway": ["no-cookie"],
        "portal-api": ["anonymous"],
        "portal": ["anonymous"],
    }


def test_edge_requires_client_cert() -> None:
    """The default TLS options accept only a client certificate of the own CA."""
    tls = edge_config()["tls"]
    assert tls["options"]["default"] == {
        "minVersion": "VersionTLS13",
        "clientAuth": {"clientAuthType": "RequireAndVerifyClientCert", "caFiles": ["/etc/edge-tls/ca.crt"]},
    }
    assert tls["stores"]["default"]["defaultCertificate"] == {
        "certFile": "/etc/edge-tls/tls.crt",
        "keyFile": "/etc/edge-tls/tls.key",
    }


def test_edge_runs_on_every_node() -> None:
    """A DaemonSet serves the fixed NodePort on each node and keeps the client address."""
    values = edge_values()
    assert values["deployment"]["kind"] == "DaemonSet"
    assert values["service"] == {"spec": {"type": "NodePort", "externalTrafficPolicy": "Local"}}
    assert values["ports"]["websecure"]["nodePort"] == 30445
    assert values["ports"]["web"]["expose"]["default"] is False


def test_edge_has_no_cluster_access() -> None:
    """The edge reads no Kubernetes objects and has no dashboard."""
    values = edge_values()
    assert values["rbac"]["enabled"] is False
    assert {p: values["providers"][p]["enabled"] for p in ("kubernetesCRD", "kubernetesIngress", "file")} == {
        "kubernetesCRD": False,
        "kubernetesIngress": False,
        "file": True,
    }
    assert values["api"]["dashboard"] is False


def test_edge_render(tmp_path: Path) -> None:
    """The chart makes a DaemonSet with one NodePort, no cluster role and no service account token."""
    docs = render_edge(tmp_path)
    (daemonset,) = [d for d in docs if d["kind"] in ("DaemonSet", "Deployment")]
    assert daemonset["kind"] == "DaemonSet"
    assert daemonset["metadata"]["name"] == "gateway-edge-traefik"
    (service,) = [d for d in docs if d["kind"] == "Service"]
    assert (service["spec"]["type"], service["spec"]["externalTrafficPolicy"]) == ("NodePort", "Local")
    assert not [d for d in docs if d["apiVersion"].startswith("traefik.io/")]
    (config,) = [d for d in docs if d["kind"] == "ConfigMap"]
    assert load_edge_file(config["data"]["config.yml"]) == edge_config()
    assert [p["nodePort"] for p in service["spec"]["ports"]] == [30445]
    assert not [d for d in docs if d["kind"] in ("ClusterRole", "ClusterRoleBinding")]
    pod = daemonset["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    sources = [s for v in pod["volumes"] if "projected" in v for s in v["projected"]["sources"]]
    assert not [s for s in sources if "serviceAccountToken" in s]
    mounts = [m["mountPath"] for c in pod["containers"] for m in c["volumeMounts"]]
    assert not [m for m in mounts if "serviceaccount" in m]


def test_edge_refuses_encoded(tmp_path: Path) -> None:
    """The edge has no Marquez, so its entrypoints refuse all seven encoded characters."""
    (daemonset,) = [d for d in render_edge(tmp_path) if d["kind"] == "DaemonSet"]
    (container,) = daemonset["spec"]["template"]["spec"]["containers"]
    assert_refuses_all_encoded(container["args"])


def test_edge_network_policies() -> None:
    """The data range enters on 8443, the agent on 9100, and only the three Gravitee pods are reachable."""
    policies = {
        d["metadata"]["name"]: d["spec"]
        for d in built_documents(ovhcloud("integration-dev/network"))
        if d["kind"] == "NetworkPolicy" and d["metadata"]["namespace"] == "gateway-edge"
    }
    assert set(policies) == {
        "default-deny-egress",
        "allow-dns",
        "allow-gravitee",
        "allow-data-cluster",
        "allow-metrics",
    }
    agent = {
        "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "monitoring"}},
        "podSelector": {"matchLabels": {"app": "monitoring-agent"}},
    }
    assert policies["allow-metrics"] == {
        "podSelector": {},
        "policyTypes": ["Ingress"],
        "ingress": [{"from": [agent], "ports": [{"protocol": "TCP", "port": 9100}]}],
    }
    entry = policies["allow-data-cluster"]
    assert (entry["podSelector"], entry["policyTypes"]) == ({}, ["Ingress"])
    assert entry["ingress"] == [
        {
            "from": [{"ipBlock": {"cidr": "${DATA_SUBNET_CIDR}", "except": ["${INTEGRATION_SUBNET_CIDR}"]}}],
            "ports": [{"protocol": "TCP", "port": 8443}],
        }
    ]
    reached = {
        (rule["to"][0]["podSelector"]["matchLabels"]["app.kubernetes.io/component"], rule["ports"][0]["port"])
        for rule in policies["allow-gravitee"]["egress"]
    }
    assert reached == {("gateway", 8082), ("api", 8083), ("portal", 8080)}


def test_edge_metrics_service_selects_pods(tmp_path: Path) -> None:
    """The metrics Service picks the pods of the DaemonSet, which serve metrics on container port 9100."""
    service = find(built_documents(ovhcloud("integration-dev/monitoring")), "Service", "gateway-edge-metrics")
    [daemon_set] = [d for d in render_edge(tmp_path) if d["kind"] == "DaemonSet"]
    template = daemon_set["spec"]["template"]
    assert selects({"matchLabels": service["spec"]["selector"]}, template["metadata"]["labels"])
    [container] = template["spec"]["containers"]
    assert 9100 in [p["containerPort"] for p in container["ports"]]
    assert "--metrics.prometheus=true" in container["args"]


def test_gravitee_shows_public_urls() -> None:
    """Every URL that the chart fills with apim.example.com points at the portal host of dev."""
    release = find(built_documents(ovhcloud("integration-dev/apps")), "HelmRelease", "gravitee")
    values, portal = release["spec"]["values"], "https://portal.dev.hhs.demo-platform.eu"
    assert values["installation"]["api"]["url"] == portal
    assert values["installation"]["standalone"]["portal"]["urls"] == [{"envId": "DEFAULT", "url": portal}]
    assert values["api"]["portalURL"] == portal
    assert values["portal"]["baseURL"] == f"{portal}/portal"
    assert values["ui"]["ingress"]["hosts"] == ["portal.dev.hhs.demo-platform.eu"]
    patches = [p for r in release["spec"]["postRenderers"] for p in r["kustomize"].get("patches", [])]
    (patch,) = [p for p in patches if p["target"] == {"kind": "Deployment", "name": "gravitee-apim-portal"}]
    env = yaml.safe_load(patch["patch"])["spec"]["template"]["spec"]["containers"][0]
    assert env["env"] == [{"name": "PORTAL_API_URL", "value": f"{portal}/portal/"}]


def test_edge_routes_on_websecure_only() -> None:
    """No router answers on the plain HTTP entry point, which asks for no client certificate."""
    routers = edge_config()["http"]["routers"]
    assert {name: r["entryPoints"] for name, r in routers.items()} == {name: ["websecure"] for name in routers}


def test_edge_mounts_certificate_and_domain() -> None:
    """The pods get the certificate Secret as files and the domain of dev."""
    values = edge_values()
    assert values["volumes"] == [{"name": "gateway-edge-tls", "mountPath": "/etc/edge-tls", "type": "secret"}]
    assert values["env"] == [{"name": "SRDP_DOMAIN", "value": "dev.hhs.demo-platform.eu"}]


def test_edge_secret() -> None:
    """The Secret gateway-edge-tls is a TLS Secret with the server side of the certificates from OKMS."""
    docs = built_documents(ovhcloud("integration-dev/apps"))
    secret = find(docs, "ExternalSecret", "gateway-edge-tls")
    assert secret["metadata"]["namespace"] == "gateway-edge"
    assert secret["spec"]["secretStoreRef"] == {"kind": "ClusterSecretStore", "name": "ovh-secret-manager"}
    assert secret["spec"]["target"] == {"name": "gateway-edge-tls", "template": {"type": "kubernetes.io/tls"}}
    assert {i["secretKey"]: (i["remoteRef"]["key"], i["remoteRef"]["property"]) for i in secret["spec"]["data"]} == {
        "tls.crt": ("integration/gateway-edge", "server-crt"),
        "tls.key": ("integration/gateway-edge", "server-key"),
        "ca.crt": ("integration/gateway-edge", "ca-crt"),
    }


def test_gateway_entry_client_secret() -> None:
    """The Secret integration-gateway-client is a TLS Secret with the client side of the certificates from OKMS."""
    docs = built_documents(ovhcloud("dev/apps"))
    secret = find(docs, "ExternalSecret", "integration-gateway-client")
    assert secret["metadata"]["namespace"] == "srdp"
    assert secret["spec"]["secretStoreRef"] == {"kind": "ClusterSecretStore", "name": "ovh-secret-manager"}
    assert secret["spec"]["target"] == {"name": "integration-gateway-client", "template": {"type": "kubernetes.io/tls"}}
    assert {i["secretKey"]: (i["remoteRef"]["key"], i["remoteRef"]["property"]) for i in secret["spec"]["data"]} == {
        "tls.crt": ("integration/gateway-entry", "client-crt"),
        "tls.key": ("integration/gateway-entry", "client-key"),
        "ca.crt": ("integration/gateway-entry", "ca-crt"),
    }


def test_gateway_entry_address_secret() -> None:
    """The Secret integration-gateway-entry holds the chart values with the node addresses from OKMS."""
    secret = find(built_documents(ovhcloud("dev/apps")), "ExternalSecret", "integration-gateway-entry")
    assert [(i["secretKey"], i["remoteRef"]) for i in secret["spec"]["data"]] == [
        ("helm-values", {"key": "integration/gateway-entry", "property": "helm-values"})
    ]


NODES = ("192.0.2.11", "192.0.2.12")


def test_gateway_entry_routes(tmp_path: Path) -> None:
    """The public Traefik serves both hosts with Let's Encrypt and sends them to the edge over TLS."""
    docs = render_flux("dev", tmp_path, NODES)
    route = find(docs, "IngressRoute", "integration-gateway")
    assert route["metadata"]["annotations"] == {
        "kubernetes.io/ingress.class": "srdp-traefik",
        "external-dns.kubernetes.io/target": "api.dev.hhs.demo-platform.eu",
    }
    assert route["spec"]["entryPoints"] == ["websecure"]
    assert route["spec"]["tls"] == {"certResolver": "le", "secretName": "integration-gateway-client"}
    backend = {"name": "integration-gateway", "port": 443, "scheme": "https", "serversTransport": "integration-gateway"}
    assert [(r["match"], r["middlewares"], r["services"]) for r in route["spec"]["routes"]] == [
        (
            "Host(`gateway.dev.hhs.demo-platform.eu`)",
            [{"name": "no-encoded-slash"}, {"name": "gateway-rate-limit"}],
            [backend],
        ),
        (
            "Host(`portal.dev.hhs.demo-platform.eu`)",
            [{"name": "no-encoded-slash"}, {"name": "portal-rate-limit"}],
            [backend],
        ),
    ]


def test_dev_routes_refuse_encoded_slash(tmp_path: Path) -> None:
    """Every IngressRoute of dev refuses %2F first, also a route from extraObjects."""
    docs = render_flux("dev", tmp_path, NODES)
    routes = [
        (d["metadata"]["name"], r["match"], r.get("middlewares", [None])[0])
        for d in docs
        if d["kind"] == "IngressRoute"
        for r in d["spec"]["routes"]
    ]
    assert "integration-gateway" in {name for name, _, _ in routes}
    assert not [route for route in routes if route[2] != {"name": "no-encoded-slash"}]
    assert find(docs, "Middleware", "no-encoded-slash")["metadata"]["namespace"] == "srdp"


def test_gateway_entry_verifies_the_edge(tmp_path: Path) -> None:
    """The transport checks the server name and the own CA, and shows the client certificate."""
    transport = find(render_flux("dev", tmp_path, NODES), "ServersTransport", "integration-gateway")
    assert transport["spec"] == {
        "serverName": "gateway-edge.internal",
        "rootCAs": [{"secret": "integration-gateway-client"}],
        "certificatesSecrets": ["integration-gateway-client"],
    }


def test_gateway_entry_rate_limits(tmp_path: Path) -> None:
    """Both hosts have a limit per client address."""
    docs = render_flux("dev", tmp_path, NODES)
    limits = {n: find(docs, "Middleware", n)["spec"]["rateLimit"] for n in ("gateway-rate-limit", "portal-rate-limit")}
    assert limits == {
        "gateway-rate-limit": {"average": 120, "period": "1m", "burst": 60},
        "portal-rate-limit": {"average": 20, "period": "1s", "burst": 100},
    }


def test_gateway_entry_endpoints(tmp_path: Path) -> None:
    """The EndpointSlice sends to NodePort 30445 of every integration node."""
    docs = render_flux("dev", tmp_path, NODES)
    entry = find(docs, "EndpointSlice", "integration-gateway")
    assert entry["metadata"]["labels"]["kubernetes.io/service-name"] == "integration-gateway"
    assert entry["addressType"] == "IPv4"
    # Traefik skips an endpoint without a ready condition.
    assert entry["endpoints"] == [{"addresses": [n], "conditions": {"ready": True}} for n in NODES]
    assert entry["ports"] == [{"name": "websecure", "port": 30445, "protocol": "TCP"}]
    service = find(docs, "Service", "integration-gateway")
    assert "selector" not in service["spec"]
    assert [(p["name"], p["port"]) for p in service["spec"]["ports"]] == [("websecure", 443)]


def test_gateway_entry_without_addresses(tmp_path: Path) -> None:
    """Without the Secret the release still renders, with no endpoints."""
    assert find(render_flux("dev", tmp_path), "EndpointSlice", "integration-gateway")["endpoints"] == []


def test_gateway_entry_secret_is_watched() -> None:
    """Flux upgrades the release when the node addresses change."""
    secret = find(built_documents(ovhcloud("dev/apps")), "ExternalSecret", "integration-gateway-entry")
    labels = secret["spec"]["target"]["template"]["metadata"]["labels"]
    assert labels == {"reconcile.fluxcd.io/watch": "Enabled"}


@pytest.mark.parametrize("env", ["stage", "prod"])
def test_only_dev_has_the_entry(env: str, tmp_path: Path) -> None:
    """Stage and prod get no public entry for the gateway."""
    names = {"integration-gateway", "gateway-rate-limit", "portal-rate-limit"}
    assert not [d for d in render_flux(env, tmp_path) if d["metadata"]["name"] in names]


def test_dev_start_page_links_the_portal(tmp_path: Path) -> None:
    """The start page of dev gets the portal, and the public entry has a route for that link."""
    docs = render_flux("dev", tmp_path, NODES)
    environment = hub_environment(docs)
    assert environment["HUB_COMPONENTS__PORTAL"] == "true"
    assert unrouted_links(docs, frozenset({Component.PORTAL}), environment["HUB_DOMAIN"]) == set()


@pytest.mark.parametrize("env", ["stage", "prod"])
def test_start_page_without_portal(env: str, tmp_path: Path) -> None:
    """Stage and prod have no portal on the start page."""
    assert hub_environment(render_flux(env, tmp_path))["HUB_COMPONENTS__PORTAL"] == "false"
