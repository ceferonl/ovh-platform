# SPDX-License-Identifier: MPL-2.0
"""Check the pad D monitoring: gateway metrics, scrape jobs and the dashboard."""

import json
import re
from pathlib import Path

import pytest
import yaml
from tests.deploy.test_compose import DOCKER, render_project
from tests.deploy.test_compose_beelink import BEELINK_INTEGRATION_FILE, PLATFORM_REQUIRED_ENV, mapping_value
from tests.deploy.test_compose_integration import integration_config, integration_services
from tests.deploy.test_compose_integration_uc3 import INTEGRATION_FILES
from tests.deploy.test_compose_login import REPO_ROOT

SCRAPE_FILE = REPO_ROOT / "config" / "prometheus" / "scrape.d" / "integration.yml"
GRAFANA_DIR = REPO_ROOT / "config" / "grafana"
DASHBOARD = GRAFANA_DIR / "dashboards" / "api-gateway.json"
DATASOURCE = GRAFANA_DIR / "provisioning" / "datasources" / "prometheus.yml"
CALLS_METRIC = "http_server_requests_total"
LATENCY_METRIC = "http_server_response_time_seconds"
CALLS_TITLE = "API calls"
LATENCY_TITLE = "API response time (mean)"
ERRORS_TITLE = "API errors per status code"
STATUS_LABEL = "code"
API_SELECTOR = 'local=~".*:8082"'
METRICS_LABELS_PREFIX = "gravitee_services_metrics_labels_"
NODE_AUTH_FILE = "/etc/prometheus/gravitee-node-password"
PODMAN_SECRETS_DIR = "/run/secrets/"
UC3_PROPERTIES = REPO_ROOT / "integration" / "uc3" / "src" / "main" / "resources" / "application.properties"
UC3_TARGET = "uc3-camel:9876"
SCRAPE_MOUNT = "../../config/prometheus/scrape.d/integration.yml:/etc/prometheus/scrape.d/integration.yml:ro"


def test_gateway_exposes_prometheus() -> None:
    """The gateway serves Prometheus metrics on the node API with a secret password."""
    env = integration_services()["gravitee-gateway"]["environment"]
    assert env["gravitee_services_metrics_enabled"] == "true"
    assert env["gravitee_services_metrics_prometheus_enabled"] == "true"
    assert env["gravitee_services_core_http_host"] == "0.0.0.0"  # noqa: S104
    assert env["gravitee_services_core_http_authentication_users_admin"].startswith("${GRAVITEE_NODE_PASSWORD:?")


def test_gateway_metrics_labels_are_bounded() -> None:
    """A visitor chooses the path and the method of a request, so neither is a label."""
    env = integration_services()["gravitee-gateway"]["environment"]
    labels = {name: value for name, value in env.items() if name.startswith(METRICS_LABELS_PREFIX)}
    assert labels == {f"{METRICS_LABELS_PREFIX}0": "http_code", f"{METRICS_LABELS_PREFIX}1": "local"}


def test_prometheus_scrapes_gateway() -> None:
    """The scrape job targets the node API with basic auth from a secret file."""
    config = yaml.safe_load(SCRAPE_FILE.read_text())
    (job,) = [job for job in config["scrape_configs"] if job["job_name"] == "gravitee-gateway"]
    assert job["metrics_path"] == "/_node/metrics/prometheus"
    assert job["static_configs"] == [{"targets": ["gravitee-gateway:18082"]}]
    assert job["basic_auth"] == {"username": "admin", "password_file": NODE_AUTH_FILE}


def test_prometheus_scrapes_uc3_camel() -> None:
    """The UC3 job scrapes the Camel management port without auth."""
    config = yaml.safe_load(SCRAPE_FILE.read_text())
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


def test_gateway_publishes_no_port() -> None:
    """The gateway publishes no port in the pad D overlay or its Beelink override."""
    beelink = mapping_value(yaml.compose(BEELINK_INTEGRATION_FILE.read_text()), "services")
    gateway = mapping_value(beelink, "gravitee-gateway")
    assert "ports" not in integration_services()["gravitee-gateway"]
    assert "ports" not in {key.value for key, _ in gateway.value}


def test_env_secret_not_on_read_only() -> None:
    """A service with a copied secret is not read-only, because Compose refuses that."""
    services, secrets = integration_services(), integration_config()["secrets"]
    copied = {name for name, secret in secrets.items() if "file" not in secret}
    for name, service in services.items():
        if copied & {s if isinstance(s, str) else s["source"] for s in service.get("secrets", [])}:
            assert not service.get("read_only"), name


def panel_exprs() -> dict[str, str]:
    """Map each dashboard panel title to the joined expressions of its targets."""
    dashboard = json.loads(DASHBOARD.read_text())
    return {panel["title"]: " ".join(t["expr"] for t in panel["targets"]) for panel in dashboard["panels"]}


def test_dashboard_shows_calls_latency_status() -> None:
    """The dashboard has panels for calls, latency and errors by status code."""
    dashboard = json.loads(DASHBOARD.read_text())
    exprs = panel_exprs()
    assert set(exprs) >= {CALLS_TITLE, LATENCY_TITLE, ERRORS_TITLE}
    assert CALLS_METRIC in exprs[CALLS_TITLE]
    assert LATENCY_METRIC in exprs[LATENCY_TITLE]
    assert f"sum by ({STATUS_LABEL})" in exprs[ERRORS_TITLE]
    assert (dashboard["uid"], dashboard["title"]) == ("api-gateway", "Pad D: API gateway")


def test_api_panels_select_the_api_port() -> None:
    """Every gateway series in a panel is of the API port, so the scrape of the node API does not count."""
    exprs = panel_exprs()
    for title in (CALLS_TITLE, LATENCY_TITLE, ERRORS_TITLE):
        selectors = re.findall(r"http_server_\w+\{([^}]*)\}", exprs[title])
        assert len(selectors) == exprs[title].count("http_server_"), title
        assert all(API_SELECTOR in selector for selector in selectors), title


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


def test_grafana_datasource_is_prometheus() -> None:
    """The default datasource is the internal Prometheus."""
    (source,) = yaml.safe_load(DATASOURCE.read_text())["datasources"]
    assert (source["uid"], source["url"], source["isDefault"]) == ("prometheus", "http://prometheus:9090", True)


def test_overlay_defines_no_grafana() -> None:
    """The overlay adds no Grafana and gives Prometheus no image, so the base service stays."""
    assert "grafana" not in integration_services()
    assert "image" not in integration_services()["prometheus"]


def test_overlay_mounts_scrape_file() -> None:
    """The overlay mounts the pad D scrape file into the base Prometheus."""
    assert SCRAPE_MOUNT in integration_services()["prometheus"]["volumes"]


def test_prometheus_joins_overlay_networks() -> None:
    """The overlay adds the gravitee and uc3-metrics networks to Prometheus."""
    assert set(integration_services()["prometheus"]["networks"]) == {"gravitee", "uc3-metrics"}


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_no_profile_has_no_prometheus(tmp_path: Path) -> None:
    """Without the monitoring profile the pad D project has no Prometheus."""
    project = render_project(tmp_path, PLATFORM_REQUIRED_ENV, files=INTEGRATION_FILES)
    assert "prometheus" not in project["services"]
