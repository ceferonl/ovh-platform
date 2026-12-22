"""Tests for the pad C OpenTofu modules."""

import ipaddress
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PAD_C_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "pad-c"
MODULES_DIR = PAD_C_DIR / "modules"
ENVS = ("dev", "stage", "prod")
MKS_INTERNAL = (ipaddress.ip_network("10.2.0.0/16"), ipaddress.ip_network("10.3.0.0/16"))
OUTPUTS_FOR_INTEGRATION = (
    "network_id",
    "region",
    "gateway_ip",
    "kubernetes_version",
    "subnet_cidr",
    "integration_subnet_cidr",
)


def run_tofu(stack: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run tofu in a stack directory, or skip when tofu is not installed."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [tofu, f"-chdir={stack}", *args], capture_output=True, text=True, check=False
    )


def run_module_tests(module: str) -> subprocess.CompletedProcess[str]:
    """Initialise a module without backend and run its tofu tests."""
    stack = MODULES_DIR / module
    init = run_tofu(stack, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    return run_tofu(stack, "test")


def test_cluster_rejects_wide_api_cidrs() -> None:
    """0.0.0.0/0, a /16, a bare IP, host bits and an empty list fail."""
    result = run_module_tests("cluster")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "6 passed" in result.stdout


def test_network_rejects_overlap() -> None:
    """A contained integration range and an MKS-internal range fail."""
    result = run_module_tests("network")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "3 passed" in result.stdout


@pytest.mark.parametrize("env", ENVS)
def test_envs_validate(env: str) -> None:
    """Each root initialises without backend and validates."""
    stack = PAD_C_DIR / "envs" / env
    init = run_tofu(stack, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(stack, "validate")
    assert result.returncode == 0, result.stdout + result.stderr


def env_cidrs() -> list[ipaddress.IPv4Network]:
    """Read the subnet and integration CIDRs from the three root main.tf files."""
    cidrs = []
    for env in ENVS:
        text = (PAD_C_DIR / "envs" / env / "main.tf").read_text()
        found = re.findall(r'^\s*(?:integration_)?subnet_cidr\s*=\s*"([^"]+)"', text, re.MULTILINE)
        assert len(found) == 2, (env, found)
        cidrs.extend(ipaddress.IPv4Network(cidr) for cidr in found)
    return cidrs


def test_env_ranges_do_not_overlap() -> None:
    """No two env ranges overlap and none touches the MKS-internal ranges."""
    cidrs = env_cidrs()
    assert len(cidrs) == 6
    overlaps = [(a, b) for i, a in enumerate(cidrs) for b in cidrs[i + 1 :] if a.overlaps(b)]
    assert not overlaps, overlaps
    internal = [cidr for cidr in cidrs if any(cidr.overlaps(mks) for mks in MKS_INTERNAL)]
    assert not internal, internal


@pytest.mark.parametrize("env", ENVS)
def test_env_outputs_serve_pad_d(env: str) -> None:
    """The root exposes the six outputs that the integration cluster needs."""
    text = (PAD_C_DIR / "envs" / env / "outputs.tf").read_text()
    names = set(re.findall(r'^output "(\w+)"', text, re.MULTILINE))
    assert set(OUTPUTS_FOR_INTEGRATION) <= names


def test_atlantis_may_be_absent() -> None:
    """With atlantis_cidr null the API list holds the gateway and break-glass only."""
    stack = PAD_C_DIR / "envs" / "dev"
    init = run_tofu(stack, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(stack, "test")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout


def test_access_validates() -> None:
    """The access root initialises without backend and validates."""
    stack = PAD_C_DIR / "access"
    init = run_tofu(stack, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(stack, "validate")
    assert result.returncode == 0, result.stdout + result.stderr


def test_access_grants_least_privilege() -> None:
    """Plan reads plus two refresh POSTs, apply attaches only, env and bucket gate."""
    stack = PAD_C_DIR / "access"
    init = run_tofu(stack, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(stack, "test")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "4 passed" in result.stdout
