# SPDX-License-Identifier: MPL-2.0
"""Spike #166: the Compose project and the recipes of the schema registry spike."""

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE = REPO_ROOT / "spikes" / "schema-registry"
COMPOSE = SPIKE / "compose.yml"
SPIKE_DOCKERFILE = SPIKE / "connect" / "Dockerfile"
JUSTFILE = REPO_ROOT / "Justfile"
DEMO_CONNECT = REPO_ROOT / "deploy" / "docker" / "hhs-kafka-connect" / "Dockerfile"
DEBEZIUM_VERSION = re.compile(r"^ARG DEBEZIUM_VERSION=.*$", re.MULTILINE)
DEBEZIUM_CHECKSUM = re.compile(r"--checksum=sha256:([0-9a-f]{64}) https://repo1\.maven\.org/\S*debezium")


def recipe_body(name: str) -> str:
    """Return the lines after `<name>:` in the Justfile up to the first empty line."""
    lines = JUSTFILE.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(rf"^{re.escape(name)}\b[^=]*:", line))
    body: list[str] = []
    for line in lines[start + 1 :]:
        if not line.strip():
            break
        body.append(line)
    return "\n".join(body)


def test_compose_is_own_project() -> None:
    """The spike compose file runs as project srdp-registry-spike."""
    assert yaml.safe_load(COMPOSE.read_text())["name"] == "srdp-registry-spike"


def test_compose_publishes_no_ports() -> None:
    """No spike service publishes a host port, so the demo stack keeps its ports."""
    services = yaml.safe_load(COMPOSE.read_text())["services"]
    assert all("ports" not in service for service in services.values())


def test_debezium_pin_matches_demo() -> None:
    """The spike connect image uses the Debezium version and checksum of the demo image."""
    spike, demo = SPIKE_DOCKERFILE.read_text(), DEMO_CONNECT.read_text()
    assert DEBEZIUM_VERSION.search(spike)
    assert DEBEZIUM_VERSION.search(spike).group() == DEBEZIUM_VERSION.search(demo).group()
    assert DEBEZIUM_CHECKSUM.search(spike)
    assert DEBEZIUM_CHECKSUM.search(spike).group(1) == DEBEZIUM_CHECKSUM.search(demo).group(1)


def test_run_recipe_starts_from_empty() -> None:
    """spike-registry-run removes the volumes of an earlier run first."""
    body = recipe_body("spike-registry-run")
    assert "down -v" in body
    assert body.index("down -v") < body.index("up -d")


def test_recipes_skip_demo_compose() -> None:
    """The spike recipes name no compose file under deploy/docker."""
    for name in ("spike-registry-run", "spike-registry-down"):
        body = recipe_body(name)
        assert body
        assert "deploy/docker" not in body
