"""Tests for the pad C OpenTofu modules."""

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULES_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "pad-c" / "modules"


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
