# SPDX-License-Identifier: MPL-2.0
"""Check the Beelink Compose override: Traefik binds only to SRDP_BIND_ADDRESS, loopback by default."""

import shutil
from pathlib import Path

import pytest
import yaml
from tests.deploy.test_compose import COMPOSE_FILE, DEV_OVERRIDE_FILE, render_project

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKER_DIR = REPO_ROOT / "deploy" / "docker"
BEELINK_FILE = DOCKER_DIR / "docker-compose.beelink.yml"
DOCKER = shutil.which("docker")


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
    assert all(port.startswith("${SRDP_BIND_ADDRESS") for port in ports), ports


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_beelink_stack_publishes_only_loopback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Base, dev override and Beelink override without SRDP_BIND_ADDRESS publish only 127.0.0.1:80 and :443."""
    monkeypatch.delenv("SRDP_BIND_ADDRESS", raising=False)
    services = render_project(tmp_path, {}, files=(COMPOSE_FILE, DEV_OVERRIDE_FILE, BEELINK_FILE))["services"]
    published = sorted(
        (port.get("host_ip", ""), port["published"])
        for service in services.values()
        for port in service.get("ports", [])
    )
    assert published == [("127.0.0.1", "443"), ("127.0.0.1", "80")]
