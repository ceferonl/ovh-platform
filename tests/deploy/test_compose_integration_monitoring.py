# SPDX-License-Identifier: MPL-2.0
"""Check the pad D monitoring: gateway metrics and Prometheus."""

import json

import yaml
from tests.deploy.test_compose_beelink import BEELINK_FILE, mapping_value
from tests.deploy.test_compose_integration import integration_config, integration_services
from tests.deploy.test_compose_login import DOMAIN, REPO_ROOT, routing

from srdp.setup.local_secrets import TRAEFIK_ROUTES, compose_gated_hosts

PROMETHEUS_CONFIG = REPO_ROOT / "config" / "prometheus" / "prometheus.yml"
GRAFANA_DIR = REPO_ROOT / "config" / "grafana"
DASHBOARD = GRAFANA_DIR / "dashboards" / "api-gateway.json"
DASHBOARD_PROVIDER = GRAFANA_DIR / "provisioning" / "dashboards" / "dashboards.yml"
DATASOURCE = GRAFANA_DIR / "provisioning" / "datasources" / "prometheus.yml"
CALLS_METRIC = "http_server_requests_total"
LATENCY_METRIC = "http_server_response_time_seconds"
LATENCY_TITLE = "Response time per API (mean)"
API_LABEL = "api"
STATUS_LABEL = "code"
NODE_AUTH_FILE = "/etc/prometheus/gravitee-node-password"
PODMAN_SECRETS_DIR = "/run/secrets/"
UC3_PROPERTIES = REPO_ROOT / "integration" / "uc3" / "src" / "main" / "resources" / "application.properties"
UC3_TARGET = "uc3-camel:9876"


def test_gateway_exposes_prometheus() -> None:
    """The gateway serves Prometheus metrics on the node API with a secret password."""
    env = integration_services()["gravitee-gateway"]["environment"]
    assert env["gravitee_services_metrics_enabled"] == "true"
    assert env["gravitee_services_metrics_prometheus_enabled"] == "true"
    assert env["gravitee_services_core_http_host"] == "0.0.0.0"  # noqa: S104
    assert env["gravitee_services_core_http_authentication_users_admin"].startswith("${GRAVITEE_NODE_PASSWORD:?")


def test_gateway_metrics_labels() -> None:
    """The gateway adds the method, code and path labels."""
    env = integration_services()["gravitee-gateway"]["environment"]
    labels = [env[f"gravitee_services_metrics_labels_{i}"] for i in range(3)]
    assert labels == ["http_method", "http_code", "http_path"]


def test_prometheus_scrapes_gateway() -> None:
    """The scrape job targets the node API with basic auth from a secret file."""
    config = yaml.safe_load(PROMETHEUS_CONFIG.read_text())
    (job,) = [job for job in config["scrape_configs"] if job["job_name"] == "gravitee-gateway"]
    assert job["metrics_path"] == "/_node/metrics/prometheus"
    assert job["static_configs"] == [{"targets": ["gravitee-gateway:18082"]}]
    assert job["basic_auth"] == {"username": "admin", "password_file": NODE_AUTH_FILE}


def test_prometheus_scrapes_uc3_camel() -> None:
    """The UC3 job scrapes the Camel management port without auth."""
    config = yaml.safe_load(PROMETHEUS_CONFIG.read_text())
    (job,) = [job for job in config["scrape_configs"] if job["job_name"] == "uc3-camel"]
    assert job["metrics_path"] == "/observe/metrics"
    assert job["static_configs"] == [{"targets": [UC3_TARGET]}]
    assert "basic_auth" not in job


def test_scrape_target_matches_camel_port() -> None:
    """The port of the UC3 target is the management port of Camel."""
    lines = (line.partition("=") for line in UC3_PROPERTIES.read_text().splitlines() if "=" in line)
    properties = {key.strip(): value.strip() for key, _, value in lines}
    assert UC3_TARGET.endswith(":" + properties["camel.management.port"])


def test_prometheus_secret_target_path() -> None:
    """Compose copies the node password to the password file of the scrape job."""
    (secret,) = integration_services()["prometheus"]["secrets"]
    assert (secret["source"], secret["target"]) == ("gravitee-node-password", NODE_AUTH_FILE)


def test_copied_secret_avoids_run_secrets() -> None:
    """A copied secret lands outside /run/secrets, where Podman mounts its own directory."""
    services, secrets = integration_services(), integration_config()["secrets"]
    copied = {name for name, secret in secrets.items() if "file" not in secret}
    for name, service in services.items():
        for secret in service.get("secrets", []):
            source = secret if isinstance(secret, str) else secret["source"]
            target = source if isinstance(secret, str) else secret.get("target", source)
            if source in copied:
                assert target.startswith("/"), name
                assert not target.startswith(PODMAN_SECRETS_DIR), name


def test_prometheus_keeps_short_retention() -> None:
    """Prometheus keeps 24 hours and 256 MB of data."""
    command = integration_services()["prometheus"]["command"]
    assert "--storage.tsdb.retention.time=24h" in command
    assert "--storage.tsdb.retention.size=256MB" in command


def test_monitoring_has_memory_limits() -> None:
    """Every monitoring service has a memory limit."""
    services = integration_services()
    limits = {name: services[name].get("mem_limit") for name in ("prometheus", "grafana")}
    assert limits == {"prometheus": "256m", "grafana": "384m"}


def test_grafana_go_heap_below_limit() -> None:
    """The Go runtime of Grafana collects garbage before the memory limit."""
    assert integration_services()["grafana"]["environment"]["GOMEMLIMIT"] == "300MiB"


def test_monitoring_restarts_after_a_stop() -> None:
    """Prometheus and Grafana restart unless an operator stops them."""
    services = integration_services()
    restarts = {name: services[name].get("restart") for name in ("prometheus", "grafana")}
    assert restarts == {"prometheus": "unless-stopped", "grafana": "unless-stopped"}


def test_grafana_skips_unused_features() -> None:
    """Grafana installs no plugins and runs no alerting, update checks or news feed."""
    env = integration_services()["grafana"]["environment"]
    assert env["GF_PLUGINS_PREINSTALL_DISABLED"] == "true"
    assert env["GF_UNIFIED_ALERTING_ENABLED"] == "false"
    assert env["GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES"] == "false"
    assert env["GF_NEWS_NEWS_FEED_ENABLED"] == "false"


def test_grafana_refuses_every_login() -> None:
    """Grafana turns off its own login, so the admin password opens no session."""
    assert integration_services()["grafana"]["environment"]["GF_AUTH_DISABLE_LOGIN"] == "true"


def test_gateway_publishes_no_port() -> None:
    """The gateway publishes no port in the pad D overlay or the Beelink override."""
    beelink = mapping_value(yaml.compose(BEELINK_FILE.read_text()), "services")
    gateway = mapping_value(beelink, "gravitee-gateway")
    assert "ports" not in integration_services()["gravitee-gateway"]
    assert "ports" not in {key.value for key, _ in gateway.value}


def test_prometheus_is_internal() -> None:
    """Prometheus publishes no port and joins only the monitoring, gravitee and uc3-metrics networks."""
    prometheus = integration_services()["prometheus"]
    assert "ports" not in prometheus
    assert set(prometheus["networks"]) == {"monitoring", "gravitee", "uc3-metrics"}


def test_env_secret_not_on_read_only() -> None:
    """A service with a copied secret is not read-only, because Compose refuses that."""
    services, secrets = integration_services(), integration_config()["secrets"]
    copied = {name for name, secret in secrets.items() if "file" not in secret}
    for name, service in services.items():
        if copied & {s if isinstance(s, str) else s["source"] for s in service.get("secrets", [])}:
            assert not service.get("read_only"), name


def test_grafana_router_requires_login() -> None:
    """The Grafana router sits behind the SRDP login on the main host."""
    router = routing("monitoring.yml")["routers"]["grafana"]
    assert router["rule"] == f"Host(`{DOMAIN}`) && PathPrefix(`/grafana`)"
    assert router["middlewares"] == ["zitadel-errors", "zitadel-auth"]


def test_grafana_host_has_oidc_callback() -> None:
    """The host of the Grafana router is a host whose callback ensure_compose_oidc registers."""
    assert DOMAIN in compose_gated_hosts(TRAEFIK_ROUTES.read_text(), DOMAIN)


def test_grafana_serves_from_sub_path() -> None:
    """Grafana serves from /grafana/ on the main host."""
    env = integration_services()["grafana"]["environment"]
    assert env["GF_SERVER_SERVE_FROM_SUB_PATH"] == "true"
    assert env["GF_SERVER_ROOT_URL"].endswith("/grafana/")


def test_grafana_has_viewer_only() -> None:
    """Visitors are anonymous viewers and the login form is off."""
    env = integration_services()["grafana"]["environment"]
    assert env["GF_AUTH_DISABLE_LOGIN_FORM"] == "true"
    assert env["GF_AUTH_BASIC_ENABLED"] == "false"
    assert (env["GF_AUTH_ANONYMOUS_ENABLED"], env["GF_AUTH_ANONYMOUS_ORG_ROLE"]) == ("true", "Viewer")
    assert env["GF_SECURITY_ADMIN_PASSWORD"].startswith("${GRAFANA_ADMIN_PASSWORD:?")


def test_traefik_mounts_monitoring_routing() -> None:
    """Traefik mounts the monitoring routing file."""
    mount = "../../config/traefik/dynamic/monitoring.yml:/etc/traefik/dynamic/monitoring.yml:ro"
    assert mount in integration_services()["traefik"]["volumes"]


def panel_exprs() -> dict[str, str]:
    """Map each dashboard panel title to the joined expressions of its targets."""
    dashboard = json.loads(DASHBOARD.read_text())
    return {panel["title"]: " ".join(t["expr"] for t in panel["targets"]) for panel in dashboard["panels"]}


def test_dashboard_shows_calls_latency_status() -> None:
    """The dashboard has panels for calls, latency and errors by status code."""
    dashboard = json.loads(DASHBOARD.read_text())
    exprs = panel_exprs()
    assert set(exprs) >= {"Calls per API", LATENCY_TITLE, "Errors per status code"}
    assert CALLS_METRIC in exprs["Calls per API"]
    assert LATENCY_METRIC in exprs[LATENCY_TITLE]
    assert STATUS_LABEL in exprs["Errors per status code"]
    assert API_LABEL in exprs["Errors per status code"]
    assert (dashboard["uid"], dashboard["title"]) == ("api-gateway", "Pad D: API gateway")


def test_dashboard_shows_uc3_deliveries() -> None:
    """The UC3 deliveries panel counts deliveries by outcome."""
    expr = panel_exprs()["UC3 deliveries"]
    assert "uc3_deliveries_total" in expr
    assert "outcome" in expr


def test_dashboard_shows_uc3_delivery_time() -> None:
    """The UC3 delivery time panel uses the sum and count of the duration histogram."""
    expr = panel_exprs()["UC3 delivery time (mean)"]
    assert "uc3_delivery_duration_seconds_sum" in expr
    assert "uc3_delivery_duration_seconds_count" in expr
    assert expr.index("_sum") < expr.index("/") < expr.index("_count")


def test_uc3_panels_filter_on_scrape_job() -> None:
    """Every UC3 panel selects the series of the uc3-camel scrape job."""
    exprs = panel_exprs()
    for title in ("UC3 deliveries", "UC3 delivery time (mean)", "UC3 dead letters"):
        assert 'job="uc3-camel"' in exprs[title], title


def test_dashboard_shows_uc3_dead_letters() -> None:
    """The UC3 dead letters panel shows the running total, not a rate."""
    expr = panel_exprs()["UC3 dead letters"]
    assert "uc3_dead_letters_total" in expr
    assert "increase(" not in expr
    assert "rate(" not in expr


def test_dashboard_panel_ids_unique() -> None:
    """Every panel of the dashboard has its own id."""
    dashboard = json.loads(DASHBOARD.read_text())
    ids = [panel["id"] for panel in dashboard["panels"]]
    assert len(ids) == len(set(ids))


def test_grafana_provisions_the_dashboard() -> None:
    """The provider reads the mounted dashboard folder."""
    provider = yaml.safe_load(DASHBOARD_PROVIDER.read_text())["providers"][0]
    assert provider["options"]["path"] == "/var/lib/grafana/dashboards"
    assert (
        "../../config/grafana/dashboards:/var/lib/grafana/dashboards:ro" in integration_services()["grafana"]["volumes"]
    )


def test_grafana_datasource_is_prometheus() -> None:
    """The default datasource is the internal Prometheus."""
    (source,) = yaml.safe_load(DATASOURCE.read_text())["datasources"]
    assert (source["uid"], source["url"], source["isDefault"]) == ("prometheus", "http://prometheus:9090", True)


def test_grafana_is_internal() -> None:
    """Grafana publishes no port and joins the app and monitoring networks."""
    grafana = integration_services()["grafana"]
    assert "ports" not in grafana
    assert set(grafana["networks"]) == {"app", "monitoring"}
    assert grafana["read_only"] is True
