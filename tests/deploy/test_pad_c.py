"""Tests for the pad C OpenTofu modules."""

import ipaddress
import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass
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


STACK_REL = Path("deploy") / "opentofu" / "ovhcloud"
ACCESS_KEYS = (
    "TF_VAR_vrack_id",
    "OVH_PLAN_CLIENT_ID",
    "OVH_PLAN_CLIENT_SECRET",
    "OVH_APPLY_CLIENT_ID",
    "OVH_APPLY_CLIENT_SECRET",
)
PLAN_S3_KEYS = ("PADC_PLAN_S3_ACCESS_KEY_ID", "PADC_PLAN_S3_SECRET_ACCESS_KEY")
BOOTSTRAP_KEYS = ("PADC_APPLY_S3_ACCESS_KEY_ID", "PADC_APPLY_S3_SECRET_ACCESS_KEY", "TF_VAR_state_bucket")
STUB_TOFU = """for a in "$@"; do echo "$a" >> "$LOG"; done
echo "service_name=$TF_VAR_service_name" >> "$LOG"
if [ "$1 $2" = "output -raw" ]; then
  case "$3" in plan_s3_*) [ -n "$PLAN_S3_NULL" ] && exit 1;; esac
  printf 'fake-%s' "$3"
fi
exit 0
"""


@dataclass(frozen=True)
class Sandbox:
    """A copy of the Justfile with a tmp HOME and a stub tofu on PATH."""

    root: Path

    @property
    def cfg(self) -> Path:
        """Return the config directory under the tmp HOME."""
        return self.root / ".config" / "srdp-hhs"

    @property
    def log(self) -> list[str]:
        """Return the lines the stub tofu logged."""
        path = self.root / "log"
        return path.read_text().splitlines() if path.exists() else []

    def write_secrets(self, name: str, lines: str) -> Path:
        """Write a secrets file with mode 600 and return its path."""
        path = self.cfg / name
        path.write_text(lines)
        path.chmod(0o600)
        return path

    def just(self, *args: str, plan_s3_null: bool = False) -> subprocess.CompletedProcess[str]:
        """Run just in the sandbox and return the result."""
        env = {
            **os.environ,
            "HOME": str(self.root),
            "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}",
            "LOG": str(self.root / "log"),
            "PLAN_S3_NULL": "1" if plan_s3_null else "",
        }
        # Fixed argv, no shell: every argument comes from this test module.
        return subprocess.run(  # noqa: S603
            ["just", *args],  # noqa: S607
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )


@pytest.fixture
def sandbox(tmp_path: Path) -> Sandbox:
    """Build a sandbox with the stack directories and a stub tofu."""
    if shutil.which("just") is None:
        pytest.skip("needs just")
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    for sub in ("bootstrap", "pad-c/access", "pad-c/envs/dev"):
        (tmp_path / STACK_REL / sub).mkdir(parents=True)
    (tmp_path / STACK_REL / "secrets.sh").touch()
    (tmp_path / ".config" / "srdp-hhs").mkdir(parents=True)
    stub = tmp_path / "tofu"
    stub.write_text(f"#!/bin/sh\n{STUB_TOFU}")
    stub.chmod(0o755)
    return Sandbox(tmp_path)


def key_lines(path: Path, key: str) -> list[str]:
    """Return the lines of a secrets file that set a key."""
    return [line for line in path.read_text().splitlines() if line.startswith(f"{key}=")]


def test_bootstrap_keeps_pad_b_state(sandbox: Sandbox) -> None:
    """Without a project the bootstrap keeps the pad B state path and reconfigures."""
    result = sandbox.just("prod-bootstrap")
    assert result.returncode == 0, result.stderr
    assert f"-backend-config=path={sandbox.cfg}/ovhcloud-bootstrap.tfstate" in sandbox.log
    assert "-reconfigure" in sandbox.log


def test_padc_bootstrap_has_own_state(sandbox: Sandbox) -> None:
    """A project gets its own state file and loads its secrets with set -a."""
    sandbox.write_secrets("ovhcloud-dev.secrets", "TF_VAR_service_name=test-project\n")
    result = sandbox.just("prod-bootstrap", "srdp-hhs-dev")
    assert result.returncode == 0, result.stderr
    assert f"-backend-config=path={sandbox.cfg}/ovhcloud-bootstrap-srdp-hhs-dev.tfstate" in sandbox.log
    assert not [line for line in sandbox.log if line.endswith("/ovhcloud-bootstrap.tfstate")]
    assert "service_name=test-project" in sandbox.log


def test_padc_bootstrap_writes_state_bucket(sandbox: Sandbox) -> None:
    """The recipe writes each key once, keeps other keys and writes the backend file."""
    secrets = sandbox.write_secrets(
        "ovhcloud-dev.secrets",
        "TF_VAR_service_name=test-project\nTF_VAR_break_glass_cidr=203.0.113.7/32\nTF_VAR_state_bucket=old\n",
    )
    result = sandbox.just("padc-bootstrap", "dev")
    assert result.returncode == 0, result.stderr
    for key in BOOTSTRAP_KEYS:
        assert len(key_lines(secrets, key)) == 1, key
    assert key_lines(secrets, "TF_VAR_state_bucket") == ["TF_VAR_state_bucket=fake-state_bucket"]
    assert key_lines(secrets, "TF_VAR_break_glass_cidr") == ["TF_VAR_break_glass_cidr=203.0.113.7/32"]
    backend = sandbox.cfg / "ovhcloud-dev-backend.hcl"
    assert 'bucket = "fake-state_bucket"' in backend.read_text()
    assert stat.S_IMODE(backend.stat().st_mode) == 0o600
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o600
    assert "fake-state_access_key_id" not in result.stdout + result.stderr


def test_padc_access_keeps_other_keys(sandbox: Sandbox) -> None:
    """Access writes its keys once, keeps the break-glass key and loads secrets with set -a."""
    sandbox.write_secrets("ovhcloud-admin.secrets", "")
    secrets = sandbox.write_secrets(
        "ovhcloud-dev.secrets",
        "TF_VAR_service_name=test-project\nTF_VAR_break_glass_cidr=203.0.113.7/32\nOVH_PLAN_CLIENT_ID=old\n",
    )
    result = sandbox.just("padc-access", "dev")
    assert result.returncode == 0, result.stderr
    assert "service_name=test-project" in sandbox.log
    assert key_lines(secrets, "TF_VAR_break_glass_cidr") == ["TF_VAR_break_glass_cidr=203.0.113.7/32"]
    for key in (*ACCESS_KEYS, *PLAN_S3_KEYS):
        assert len(key_lines(secrets, key)) == 1, key
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o600


def test_padc_access_without_plan_s3_user(sandbox: Sandbox) -> None:
    """With null plan S3 outputs the recipe succeeds and writes the other keys."""
    sandbox.write_secrets("ovhcloud-admin.secrets", "")
    secrets = sandbox.write_secrets(
        "ovhcloud-dev.secrets", "TF_VAR_service_name=test-project\nPADC_PLAN_S3_ACCESS_KEY_ID=kept\n"
    )
    result = sandbox.just("padc-access", "dev", plan_s3_null=True)
    assert result.returncode == 0, result.stderr
    for key in ACCESS_KEYS:
        assert len(key_lines(secrets, key)) == 1, key
    assert key_lines(secrets, "PADC_PLAN_S3_ACCESS_KEY_ID") == ["PADC_PLAN_S3_ACCESS_KEY_ID=kept"]
    assert not key_lines(secrets, "PADC_PLAN_S3_SECRET_ACCESS_KEY")


@pytest.mark.parametrize("recipe", ["padc-plan", "padc-apply", "padc-access", "padc-bootstrap", "padc-use-kubeconfig"])
def test_padc_recipe_rejects_unknown_env(sandbox: Sandbox, recipe: str) -> None:
    """An env outside dev, stage and prod stops the recipe before tofu runs."""
    result = sandbox.just(recipe, "test")
    assert result.returncode != 0
    assert not sandbox.log


@pytest.mark.parametrize("recipe", ["padc-access", "padc-bootstrap", "padc-use-kubeconfig", "prod-bootstrap"])
def test_padc_recipes_write_private_files(recipe: str) -> None:
    """Each recipe that writes state or keys sets umask 077."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    shown = subprocess.run([just, "--show", recipe], cwd=REPO_ROOT, capture_output=True, text=True, check=True)  # noqa: S603
    assert "umask 077" in shown.stdout
