# SPDX-License-Identifier: MPL-2.0
"""Check the openmetadata Compose profile, its Traefik routing and its Beelink settings."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from tests.deploy.test_compose import COMPOSE_FILE, DEV_OVERRIDE_FILE, DOCKER, render_project
from tests.deploy.test_compose_beelink import BEELINK_FILE, PLATFORM_REQUIRED_ENV, beelink_files
from tests.deploy.test_compose_login import DOMAIN, HR_COMPOSE, PLATFORM_COMPOSE, platform_services, routing
from tests.deploy.test_pinning import ComposeLoader

PROFILE = "openmetadata"
OM = ("openmetadata-db", "openmetadata-search", "openmetadata-migrate", "openmetadata")
PLATFORM_FILES = (COMPOSE_FILE, DEV_OVERRIDE_FILE, PLATFORM_COMPOSE, HR_COMPOSE)
OM_ENV = ("OPENMETADATA_ENABLED", "OPENMETADATA_ADMIN_PASSWORD", "OPENMETADATA_DB_PASSWORD", "OPENMETADATA_FERNET_KEY")
ROUTING_FILE = "openmetadata.yml"
ROUTING_MOUNT = f"../../config/traefik/dynamic/{ROUTING_FILE}:/etc/traefik/dynamic/{ROUTING_FILE}:ro"

needs_docker = pytest.mark.skipif(DOCKER is None, reason="needs docker compose")


def clear_env(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """Remove the platform and OpenMetadata variables from the test process, so only the .env file sets them."""
    for name in (*PLATFORM_REQUIRED_ENV, *OM_ENV, *names):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def om_services(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The platform stack rendered with the openmetadata profile."""
    clear_env(monkeypatch)
    return render_project(tmp_path, PLATFORM_REQUIRED_ENV, PROFILE, files=PLATFORM_FILES)["services"]


@pytest.fixture
def beelink_om_services(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The Beelink stack rendered with the openmetadata profile."""
    clear_env(monkeypatch)
    return render_project(tmp_path, PLATFORM_REQUIRED_ENV, PROFILE, files=tuple(beelink_files()))["services"]


@needs_docker
def test_no_om_services_without_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the profile and without OPENMETADATA_* no OpenMetadata service renders."""
    clear_env(monkeypatch)
    services = render_project(tmp_path, PLATFORM_REQUIRED_ENV, files=PLATFORM_FILES)["services"]
    assert not any(name.startswith("openmetadata") for name in services)


@needs_docker
def test_profile_renders_four_services(om_services: dict[str, Any]) -> None:
    """The openmetadata profile adds the database, the index, the migration and the server."""
    assert set(OM) <= set(om_services)


@needs_docker
def test_om_services_publish_no_port(om_services: dict[str, Any]) -> None:
    """No OpenMetadata service publishes a host port."""
    assert {name: om_services[name].get("ports") for name in OM} == dict.fromkeys(OM)


@needs_docker
def test_db_and_index_only_on_own_network(om_services: dict[str, Any]) -> None:
    """Only the server joins app and db, the database and the index stay on the openmetadata network."""
    assert {name: set(om_services[name]["networks"]) for name in OM} == {
        "openmetadata-db": {"openmetadata"},
        "openmetadata-search": {"openmetadata"},
        "openmetadata-migrate": {"openmetadata"},
        "openmetadata": {"openmetadata", "app", "db"},
    }


@needs_docker
def test_server_and_migrate_are_hardened(om_services: dict[str, Any]) -> None:
    """Server and migration run as 65532 without capabilities, the index without new privileges."""
    for name in ("openmetadata", "openmetadata-migrate"):
        service = om_services[name]
        assert (service["user"], service["cap_drop"], service["security_opt"]) == (
            "65532",
            ["ALL"],
            ["no-new-privileges:true"],
        )
    assert om_services["openmetadata-search"]["security_opt"] == ["no-new-privileges:true"]


@needs_docker
def test_migrate_shares_server_db_settings(om_services: dict[str, Any]) -> None:
    """The migration reaches the same database and index as the server."""
    keys = ("DB_HOST", "DB_USER", "OM_DATABASE", "ELASTICSEARCH_HOST", "PIPELINE_SERVICE_CLIENT_ENABLED")
    server = om_services["openmetadata"]["environment"]
    migrate = om_services["openmetadata-migrate"]["environment"]
    assert {key: migrate[key] for key in keys} == {key: server[key] for key in keys}


@needs_docker
def test_no_service_depends_on_om(om_services: dict[str, Any]) -> None:
    """No existing service waits for an OpenMetadata service."""
    deps = {
        name: set(service.get("depends_on", {})) & set(OM) for name, service in om_services.items() if name not in OM
    }
    assert not any(deps.values()), deps


@needs_docker
def test_dagster_code_hr_gets_om_variables(om_services: dict[str, Any]) -> None:
    """Without OPENMETADATA_ENABLED the sensor stays off, and the URL points at the server."""
    env = om_services["dagster-code-hr"]["environment"]
    assert (env["OPENMETADATA_ENABLED"], env["OPENMETADATA_URL"]) == ("false", "http://openmetadata:8585")


@needs_docker
def test_beelink_om_mounts_have_z(beelink_om_services: dict[str, Any]) -> None:
    """Every bind mount of the Beelink stack with the profile carries the SELinux label z."""
    unlabelled = sorted(
        f"{name}: {mount['target']}"
        for name, service in beelink_om_services.items()
        for mount in service.get("volumes", [])
        if mount["type"] == "bind" and mount.get("bind", {}).get("selinux") != "z"
    )
    assert not unlabelled, unlabelled


@needs_docker
def test_beelink_om_tmpfs_has_no_uid(beelink_om_services: dict[str, Any]) -> None:
    """No tmpfs of the Beelink stack with the profile sets uid= or gid=."""
    rejected = sorted(
        f"{name}: {mount}"
        for name, service in beelink_om_services.items()
        for mount in service.get("tmpfs", [])
        if "uid=" in mount or "gid=" in mount
    )
    assert not rejected, rejected


@needs_docker
def test_beelink_om_skips_srdp_uid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No service of the Beelink stack with the profile runs as SRDP_UID or SRDP_GID."""
    uid_env = {"SRDP_UID": "4242", "SRDP_GID": "4243"}
    clear_env(monkeypatch, *uid_env)
    services = render_project(tmp_path, {**PLATFORM_REQUIRED_ENV, **uid_env}, PROFILE, files=tuple(beelink_files()))[
        "services"
    ]
    on_srdp_uid = {
        name: service["user"]
        for name, service in services.items()
        if set(service.get("user", "").split(":")) & set(uid_env.values())
    }
    assert not on_srdp_uid, on_srdp_uid


def test_traefik_mounts_om_routing() -> None:
    """The platform overlay mounts the routing file, and the Beelink file mounts it with the label z."""
    assert ROUTING_MOUNT in platform_services()["traefik"]["volumes"]
    # ComposeLoader subclasses SafeLoader and only adds the two Compose merge tags.
    beelink_traefik = yaml.load(BEELINK_FILE.read_text(), Loader=ComposeLoader)["services"]["traefik"]  # noqa: S506
    assert f"{ROUTING_MOUNT},z" in beelink_traefik["volumes"]


def test_om_routers_and_middlewares() -> None:
    """The API paths skip the login rewrite, and the callback router reaches oauth2-proxy."""
    routers = routing(ROUTING_FILE)["routers"]
    assert routers["oauth2-proxy-openmetadata"]["service"] == "oauth2-proxy"
    assert "middlewares" not in routers["oauth2-proxy-openmetadata"]
    assert routers["openmetadata"]["middlewares"] == ["zitadel-errors", "zitadel-auth"]
    assert routers["openmetadata-api"]["middlewares"] == ["zitadel-auth"]
    assert all(f"Host(`openmetadata.{DOMAIN}`)" in router["rule"] for router in routers.values())
    assert len(routers["openmetadata-api"]["rule"]) > len(routers["openmetadata"]["rule"])
    assert len(routers["oauth2-proxy-openmetadata"]["rule"]) > len(routers["openmetadata"]["rule"])


def test_om_service_targets_the_server() -> None:
    """The openmetadata service sends requests to port 8585 of the server."""
    service = routing(ROUTING_FILE)["services"]["openmetadata"]
    assert service["loadBalancer"]["servers"] == [{"url": "http://openmetadata:8585"}]
