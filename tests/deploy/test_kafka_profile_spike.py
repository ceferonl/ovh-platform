"""Check the Strimzi profile spike (#394) OpenTofu root offline, without credentials."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

# `tofu init` writes .terraform into a directory of the repo, so the tofu tests share one
# pytest-xdist worker (`--dist loadgroup` in CI).
pytestmark = pytest.mark.xdist_group("tofu")

REPO_ROOT = Path(__file__).resolve().parents[2]
PROFILE_SPIKE_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "kafka-profile-spike"
TFTEST_RUNS = 6


def run_tofu(stack: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run tofu in a stack directory, or skip when tofu is not installed."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [tofu, f"-chdir={stack}", *args], capture_output=True, text=True, check=False
    )


def test_kafka_profile_spike_tofu_tests_pass() -> None:
    """Tofu test passes for the kafka-profile-spike root with mock providers."""
    init = run_tofu(PROFILE_SPIKE_DIR, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(PROFILE_SPIKE_DIR, "test")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(rf"\b{TFTEST_RUNS} passed\b", result.stdout), result.stdout


def test_profile_spike_backend_is_local() -> None:
    """versions.tf has a local backend without a path."""
    text = (PROFILE_SPIKE_DIR / "versions.tf").read_text()
    assert re.search(r'backend\s+"local"\s*\{\s*\}', text)
