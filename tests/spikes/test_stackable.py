# SPDX-License-Identifier: MPL-2.0
"""Spike #176: the kind cluster, the recipes and the script of the Stackable spike."""

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE = REPO_ROOT / "spikes" / "stackable"
KIND_CONFIG = SPIKE / "kind-config.yaml"
SCRIPT = SPIKE / "spike.sh"
JUSTFILE = REPO_ROOT / "Justfile"
CLUSTER = "srdp-stackable-spike"


def recipe_body(name: str) -> str:
    """Return the lines after `<name>:` in the Justfile up to the first empty line."""
    lines = JUSTFILE.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(rf"^{re.escape(name)}\b[^:]*:(?!=)", line))
    body: list[str] = []
    for line in lines[start + 1 :]:
        if not line.strip():
            break
        body.append(line)
    return "\n".join(body)


def script_function(name: str) -> str:
    """Return the lines of `<name>() {` up to the first line that is only `}`."""
    lines = SCRIPT.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{name}() {{"))
    end = next(i for i in range(start, len(lines)) if lines[i] == "}")
    return "\n".join(lines[start : end + 1])


def test_kind_config_has_no_host_ports() -> None:
    """The spike kind config maps no host port, so the demo keeps 80 and 443."""
    config = yaml.safe_load(KIND_CONFIG.read_text())
    assert all("extraPortMappings" not in node for node in config["nodes"])


def test_kind_config_has_three_workers() -> None:
    """The spike cluster has one control plane and three workers."""
    roles = [node["role"] for node in yaml.safe_load(KIND_CONFIG.read_text())["nodes"]]
    assert sorted(roles) == ["control-plane", "worker", "worker", "worker"]


def test_recipes_use_own_cluster() -> None:
    """The run and down recipes name the spike cluster and never the demo cluster."""
    for name in ("spike-stackable-run", "spike-stackable-down"):
        body = recipe_body(name)
        assert "spike.sh" in body
        assert "kind-up" not in body and "--name srdp " not in body and "deploy/" not in body
    assert f"CLUSTER={CLUSTER}" in SCRIPT.read_text()


def test_run_deletes_cluster_first() -> None:
    """spike.sh up deletes an earlier spike cluster before it creates one."""
    up = script_function("cmd_up")
    assert up.index("kind delete cluster") < up.index("kind create cluster")


def test_down_tolerates_missing_cluster() -> None:
    """spike-stackable-down ends with rm -f of the secret file and kubeconfig."""
    body = recipe_body("spike-stackable-down")
    assert "rm -f" in body
    assert script_function("cmd_down").count("|| true") >= 1


def test_run_uses_classic_builder() -> None:
    """spike-stackable-run builds with DOCKER_BUILDKIT=0 on the Podman socket."""
    body = recipe_body("spike-stackable-run")
    assert "DOCKER_BUILDKIT=0" in body and "_spike_cube_docker" in body


def test_script_echoes_no_secret() -> None:
    """spike.sh never echoes a STACKABLE_SPIKE_*PASSWORD or *KEY variable."""
    lines = [line for line in SCRIPT.read_text().splitlines() if "echo" in line or "printf" in line]
    assert not any(re.search(r"\$\{?(STACKABLE|TRINO)_SPIKE_\w*(PASSWORD|KEY)", line) for line in lines)


def test_kind_image_pinned_by_digest() -> None:
    """The Justfile pins the kind node image by digest."""
    pattern = r'^spike_stackable_kind_image := "kindest/node:v[\d.]+@sha256:[0-9a-f]{64}"$'
    assert re.search(pattern, JUSTFILE.read_text(), re.MULTILINE)
