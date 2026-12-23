# SPDX-License-Identifier: MPL-2.0
"""Check the pad D monitoring: gateway metrics and Prometheus."""

import yaml
from tests.deploy.test_compose_hhs_login import REPO_ROOT
from tests.deploy.test_compose_pad_d import pad_d_config, pad_d_services

PROMETHEUS_CONFIG = REPO_ROOT / "config" / "prometheus" / "prometheus.yml"


def test_gateway_exposes_prometheus() -> None:
    """The gateway serves Prometheus metrics on the node API with a secret password."""
    env = pad_d_services()["gravitee-gateway"]["environment"]
    assert env["gravitee_services_metrics_enabled"] == "true"
    assert env["gravitee_services_metrics_prometheus_enabled"] == "true"
    assert env["gravitee_services_core_http_host"] == "0.0.0.0"  # noqa: S104
    assert env["gravitee_services_core_http_authentication_users_admin"].startswith("${GRAVITEE_NODE_PASSWORD:?")


def test_gateway_metrics_labels() -> None:
    """The gateway adds the method, code and path labels."""
    env = pad_d_services()["gravitee-gateway"]["environment"]
    labels = [env[f"gravitee_services_metrics_labels_{i}"] for i in range(3)]
    assert labels == ["http_method", "http_code", "http_path"]


def test_prometheus_scrapes_gateway() -> None:
    """The scrape job targets the node API with basic auth from a secret file."""
    config = yaml.safe_load(PROMETHEUS_CONFIG.read_text())
    (job,) = [job for job in config["scrape_configs"] if job["job_name"] == "gravitee-gateway"]
    assert job["metrics_path"] == "/_node/metrics/prometheus"
    assert job["static_configs"] == [{"targets": ["gravitee-gateway:18082"]}]
    assert job["basic_auth"] == {"username": "admin", "password_file": "/run/secrets/gravitee-node-password"}


def test_prometheus_keeps_short_retention() -> None:
    """Prometheus keeps 24 hours and 256 MB of data."""
    command = pad_d_services()["prometheus"]["command"]
    assert "--storage.tsdb.retention.time=24h" in command
    assert "--storage.tsdb.retention.size=256MB" in command


def test_monitoring_has_memory_limits() -> None:
    """Every monitoring service has a memory limit."""
    services = pad_d_services()
    assert {name: services[name].get("mem_limit") for name in ("prometheus",)} == {"prometheus": "256m"}


def test_prometheus_is_internal() -> None:
    """Prometheus publishes no port and joins only the monitoring and gravitee networks."""
    prometheus = pad_d_services()["prometheus"]
    assert "ports" not in prometheus
    assert set(prometheus["networks"]) == {"monitoring", "gravitee"}


def test_env_secret_not_on_read_only() -> None:
    """A service with a copied secret is not read-only, because Compose refuses that."""
    services, secrets = pad_d_services(), pad_d_config()["secrets"]
    copied = {name for name, secret in secrets.items() if "file" not in secret}
    for name, service in services.items():
        if copied & {s if isinstance(s, str) else s["source"] for s in service.get("secrets", [])}:
            assert not service.get("read_only"), name
