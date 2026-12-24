"""Tests for the recipe padd-netcheck, with a stub for just, uv and kubectl."""

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVICE_NAME = "srdp-traefik-private"
SERVICE_NODEPORT = 30444
FIRST_NODE_IP = "192.0.2.11"
SECOND_NODE_IP = "192.0.2.12"
STUBS = {
    "just": '[ "$1" = _padc-tofu ] && echo 198.51.100.7\nexit 0\n',
    "uv": 'case "$*" in *padd_netcheck*) echo "$*" >> "$LOG";; esac\nexit 0\n',
    "kubectl": 'echo "kubectl $*" >> "$LOG"\n'
    'case "$*" in\n'
    "*'config view'*) echo https://api.example.test:6443;;\n"
    '*"get namespaces"*) [ -n "$FAIL_NAMESPACES" ] && exit 1; printf "%s" "$NAMESPACES";;\n'
    f'*"get service {SERVICE_NAME}"*) [ -n "$SERVICE_JSON" ] || exit 1; printf "%s" "$SERVICE_JSON";;\n'
    '*"get pods -n traefik-private -l app.kubernetes.io/name=traefik --field-selector=status.phase=Running"*)'
    ' printf "%s" "$TRAEFIK_NODE";;\n'
    f'*"get node node-b"*) echo {SECOND_NODE_IP};;\n'
    f'*"get nodes"*) echo {FIRST_NODE_IP};;\n'
    "esac\nexit 0\n",
}


def service_json(ports: list[dict[str, int]], kind: str = "NodePort") -> str:
    """Return the JSON of the private Traefik Service with the given ports."""
    return json.dumps({"metadata": {"name": SERVICE_NAME}, "spec": {"type": kind, "ports": ports}})


@dataclass(frozen=True)
class Netcheck:
    """A copy of the Justfile with a tmp HOME and stubs on PATH."""

    root: Path
    just: str

    def run(self, **extra: str) -> subprocess.CompletedProcess[str]:
        """Run padd-netcheck dev with the real just and the stubs."""
        # Fixed argv, no shell: every argument comes from this test module.
        return subprocess.run(  # noqa: S603
            [self.just, "padd-netcheck", "dev"],
            cwd=self.root,
            env={
                **os.environ,
                "HOME": str(self.root),
                "PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}",
                "LOG": str(self.root / "log"),
                "NAMESPACES": "namespace/default\nnamespace/kube-system\n",
                **extra,
            },
            capture_output=True,
            text=True,
            check=False,
        )

    @property
    def log(self) -> list[str]:
        """Return the logged stub calls, in order."""
        path = self.root / "log"
        return path.read_text().splitlines() if path.exists() else []

    @property
    def targets(self) -> dict[str, str | int | None]:
        """Return the targets JSON that the module got, the last argument."""
        calls = [line for line in self.log if "padd_netcheck" in line]
        assert len(calls) == 1, self.log
        return json.loads(calls[0].rsplit(" ", 1)[1])


@pytest.fixture
def netcheck(tmp_path: Path) -> Netcheck:
    """Build the sandbox with both kubeconfigs and the stubs."""
    just = shutil.which("just")
    if just is None or shutil.which("jq") is None:
        pytest.skip("needs just and jq")
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    cfg = tmp_path / ".config" / "srdp-hhs"
    cfg.mkdir(parents=True)
    for name in ("kubeconfig-padc-dev.yaml", "kubeconfig-padd-dev.yaml"):
        (cfg / name).write_text("")
    (tmp_path / "bin").mkdir()
    for name, body in STUBS.items():
        stub = tmp_path / "bin" / name
        stub.write_text(f"#!/bin/sh\n{body}")
        stub.chmod(0o755)
    return Netcheck(tmp_path, just)


def test_netcheck_uses_private_traefik_nodeport(netcheck: Netcheck) -> None:
    """The Service srdp-traefik-private gives the NodePort for 443."""
    result = netcheck.run(
        NAMESPACES="namespace/default\nnamespace/traefik-private\n",
        SERVICE_JSON=service_json([{"port": 80, "nodePort": 30080}, {"port": 443, "nodePort": SERVICE_NODEPORT}]),
        TRAEFIK_NODE="node-b",
    )
    assert result.returncode == 0, result.stderr
    assert netcheck.targets["traefik_nodeport"] == SERVICE_NODEPORT


def test_netcheck_probes_node_of_traefik_pod(netcheck: Netcheck) -> None:
    """The Traefik pod runs on the second node, so its InternalIP is the target."""
    result = netcheck.run(
        NAMESPACES="namespace/traefik-private\n",
        SERVICE_JSON=service_json([{"port": 443, "nodePort": SERVICE_NODEPORT}]),
        TRAEFIK_NODE="node-b",
    )
    assert result.returncode == 0, result.stderr
    assert netcheck.targets["data_node_ip"] == SECOND_NODE_IP


def test_netcheck_skips_without_namespace(netcheck: Netcheck) -> None:
    """Without the namespace the check is skipped and the first node stays the target."""
    result = netcheck.run()
    assert result.returncode == 0, result.stderr
    assert netcheck.targets["traefik_nodeport"] is None
    assert netcheck.targets["data_node_ip"] == FIRST_NODE_IP
    assert "NodePort check is skipped" in result.stdout


def test_netcheck_fails_without_nodeport(netcheck: Netcheck) -> None:
    """The namespace exists and the Service does not: error before the pod."""
    result = netcheck.run(NAMESPACES="namespace/traefik-private\n", TRAEFIK_NODE="node-b")
    assert result.returncode != 0
    assert SERVICE_NAME in result.stderr
    assert not any("apply" in line for line in netcheck.log)
    assert not any("padd_netcheck" in line for line in netcheck.log)


def test_netcheck_fails_on_service_without_443(netcheck: Netcheck) -> None:
    """A Service with no NodePort for 443 is an error before the pod."""
    result = netcheck.run(
        NAMESPACES="namespace/traefik-private\n",
        SERVICE_JSON=service_json([{"port": 443}], kind="ClusterIP"),
        TRAEFIK_NODE="node-b",
    )
    assert result.returncode != 0
    assert not any("apply" in line for line in netcheck.log)


def test_netcheck_fails_when_namespace_list_fails(netcheck: Netcheck) -> None:
    """A failing kubectl is not a skip."""
    result = netcheck.run(FAIL_NAMESPACES="1")
    assert result.returncode != 0
    assert not any("padd_netcheck" in line for line in netcheck.log)


def test_netcheck_fails_without_traefik_pod(netcheck: Netcheck) -> None:
    """No Traefik pod means no node to probe: error before the pod."""
    result = netcheck.run(
        NAMESPACES="namespace/traefik-private\n",
        SERVICE_JSON=service_json([{"port": 443, "nodePort": SERVICE_NODEPORT}]),
    )
    assert result.returncode != 0
    assert not any("padd_netcheck" in line for line in netcheck.log)
