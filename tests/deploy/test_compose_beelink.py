# SPDX-License-Identifier: MPL-2.0
"""Check the Beelink Compose override: Traefik binds only to SRDP_BIND_ADDRESS, loopback by default."""

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from tests.deploy.test_compose import COMPOSE_FILE, DEV_OVERRIDE_FILE, render_project
from tests.deploy.test_compose_monitoring import MONITORING_SERVICES
from tests.deploy.test_pinning import ComposeLoader

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKER_DIR = REPO_ROOT / "deploy" / "docker"
BEELINK_FILE = DOCKER_DIR / "docker-compose.beelink.yml"
BEELINK_INTEGRATION_FILE = DOCKER_DIR / "docker-compose.beelink-integration.yml"
INTEGRATION_FILE = DOCKER_DIR / "docker-compose.integration.yml"
DOCKER = shutil.which("docker")
JUSTFILE = REPO_ROOT / "Justfile"
JUST = shutil.which("just")
BIND_PREFIX = "${SRDP_BIND_ADDRESS:-127.0.0.1}:"
RECIPES = (
    "_beelink-up",
    "_beelink-oidc",
    "_beelink-lakekeeper",
    "_beelink-zitadel",
    "_beelink-down",
    "_beelink-fail-orphaned-runs",
)
# The overlays between the development override and the Beelink override, in load order.
LAKEHOUSE_OVERLAYS = ("platform", "hr")
OVERLAYS = (*LAKEHOUSE_OVERLAYS, "integration", "hr-integration", "beelink-integration")
PROFILE_OVERLAYS = {"integratie": OVERLAYS, "lakehouse": LAKEHOUSE_OVERLAYS}
# The stack on DuckLake, and the one on Iceberg, as values of COMPOSE_PROFILES.
PROFILES = ("", "iceberg,s3")
# Services that read the 0600 mkcert key or the Zitadel admin token of the host user.
HOST_FILE_USERS = ("traefik", "zitadel", "zitadel-trusted-domain")
# The platform, HR and integration overlays require these variables; synthetic test values.
PLATFORM_REQUIRED_ENV = {
    "HR_SOURCE_PASSWORD": "synthetic",
    "ODS_PG_WRITER_PASSWORD": "synthetic-ods-writer",
    "ODS_PG_READER_PASSWORD": "synthetic-ods-reader",
    "HR_SOURCE_CDC_PASSWORD": "synthetic",
    "KAFKA_ADMIN_PASSWORD": "synthetic",
    "KAFKA_CDC_CONNECT_PASSWORD": "synthetic",
    "KAFKA_CDC_READER_PASSWORD": "synthetic",
    "KAFKA_PUBLISHER_PASSWORD": "synthetic",
    "KAFKA_SUBSCRIBER_PASSWORD": "synthetic",
    "KAFKA_CAMEL_SOAP_PASSWORD": "synthetic",
    "SOAP_SENDER_KEYSTORE_PASSWORD": "synthetic",
    "SOAP_TRUSTSTORE_PASSWORD": "synthetic",
    "SRDP_PROJECT_ID": "000000000000000000",
    "SRDP_LOGIN_PUBLIC_HOST": "auth.SRDP.LOCALHOST",
    "GRAVITEE_DB_PASSWORD": "synthetic",
    "GRAVITEE_ADMIN_PASSWORD": "synthetic",
    "GRAVITEE_JWT_SECRET": "synthetic",
    "GRAVITEE_NODE_PASSWORD": "synthetic",
    "GRAVITEE_PROPERTIES_ENCRYPTION_SECRET": "synthetic",
    "GRAFANA_ADMIN_PASSWORD": "synthetic",
    "POSTGRES_MONITORING_PASSWORD": "synthetic",
    "XDG_RUNTIME_DIR": "/run/user/1000",
    "KAFKA_UC3_PASSWORD": "synthetic",
    "KAFKA_LINEAGE_PASSWORD": "synthetic",
    "UC3_DB_PASSWORD": "synthetic",
    "UC3_SFTP_CLIENT_PRIVATE_KEY": "synthetic-client-key",
    "UC3_SFTP_HOST_PRIVATE_KEY": "synthetic-host-key",
}


def beelink_files(profile: str = "integratie") -> list[Path]:
    """Return the Compose files that the Beelink recipes load for a stack profile, in order."""
    overlays = [DOCKER_DIR / f"docker-compose.{name}.yml" for name in PROFILE_OVERLAYS[profile]]
    return [COMPOSE_FILE, DEV_OVERRIDE_FILE, *overlays, BEELINK_FILE]


def run_just(*args: str, profile: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run just on the repo Justfile with fixed arguments, with or without SRDP_STACK_PROFILE, and without an extra file."""
    assert JUST is not None
    ignored = ("SRDP_STACK_PROFILE", "SRDP_EXTRA_COMPOSE_FILE")
    env = {name: value for name, value in os.environ.items() if name not in ignored}
    if profile is not None:
        env["SRDP_STACK_PROFILE"] = profile
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )


def mapping_value(node: yaml.Node, key: str) -> yaml.Node:
    """Return the value node of a key in a YAML mapping node."""
    return next(value for name, value in node.value if name.value == key)


def traefik_ports() -> yaml.Node:
    """Return the YAML node of the Traefik ports in the Beelink override, with its tag."""
    services = mapping_value(yaml.compose(BEELINK_FILE.read_text()), "services")
    return mapping_value(mapping_value(services, "traefik"), "ports")


def test_beelink_ports_replace_the_base_list() -> None:
    """The Traefik ports in the Beelink override carry the Compose tag !override."""
    assert traefik_ports().tag == "!override"


def test_beelink_ports_use_srdp_bind_address() -> None:
    """Every Traefik port in the Beelink override starts with SRDP_BIND_ADDRESS."""
    ports = [item.value for item in traefik_ports().value]
    assert ports
    assert all(port.startswith(BIND_PREFIX) for port in ports), ports


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_beelink_stack_publishes_only_loopback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every port the Beelink file list publishes binds 127.0.0.1, and Traefik publishes only 80 and 443."""
    monkeypatch.delenv("SRDP_BIND_ADDRESS", raising=False)
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    services = render_project(tmp_path, PLATFORM_REQUIRED_ENV, files=tuple(beelink_files()))["services"]
    published = sorted(
        (name, port.get("host_ip", ""), port["published"])
        for name, service in services.items()
        for port in service.get("ports", [])
    )
    assert all(host_ip == "127.0.0.1" for _, host_ip, _ in published), published
    assert sorted(port for name, _, port in published if name == "traefik") == ["443", "80"]


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_beelink_gateway_has_no_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The Beelink file list publishes no port of the Gravitee gateway, so only Traefik reaches it."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    services = render_project(tmp_path, PLATFORM_REQUIRED_ENV, files=tuple(beelink_files()))["services"]
    assert "gravitee-gateway" in services
    assert services["gravitee-gateway"].get("ports", []) == []


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_beelink_recipes_load_files_in_order() -> None:
    """beelink_compose_files lists the same files, in the same order, as the render test."""
    files = run_just("--evaluate", "beelink_compose_files").stdout.strip().split(":")
    assert files == [path.name for path in beelink_files()]
    assert all((DOCKER_DIR / name).is_file() for name in files), files


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_beelink_set_has_every_overlay() -> None:
    """The Beelink set loads the platform, HR and integration overlays, with the Beelink override last."""
    files = run_just("--evaluate", "beelink_compose_files").stdout.strip().split(":")
    assert {f"docker-compose.{name}.yml" for name in OVERLAYS} <= set(files)
    assert files[-1] == "docker-compose.beelink.yml"


@pytest.mark.skipif(JUST is None, reason="needs just")
@pytest.mark.parametrize("profile", ["integratie", "lakehouse"])
def test_profile_selects_beelink_files(profile: str) -> None:
    """SRDP_STACK_PROFILE selects the file list of the Beelink recipes."""
    files = run_just("--evaluate", "beelink_compose_files", profile=profile).stdout.strip().split(":")
    assert files == [path.name for path in beelink_files(profile)]


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_unknown_profile_is_refused() -> None:
    """An unknown profile stops before a recipe runs, and the message names the value."""
    with pytest.raises(subprocess.CalledProcessError) as caught:
        run_just("--dry-run", "_beelink-up", profile="lakehuis")
    assert "lakehuis" in caught.value.stderr


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_beelink_lakehouse_has_no_integration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The lakehouse profile renders without a service, route or scrape file of the integration layer."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    services = render_project(tmp_path, PLATFORM_REQUIRED_ENV, files=tuple(beelink_files("lakehouse")))["services"]
    layer = yaml.load(INTEGRATION_FILE.read_text(), Loader=ComposeLoader)["services"]  # noqa: S506
    shared = {"traefik", "prometheus", "postgres", "hub"}
    assert not (set(layer) - shared) & set(services)
    targets = {mount["target"] for name in shared for mount in services[name].get("volumes", [])}
    assert not {"/etc/traefik/dynamic/gateway.yml", "/etc/prometheus/scrape.d/integration.yml"} & targets
    assert not unlabelled_mounts(services)


@pytest.mark.skipif(JUST is None, reason="needs just")
@pytest.mark.parametrize("recipe", RECIPES)
def test_recipe_sets_compose_file(recipe: str) -> None:
    """The recipe dry run shows COMPOSE_FILE set to beelink_compose_files."""
    value = run_just("--evaluate", "beelink_compose_files").stdout.strip()
    assert f"COMPOSE_FILE='{value}'" in run_just("--dry-run", recipe).stderr


@pytest.mark.skipif(JUST is None, reason="needs just")
@pytest.mark.parametrize("recipe", RECIPES)
def test_recipe_sets_login_public_host(recipe: str) -> None:
    """The recipe dry run sets SRDP_LOGIN_PUBLIC_HOST exactly as platform-down does, as the platform overlay requires."""
    # A dry run keeps the backtick of domain, so the assignment is compared as text.
    platform_down = run_just("--dry-run", "platform-down").stderr
    assignment = (
        "SRDP_LOGIN_PUBLIC_HOST=" + platform_down.split("SRDP_LOGIN_PUBLIC_HOST=", 1)[1].split(" docker compose", 1)[0]
    )
    assert assignment in run_just("--dry-run", recipe).stderr


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
@pytest.mark.parametrize("profiles", PROFILES)
def test_beelink_tmpfs_has_no_uid_options(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profiles: str) -> None:
    """No tmpfs of the Beelink stack sets uid= or gid=, which rootless Podman rejects."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    env = {**PLATFORM_REQUIRED_ENV, "COMPOSE_PROFILES": profiles}
    services = render_project(tmp_path, env, files=tuple(beelink_files()))["services"]
    rejected = sorted(
        f"{name}: {mount}"
        for name, service in services.items()
        for mount in service.get("tmpfs", [])
        if "uid=" in mount or "gid=" in mount
    )
    assert not rejected, rejected


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
@pytest.mark.parametrize("profiles", PROFILES)
def test_beelink_bind_mounts_have_selinux_z(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profiles: str) -> None:
    """Every bind mount of the Beelink stack carries the shared SELinux label z, except a host path of a service with label=disable."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    env = {**PLATFORM_REQUIRED_ENV, "COMPOSE_PROFILES": profiles}
    services = render_project(tmp_path, env, files=tuple(beelink_files()))["services"]
    unlabelled = unlabelled_mounts(services)
    assert not unlabelled, unlabelled


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_beelink_key_readers_keep_host_uid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Services that read or write files of the host user run as container root, the host user under Podman."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    services = render_project(tmp_path, PLATFORM_REQUIRED_ENV, files=tuple(beelink_files()))["services"]
    assert {
        name: (services[name].get("user"), services[name].get("userns_mode")) for name in HOST_FILE_USERS
    } == dict.fromkeys(HOST_FILE_USERS, ("0:0", None))


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_beelink_traefik_binds_low_ports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Traefik keeps cap_drop ALL and binds ports 80 and 443 through the netns sysctl."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    traefik = render_project(tmp_path, PLATFORM_REQUIRED_ENV, files=tuple(beelink_files()))["services"]["traefik"]
    sysctls = {key: str(value) for key, value in traefik.get("sysctls", {}).items()}
    assert (sysctls, traefik.get("cap_drop"), traefik.get("cap_add")) == (
        {"net.ipv4.ip_unprivileged_port_start": "0"},
        ["ALL"],
        None,
    )


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_beelink_services_skip_srdp_uid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No Beelink service runs as SRDP_UID or SRDP_GID, which rootless Podman maps to a sub-uid."""
    uid_env = {"SRDP_UID": "4242", "SRDP_GID": "4243"}
    for name in (*PLATFORM_REQUIRED_ENV, *uid_env):
        monkeypatch.delenv(name, raising=False)
    services = render_project(tmp_path, {**PLATFORM_REQUIRED_ENV, **uid_env}, files=tuple(beelink_files()))["services"]
    on_srdp_uid = {
        name: service["user"]
        for name, service in services.items()
        if set(service.get("user", "").split(":")) & set(uid_env.values())
    }
    assert not on_srdp_uid, on_srdp_uid


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_ods_roles_split_between_api_and_dagster(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The api reads the ODS as ods_reader and never gets the writer password, Dagster writes as ods_writer."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    services = render_project(tmp_path, PLATFORM_REQUIRED_ENV, files=tuple(beelink_files()))["services"]

    api_env = services["api"]["environment"]
    assert api_env["ODS_PG_USER"] == "ods_reader"
    assert api_env["ODS_PG_PASSWORD"] == PLATFORM_REQUIRED_ENV["ODS_PG_READER_PASSWORD"]
    assert PLATFORM_REQUIRED_ENV["ODS_PG_WRITER_PASSWORD"] not in api_env.values()
    dagster_env = services["dagster-code-hr"]["environment"]
    assert dagster_env["ODS_PG_USER"] == "ods_writer"
    assert dagster_env["ODS_PG_PASSWORD"] == PLATFORM_REQUIRED_ENV["ODS_PG_WRITER_PASSWORD"]


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
@pytest.mark.parametrize(("env", "days"), [({}, "7"), ({"LAKE_MAINTENANCE_RETENTION_DAYS": "30"}, "30")])
def test_hr_code_gets_retention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], days: str
) -> None:
    """The HR code location gets a retention of 7 days unless .env sets it."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("LAKE_MAINTENANCE_RETENTION_DAYS", raising=False)
    services = render_project(tmp_path, {**PLATFORM_REQUIRED_ENV, **env}, files=tuple(beelink_files()))["services"]
    assert services["dagster-code-hr"]["environment"]["LAKE_MAINTENANCE_RETENTION_DAYS"] == days


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_beelink_run_sets_compose_file() -> None:
    """The beelink-run dry run sets COMPOSE_FILE to beelink_default_files before the run command."""
    value = run_just("--evaluate", "beelink_default_files").stdout.strip()
    line = run_just("--dry-run", "beelink-run", "uc3-files").stderr
    assert f"COMPOSE_FILE='{value}' " in line
    assert line.index("COMPOSE_FILE=") < line.index(" run ")


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_beelink_runs_monitoring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The Beelink file list renders every monitoring service without a profile flag, one Prometheus and one Grafana."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    services = render_project(tmp_path, PLATFORM_REQUIRED_ENV, files=tuple(beelink_files()))["services"]
    assert set(MONITORING_SERVICES) <= set(services)
    images = [service.get("image", "") for service in services.values()]
    assert sum(image.startswith("dhi.io/prometheus:") for image in images) == 1
    assert sum(image.startswith("dhi.io/grafana:") for image in images) == 1


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_beelink_proxy_uses_podman_socket(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """On the Beelink only the socket proxy mounts the Podman socket, and Alloy runs as its image user."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    services = render_project(tmp_path, PLATFORM_REQUIRED_ENV, files=tuple(beelink_files()))["services"]
    holders = {
        name
        for name, service in services.items()
        if any(mount.get("source", "").endswith("podman.sock") for mount in service.get("volumes", []))
    }
    assert holders == {"socket-proxy"}
    assert services["socket-proxy"]["user"] == "65532:0"
    assert "user" not in services["alloy"]
    assert "label=disable" not in services["alloy"]["security_opt"]


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_beelink_socket_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With every overlay and every profile, only the proxy and Alloy join the internal socket network."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    project = render_project(tmp_path, PLATFORM_REQUIRED_ENV, "*", files=tuple(beelink_files()))
    services = project["services"]
    assert project["networks"]["socket"].get("internal") is True
    assert {name for name, service in services.items() if "socket" in (service.get("networks") or {})} == {
        "socket-proxy",
        "alloy",
    }
    assert set(services["socket-proxy"]["networks"]) == {"socket"}


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_host_paths_are_not_relabelled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Host root, /proc, /sys and Podman socket mounts keep no label z, and their services disable labels."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    services = render_project(tmp_path, PLATFORM_REQUIRED_ENV, files=tuple(beelink_files()))["services"]
    host_mounts = {
        name: [mount for mount in service.get("volumes", []) if is_host_path(mount.get("source", ""))]
        for name, service in services.items()
    }
    host_mounts = {name: mounts for name, mounts in host_mounts.items() if mounts}
    assert {"socket-proxy", "node-exporter"} <= set(host_mounts)
    relabelled = [m for mounts in host_mounts.values() for m in mounts if m.get("bind", {}).get("selinux") == "z"]
    assert not relabelled, relabelled
    assert all("label=disable" in services[name].get("security_opt", []) for name in host_mounts), host_mounts


def unlabelled_mounts(services: dict[str, Any]) -> list[str]:
    """Return the bind mounts without label z, except host paths of a service with label=disable."""
    return sorted(
        f"{name}: {mount['target']}"
        for name, service in services.items()
        for mount in service.get("volumes", [])
        if mount["type"] == "bind"
        and mount.get("bind", {}).get("selinux") != "z"
        and not (is_host_path(mount["source"]) and "label=disable" in service.get("security_opt", []))
    )


def is_host_path(source: str) -> bool:
    """Return whether a mount source is the host root, /proc, /sys or a Podman socket."""
    return source in ("/", "/proc", "/sys") or source.endswith("podman.sock")
