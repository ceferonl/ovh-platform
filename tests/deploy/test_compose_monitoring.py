# SPDX-License-Identifier: MPL-2.0
"""Check the monitoring Compose profile: Prometheus, Loki, Alloy, Grafana, the socket proxy and the two exporters."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from tests.deploy.test_compose import COMPOSE_FILE, DEV_OVERRIDE_FILE, DOCKER, MONITORING_TEST_ENV, render_project
from tests.deploy.test_compose_login import DOMAIN, REPO_ROOT, routing

from srdp.setup.local_secrets import TRAEFIK_ROUTES, compose_gated_hosts

PROFILE = "monitoring"
MONITORING_SERVICES = ("prometheus", "loki", "alloy", "grafana", "node-exporter", "postgres-exporter", "socket-proxy")
BASE_FILES = (COMPOSE_FILE, DEV_OVERRIDE_FILE)
CONFIG_DIR = REPO_ROOT / "config"
PROMETHEUS_CONFIG = CONFIG_DIR / "prometheus" / "prometheus.yml"
ZITADEL_SCRAPE_TEMPLATE = CONFIG_DIR / "prometheus" / "zitadel.yml.in"
LOKI_CONFIG = CONFIG_DIR / "loki" / "loki.yml"
ALLOY_CONFIG = CONFIG_DIR / "alloy" / "config.alloy"
LOKI_DATASOURCE = CONFIG_DIR / "grafana" / "provisioning" / "datasources" / "loki.yml"
TRAEFIK_STATIC = CONFIG_DIR / "traefik" / "traefik.yml"
JUSTFILE = REPO_ROOT / "Justfile"
ROUTING_FILE = "monitoring.yml"
DASHBOARD_PROVIDER = CONFIG_DIR / "grafana" / "provisioning" / "dashboards" / "dashboards.yml"
DASHBOARD_DIR = CONFIG_DIR / "grafana" / "dashboards"
DASHBOARD_MOUNT = "../../config/grafana/dashboards:/var/lib/grafana/dashboards:ro"
DIGEST = re.compile(r"^dhi\.io/[a-z0-9-]+:[0-9.]+@sha256:[0-9a-f]{64}$")
SOCKET = "/var/run/docker.sock"
MKCERT_CA = "/etc/certs/mkcert-root-ca.pem"
REDACTED = "<redacted>"
REDACT_PROCESS = re.compile(
    r'loki\.process "redact" \{\s*((?:(?://[^\n]*\s*)*stage\.replace \{[^`]*`[^`]+`\s*replace\s*=\s*"<redacted>"\s*\}\s*)+)'
    r"forward_to\s*=\s*\[loki\.write\.loki\.receiver\]"
)
REDACT_EXPRESSION = re.compile(r"expression\s*=\s*`([^`]+)`")

needs_docker = pytest.mark.skipif(DOCKER is None, reason="needs docker compose")


def base_services() -> dict[str, Any]:
    """Load the services of the base Compose file without interpolating it."""
    return yaml.safe_load(COMPOSE_FILE.read_text())["services"]


def clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the variables of this profile from the test process, so only the .env file sets them."""
    for name in (*MONITORING_TEST_ENV, "SRDP_CONTAINER_SOCKET"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def services(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The base stack with the dev override, rendered with the monitoring profile."""
    clear_env(monkeypatch)
    return render_project(tmp_path, {}, PROFILE, files=BASE_FILES)["services"]


def scrape_jobs(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Map each job name of a Prometheus config to its scrape config."""
    return {job["job_name"]: job for job in config["scrape_configs"]}


def redact_expressions(config: str) -> list[str]:
    """Return the expressions of the redact stages of an Alloy config, which forward to Loki."""
    match = REDACT_PROCESS.search(config)
    assert match, "no loki.process redact stages that forward to loki.write"
    return REDACT_EXPRESSION.findall(match.group(1))


def redact(expressions: list[str], line: str) -> str:
    """Replace the capture group of each match with the redacted marker, as stage.replace does."""
    for expression in expressions:
        line = re.sub(expression, lambda m: m.group(0)[: m.start(1) - m.start(0)] + REDACTED, line)
    return line


def bind_mounts(service: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Map the target of each bind mount of a rendered service to the mount."""
    return {mount["target"]: mount for mount in service.get("volumes", []) if mount["type"] == "bind"}


def test_prometheus_reads_alert_files() -> None:
    """Prometheus reads every rule file of alerts.d, and a pattern without a file is valid."""
    assert yaml.safe_load(PROMETHEUS_CONFIG.read_text())["rule_files"] == ["/etc/prometheus/alerts.d/*.yml"]


@needs_docker
def test_profile_holds_monitoring_services(services: dict[str, Any]) -> None:
    """Every monitoring service renders with the monitoring profile only."""
    profiles = {name: services[name].get("profiles") for name in MONITORING_SERVICES}
    assert all(value == [PROFILE] for value in profiles.values()), profiles


@needs_docker
def test_no_monitoring_without_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the profile no monitoring service renders."""
    clear_env(monkeypatch)
    rendered = render_project(tmp_path, {}, files=BASE_FILES)["services"]
    assert not set(MONITORING_SERVICES) & set(rendered)


@needs_docker
def test_traefik_routes_grafana_without_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the profile Traefik still renders and mounts the Grafana routing file."""
    clear_env(monkeypatch)
    rendered = render_project(tmp_path, {}, files=BASE_FILES)["services"]
    assert f"/etc/traefik/dynamic/{ROUTING_FILE}" in bind_mounts(rendered["traefik"])


@needs_docker
def test_monitoring_publishes_no_port(services: dict[str, Any]) -> None:
    """No monitoring service publishes a host port."""
    assert {name: services[name].get("ports") for name in MONITORING_SERVICES} == dict.fromkeys(MONITORING_SERVICES)


def test_monitoring_images_are_dhi() -> None:
    """Every monitoring image is a dhi.io image pinned to a version and a digest."""
    images = {name: base_services()[name].get("image", "") for name in MONITORING_SERVICES}
    assert all(DIGEST.match(image) for image in images.values()), images


def test_monitoring_keeps_seven_days() -> None:
    """Prometheus and Loki keep seven days of data."""
    loki = yaml.safe_load(LOKI_CONFIG.read_text())
    assert "--storage.tsdb.retention.time=7d" in base_services()["prometheus"]["command"]
    assert loki["limits_config"]["retention_period"] == "168h"
    assert loki["compactor"]["retention_enabled"] is True


def test_monitoring_has_memory_limits() -> None:
    """Every monitoring service has its own memory limit."""
    limits = {name: base_services()[name].get("mem_limit") for name in MONITORING_SERVICES}
    assert limits == {
        "prometheus": "384m",
        "loki": "256m",
        "alloy": "128m",
        "grafana": "384m",
        "node-exporter": "64m",
        "postgres-exporter": "64m",
        "socket-proxy": "64m",
    }


def test_prometheus_go_heap_below_limit() -> None:
    """The Go runtime of Prometheus collects garbage before the memory limit."""
    assert base_services()["prometheus"]["environment"]["GOMEMLIMIT"] == "320MiB"


def test_prometheus_scrapes_platform() -> None:
    """Prometheus scrapes Traefik, Postgres, the host and itself, and reads scrape.d."""
    config = yaml.safe_load(PROMETHEUS_CONFIG.read_text())
    targets = {name: job["static_configs"] for name, job in scrape_jobs(config).items()}
    assert targets["traefik"] == [{"targets": ["traefik:8082"]}]
    assert targets["postgres"] == [{"targets": ["postgres-exporter:9187"]}]
    assert targets["node"] == [{"targets": ["node-exporter:9100"]}]
    assert targets["prometheus"] == [{"targets": ["localhost:9090"]}]
    assert config["scrape_config_files"] == ["/etc/prometheus/scrape.d/*.yml"]


@needs_docker
def test_prometheus_scrapes_zitadel_over_tls(services: dict[str, Any]) -> None:
    """The Zitadel job checks the mkcert certificate, docker-tls renders it, Prometheus mounts it read-only."""
    (job,) = yaml.safe_load(ZITADEL_SCRAPE_TEMPLATE.read_text())["scrape_configs"]
    assert (job["job_name"], job["static_configs"]) == ("zitadel", [{"targets": ["zitadel:8080"]}])
    assert (job["metrics_path"], job["scheme"]) == ("/debug/metrics", "https")
    assert job["tls_config"] == {"ca_file": MKCERT_CA, "server_name": "auth.@SRDP_DOMAIN@"}
    docker_tls = JUSTFILE.read_text().split("\ndocker-tls:", 1)[1].split("\n\n", 1)[0]
    assert "config/prometheus/zitadel.yml.in" in docker_tls
    assert "certs/prometheus-zitadel.yml" in docker_tls
    prometheus = services["prometheus"]
    mounts = bind_mounts(prometheus)
    sources = {target: (Path(mounts[target]["source"]).name, mounts[target].get("read_only")) for target in mounts}
    assert sources["/etc/prometheus/scrape.d/zitadel.yml"] == ("prometheus-zitadel.yml", True)
    assert sources[MKCERT_CA] == ("mkcert-root-ca.pem", True)
    assert prometheus["read_only"] is True


def test_traefik_has_metrics_entrypoint() -> None:
    """Traefik serves metrics on its own entrypoint, and routers default to web and websecure."""
    static = yaml.safe_load(TRAEFIK_STATIC.read_text())
    assert "entryPoints" not in static
    entrypoints = static["entrypoints"]
    assert entrypoints["metrics"]["address"] == ":8082"
    assert static["metrics"]["prometheus"]["entryPoint"] == "metrics"
    assert (entrypoints["web"].get("asDefault"), entrypoints["websecure"].get("asDefault")) == (True, True)
    assert "asDefault" not in entrypoints["metrics"]


def test_alloy_reads_only_srdp_containers() -> None:
    """Alloy discovers the srdp Compose containers and pushes their logs to Loki."""
    config = ALLOY_CONFIG.read_text()
    assert 'discovery.docker "srdp"' in config
    assert re.search(r'name\s*=\s*"label"\s*\n\s*values\s*=\s*\["com\.docker\.compose\.project=srdp"\]', config)
    assert "loki.source.docker" in config
    assert re.search(r'target_label\s*=\s*"container"', config)
    assert '"http://loki:3100/loki/api/v1/push"' in config


def test_alloy_reads_stopped_containers() -> None:
    """Alloy discovers exited containers too, because an init container stops before the next refresh."""
    config = ALLOY_CONFIG.read_text()
    assert re.search(r'name\s*=\s*"status"\s*\n\s*values\s*=\s*\["running", "exited"\]', config)


def test_alloy_redacts_before_loki() -> None:
    """The Docker logs pass the redact stage, and only that stage writes to Loki."""
    config = ALLOY_CONFIG.read_text()
    assert re.search(r'loki\.source\.docker "srdp" \{[^}]*forward_to\s*=\s*\[loki\.process\.redact\.receiver\]', config)
    assert config.count("loki.write.loki.receiver") == 1
    assert redact_expressions(config)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (
            '"GET /oauth2/callback?code=SYNTHcode1&state=SYNTHstate1:https://x/grafana/ HTTP/2.0" 302',
            '"GET /oauth2/callback?code=<redacted>&state=<redacted> HTTP/2.0" 302',
        ),
        (
            'GET - "/oauth2/callback?state=s-2&code=c.2" 302',
            'GET - "/oauth2/callback?state=<redacted>&code=<redacted>" 302',
        ),
        (
            "GET /oauth/v2/authorize?client_id=1&state=s3&response_type=code",
            "GET /oauth/v2/authorize?client_id=1&state=<redacted>&response_type=code",
        ),
        ("method=POST path=/x code=200 error_code=7", "method=POST path=/x code=200 error_code=7"),
        (
            "to Postgres at \\\"host='postgres' user='ducklake_reader' password='SYNTH pw1'\\\": connection failed",
            "to Postgres at \\\"host='postgres' user='ducklake_reader' password=<redacted>\\\": connection failed",
        ),
        (r"password='a\'SYNTH' port='5432'", "password=<redacted> port='5432'"),
        (r"password='a\\\'SYNTH' port='5432'", "password=<redacted> port='5432'"),
        ("password='SYNTH cut off", "password=<redacted>"),
        ("DUCKLAKE_PG_PASSWORD=SYNTHpw user=x", "DUCKLAKE_PG_PASSWORD=<redacted> user=x"),
        ('Password = "SYNTH pw" user=x', "Password = <redacted> user=x"),
        ('{"msg":"password=\\"SYNTH pw\\" user=x"}', '{"msg":"password=<redacted> user=x"}'),
        ("password authentication failed for user x", "password authentication failed for user x"),
    ],
)
def test_alloy_redact_pattern(line: str, expected: str) -> None:
    """The values of code and state after ? or & and of a password are redacted, other text stays."""
    assert redact(redact_expressions(ALLOY_CONFIG.read_text()), line) == expected


@needs_docker
def test_only_proxy_mounts_the_socket(services: dict[str, Any]) -> None:
    """Only the socket proxy mounts the container socket, read-only, from SRDP_CONTAINER_SOCKET."""
    raw = "${SRDP_CONTAINER_SOCKET:-/var/run/docker.sock}:/var/run/docker.sock:ro"
    assert raw in base_services()["socket-proxy"]["volumes"]
    holders = {
        name
        for name, service in services.items()
        for target, mount in bind_mounts(service).items()
        if SOCKET in (target, mount["source"])
    }
    assert holders == {"socket-proxy"}
    assert bind_mounts(services["socket-proxy"])[SOCKET].get("read_only") is True


@needs_docker
def test_socket_proxy_is_hardened(services: dict[str, Any]) -> None:
    """The proxy drops all capabilities, is read-only and runs as a non-root user with group 0."""
    proxy = services["socket-proxy"]
    assert proxy["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in proxy["security_opt"]
    assert proxy["read_only"] is True
    assert proxy["user"] == "65532:0"


def test_alloy_reads_through_the_proxy() -> None:
    """Both Docker components of Alloy use the socket proxy."""
    config = ALLOY_CONFIG.read_text()
    assert re.findall(r'\bhost\s*=\s*"([^"]+)"', config) == ["tcp://socket-proxy:2375"] * 2


@needs_docker
def test_alloy_is_hardened(services: dict[str, Any]) -> None:
    """Alloy drops all capabilities, is read-only, publishes no port and joins only monitoring and socket."""
    alloy = services["alloy"]
    assert alloy["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in alloy["security_opt"]
    assert alloy["read_only"] is True
    assert "ports" not in alloy
    assert set(alloy["networks"]) == {"monitoring", "socket"}


def test_grafana_has_loki_datasource() -> None:
    """Grafana gets Loki as an extra datasource next to Prometheus."""
    (source,) = yaml.safe_load(LOKI_DATASOURCE.read_text())["datasources"]
    assert (source["uid"], source["url"], source["isDefault"]) == ("loki", "http://loki:3100", False)


def test_grafana_router_requires_login() -> None:
    """The Grafana router sits behind the SRDP login on the main host."""
    router = routing(ROUTING_FILE)["routers"]["grafana"]
    assert router["rule"] == f"Host(`{DOMAIN}`) && PathPrefix(`/grafana`)"
    assert router["middlewares"] == ["no-encoded-slash", "zitadel-errors", "zitadel-auth"]


def test_grafana_serves_from_sub_path() -> None:
    """Grafana serves from /grafana/ on the main host."""
    env = base_services()["grafana"]["environment"]
    assert env["GF_SERVER_SERVE_FROM_SUB_PATH"] == "true"
    assert env["GF_SERVER_ROOT_URL"].endswith("/grafana/")


def test_grafana_has_viewer_only() -> None:
    """Visitors are anonymous viewers and the login form is off."""
    env = base_services()["grafana"]["environment"]
    assert env["GF_AUTH_DISABLE_LOGIN_FORM"] == "true"
    assert env["GF_AUTH_BASIC_ENABLED"] == "false"
    assert (env["GF_AUTH_ANONYMOUS_ENABLED"], env["GF_AUTH_ANONYMOUS_ORG_ROLE"]) == ("true", "Viewer")
    assert env["GF_SECURITY_ADMIN_PASSWORD"].startswith("${GRAFANA_ADMIN_PASSWORD:?")


def test_grafana_refuses_every_login() -> None:
    """Grafana turns off its own login, so the admin password opens no session."""
    assert base_services()["grafana"]["environment"]["GF_AUTH_DISABLE_LOGIN"] == "true"


def test_grafana_skips_unused_features() -> None:
    """Grafana installs no plugins and runs no alerting, update checks or news feed."""
    env = base_services()["grafana"]["environment"]
    assert env["GF_PLUGINS_PREINSTALL_DISABLED"] == "true"
    assert env["GF_UNIFIED_ALERTING_ENABLED"] == "false"
    assert env["GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES"] == "false"
    assert env["GF_NEWS_NEWS_FEED_ENABLED"] == "false"


def test_alloy_sends_no_usage_stats() -> None:
    """Alloy runs with --disable-reporting, so it sends no usage statistics to Grafana Labs."""
    assert "--disable-reporting" in base_services()["alloy"]["command"]


def test_grafana_go_heap_below_limit() -> None:
    """The Go runtime of Grafana collects garbage before the memory limit."""
    assert base_services()["grafana"]["environment"]["GOMEMLIMIT"] == "300MiB"


def test_grafana_host_has_oidc_callback() -> None:
    """The host of the Grafana router is a host whose callback ensure_compose_oidc registers."""
    assert DOMAIN in compose_gated_hosts(TRAEFIK_ROUTES.read_text(), DOMAIN)


def test_grafana_provisions_the_dashboard() -> None:
    """The provider reads the dashboard folder that the base Grafana mounts."""
    provider = yaml.safe_load(DASHBOARD_PROVIDER.read_text())["providers"][0]
    assert provider["options"]["path"] == "/var/lib/grafana/dashboards"
    assert DASHBOARD_MOUNT in base_services()["grafana"]["volumes"]


def test_monitoring_restarts_after_a_stop() -> None:
    """Every monitoring service restarts unless an operator stops it."""
    restarts = {name: base_services()[name].get("restart") for name in MONITORING_SERVICES}
    assert restarts == dict.fromkeys(MONITORING_SERVICES, "unless-stopped")


def test_prometheus_and_grafana_are_read_only() -> None:
    """Base Prometheus and Grafana run with a read-only root."""
    assert [base_services()[name].get("read_only") for name in ("prometheus", "grafana")] == [True, True]


def test_traefik_mounts_monitoring_routing() -> None:
    """Base Traefik mounts the Grafana routing file next to srdp.yml."""
    mount = f"../../config/traefik/dynamic/{ROUTING_FILE}:/etc/traefik/dynamic/{ROUTING_FILE}:ro"
    assert mount in base_services()["traefik"]["volumes"]


@needs_docker
def test_monitoring_networks(services: dict[str, Any]) -> None:
    """Each monitoring service joins only the networks it needs."""
    assert {name: set(services[name]["networks"]) for name in MONITORING_SERVICES} == {
        "prometheus": {"monitoring", "app"},
        "loki": {"monitoring"},
        "alloy": {"monitoring", "socket"},
        "grafana": {"app", "monitoring"},
        "node-exporter": {"monitoring"},
        "postgres-exporter": {"monitoring", "db"},
        "socket-proxy": {"socket"},
    }


@needs_docker
def test_socket_network_is_isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With every profile on, the internal socket network joins only the socket proxy and Alloy."""
    clear_env(monkeypatch)
    project = render_project(tmp_path, {}, "*", files=BASE_FILES)
    network = project["networks"]["socket"]
    assert (network["name"], network.get("internal")) == ("srdp-socket", True)
    members = {name for name, service in project["services"].items() if "socket" in (service.get("networks") or {})}
    assert members == {"socket-proxy", "alloy"}


def dashboard_panels(name: str) -> dict[str, str]:
    """Map each panel title of a dashboard file to the joined expressions of its targets."""
    dashboard = json.loads((DASHBOARD_DIR / name).read_text())
    return {p["title"]: " ".join(t["expr"] for t in p["targets"]) for p in dashboard["panels"]}


def test_dashboard_provider_is_srdp() -> None:
    """The dashboard provider is named srdp, because the folder holds more than Pad D."""
    assert yaml.safe_load(DASHBOARD_PROVIDER.read_text())["providers"][0]["name"] == "srdp"


def test_platform_dashboard_panels() -> None:
    """The platform dashboard shows targets, Traefik, Postgres, Zitadel and the host."""
    assert json.loads((DASHBOARD_DIR / "platform.json").read_text())["uid"] == "srdp-platform"
    exprs = dashboard_panels("platform.json")
    expected = {
        "Scrape targets up": "up",
        "Traefik requests per service": "traefik_service_requests_total",
        "Postgres connections": "pg_stat_database_numbackends",
        "Zitadel memory": "go_memstats_alloc_bytes",
        "Host CPU": "node_cpu_seconds_total",
        "Host memory available": "node_memory_MemAvailable_bytes",
        "Host disk free": "node_filesystem_avail_bytes",
    }
    assert set(exprs) >= set(expected)
    for title, metric in expected.items():
        assert metric in exprs[title], title
    assert 'job="zitadel"' in exprs["Zitadel memory"]


def test_platform_rates_use_rate_interval() -> None:
    """Every rate over a counter in the platform dashboard uses $__rate_interval."""
    for title, expr in dashboard_panels("platform.json").items():
        if "rate(" in expr:
            assert "$__rate_interval" in expr, title


def test_platform_dashboard_shows_firing_alerts() -> None:
    """The platform dashboard shows the firing alerts as a table, and shows None when there are none."""
    dashboard = json.loads((DASHBOARD_DIR / "platform.json").read_text())
    (panel,) = [p for p in dashboard["panels"] if p["title"] == "Firing alerts"]
    (target,) = panel["targets"]
    assert (panel["type"], target["expr"], target["instant"]) == ("table", 'ALERTS{alertstate="firing"}', True)
    assert target["format"] == "table"
    assert panel["fieldConfig"]["defaults"]["noValue"] == "None"


def test_logs_dashboard_per_container() -> None:
    """The logs dashboard filters a Loki log panel on the container variable."""
    dashboard = json.loads((DASHBOARD_DIR / "logs.json").read_text())
    assert dashboard["uid"] == "srdp-logs"
    variables = {v["name"]: v for v in dashboard["templating"]["list"]}
    assert variables["container"]["datasource"]["uid"] == "loki"
    logs = [p for p in dashboard["panels"] if p["type"] == "logs"]
    assert logs
    assert all('container=~"$container"' in t["expr"] for p in logs for t in p["targets"])


@pytest.mark.parametrize("path", sorted(DASHBOARD_DIR.glob("*.json")), ids=lambda p: p.name)
def test_loki_panels_use_auto_interval(path: Path) -> None:
    """A Loki query uses $__auto as its range, because Grafana fills in $__rate_interval for Prometheus only."""
    panels = json.loads(path.read_text())["panels"]
    exprs = [t["expr"] for p in panels for t in p["targets"] if t.get("datasource", {}).get("uid") == "loki"]
    assert all(set(re.findall(r"\[([^\]]+)\]", expr)) <= {"$__auto"} for expr in exprs), exprs


@pytest.mark.parametrize("path", sorted(DASHBOARD_DIR.glob("*.json")), ids=lambda p: p.name)
def test_dashboard_panel_ids_unique(path: Path) -> None:
    """Every panel of a dashboard file has its own id."""
    ids = [panel["id"] for panel in json.loads(path.read_text())["panels"]]
    assert len(ids) == len(set(ids))
