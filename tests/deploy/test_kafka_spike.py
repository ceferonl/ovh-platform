"""Check the managed Kafka spike (#165) OpenTofu roots and recipes offline, without credentials."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

# `tofu init` writes .terraform into a directory of the repo, so the tofu tests share one
# pytest-xdist worker (`--dist loadgroup` in CI).
pytestmark = pytest.mark.xdist_group("tofu")

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "kafka-spike"
ACCESS_DIR = SPIKE_DIR / "access"
STATE_DIR = "$cfg"


def run_tofu(stack: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run tofu in a stack directory, or skip when tofu is not installed."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [tofu, f"-chdir={stack}", *args], capture_output=True, text=True, check=False
    )


def run_just(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a just command in the repo root, or skip when just is not installed."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [just, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False, env=env
    )


def write_secrets(home: Path, dev_project: str, spike_lines: str) -> dict[str, str]:
    """Write dummy dev and spike secrets under a fake HOME and return the environment."""
    cfg = home / ".config" / "srdp-hhs"
    cfg.mkdir(parents=True)
    (cfg / "ovhcloud-dev.secrets").write_text(f"TF_VAR_service_name={dev_project}\n")
    (cfg / "ovhcloud-kafka-spike.secrets").write_text(spike_lines)
    (cfg / "ovhcloud-admin.secrets").write_text("OVH_CLIENT_ID=x\nOVH_CLIENT_SECRET=y\n")
    return {**os.environ, "HOME": str(home), "PATH": os.environ["PATH"]}


def test_policy_binds_only_spike_client() -> None:
    """The access root has one policy, on the demo project, for the spike client only."""
    text = (ACCESS_DIR / "main.tf").read_text()
    assert text.count('resource "ovh_iam_policy"') == 1
    assert re.findall(r"identities\s*=\s*\[([^\]]*)\]", text) == ["ovh_me_api_oauth2_client.kafka_spike.identity"]
    assert re.search(r"resources\s*=\s*\[local\.demo_project_urn\]", text)


def test_access_refuses_dev_project(tmp_path: Path) -> None:
    """kafka-spike-access exits 1 with refuse when the demo ID equals the dev ID."""
    env = write_secrets(tmp_path, "same-project", "TF_VAR_service_name=same-project\nTF_VAR_client_cidr=192.0.2.1/32\n")
    result = run_just("kafka-spike-access", env=env)
    assert result.returncode == 1
    assert "refuse" in result.stderr


def test_access_needs_client_cidr(tmp_path: Path) -> None:
    """kafka-spike-access exits 1 when TF_VAR_client_cidr is missing."""
    env = write_secrets(tmp_path, "dev-project", "TF_VAR_service_name=demo-project\n")
    result = run_just("kafka-spike-access", env=env)
    assert result.returncode == 1
    assert "TF_VAR_client_cidr" in result.stderr


def test_spike_state_is_private() -> None:
    """kafka-spike-access uses umask 077 and its state under ~/.config/srdp-hhs."""
    shown = run_just("--show", "kafka-spike-access").stdout
    assert "umask 077" in shown
    assert f"path={STATE_DIR}/ovhcloud-kafka-spike-access.tfstate" in shown


def test_spike_tofu_state_is_private() -> None:
    """_kafka-spike-tofu uses umask 077 and its state under ~/.config/srdp-hhs."""
    shown = run_just("--show", "_kafka-spike-tofu").stdout
    assert "umask 077" in shown
    assert f"path={STATE_DIR}/ovhcloud-kafka-spike.tfstate" in shown


def test_kafka_spike_tofu_tests_pass() -> None:
    """Tofu test passes on the spike root and on its access root."""
    for stack, passed in ((SPIKE_DIR, 12), (ACCESS_DIR, 1)):
        init = run_tofu(stack, "init", "-backend=false", "-input=false")
        assert init.returncode == 0, init.stderr
        result = run_tofu(stack, "test")
        assert result.returncode == 0, result.stdout + result.stderr
        assert re.search(rf"\b{passed} passed\b", result.stdout), result.stdout
