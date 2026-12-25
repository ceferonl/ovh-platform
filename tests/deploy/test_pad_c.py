"""Tests for the pad C OpenTofu modules."""

import ipaddress
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from srdp.setup.local_secrets import load_secrets
from srdp.setup.okms_secrets import LAKE_SERVICES, SKIPPED_SECRETS

# `tofu init` writes .terraform into a directory of the repo, so the tofu tests share one
# pytest-xdist worker (`--dist loadgroup` in CI).
pytestmark = pytest.mark.xdist_group("tofu")

REPO_ROOT = Path(__file__).resolve().parents[2]
PAD_C_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "lakehouse"
MODULES_DIR = PAD_C_DIR / "modules"
ENVS = ("dev", "stage", "prod")
GITOPS_DIR = REPO_ROOT / "deploy" / "gitops" / "clusters" / "ovhcloud"
PROTECTED_BUCKETS = (
    "module.storage.ovh_cloud_storage_object_bucket.ducklake",
    "module.storage_per_service.ovh_cloud_storage_object_bucket.lake",
)
SHARED_KEY_OUTPUTS = tuple(
    f"ducklake_{role}_{part}" for role in ("writer", "reader") for part in ("access_key_id", "secret_access_key")
)
OPENTOFU_SECRETS = frozenset({"srdp-postgres", "srdp-ducklake-s3-writer", "srdp-ducklake-s3-reader"})
MKS_INTERNAL = (ipaddress.ip_network("10.2.0.0/16"), ipaddress.ip_network("10.3.0.0/16"))
SHARED_OUTPUTS = ("network_id", "region", "gateway_ip", "kubernetes_version", "subnet_cidr")
OUTPUTS_FOR_INTEGRATION = {
    "dev": (*SHARED_OUTPUTS, "vlan_id", "integration_range", "integration_gateway_ip", "integration_pool"),
    "stage": (*SHARED_OUTPUTS, "integration_subnet_cidr"),
    "prod": (*SHARED_OUTPUTS, "integration_subnet_cidr"),
}


def run_tofu(stack: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run tofu in a stack directory, or skip when tofu is not installed."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [tofu, f"-chdir={stack}", *args], capture_output=True, text=True, check=False
    )


def run_module_tests(module: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Initialise a module without backend and run its tofu tests."""
    stack = MODULES_DIR / module
    init = run_tofu(stack, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    return run_tofu(stack, "test", *args)


def split_test_runs(stdout: str) -> dict[str, str]:
    """Split the output of `tofu test -verbose` into the text of each run, by run name."""
    parts = re.split(r'^\s*run "([^"]+)"\.\.\. ', stdout, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def test_cluster_rejects_wide_api_cidrs() -> None:
    """0.0.0.0/0, a /16, a bare IP, host bits and an empty list fail."""
    result = run_module_tests("cluster")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b6 passed\b", result.stdout)


def test_postgres_module_tests_pass() -> None:
    """The postgres module tests pass: private ranges only, and the admin password run."""
    result = run_module_tests("postgres")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b6 passed\b", result.stdout)


def test_secrets_module_tests_pass() -> None:
    """The secrets module outputs five paths, or three without DuckLake S3 keys."""
    result = run_module_tests("secrets")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b8 passed\b", result.stdout)


def test_secrets_output_is_sensitive() -> None:
    """The secrets module has one output, secrets, and it is sensitive."""
    text = (MODULES_DIR / "secrets" / "outputs.tf").read_text()
    assert re.findall(r'^output "(\w+)"', text, re.MULTILINE) == ["secrets"]
    assert re.search(r"sensitive\s*=\s*true", text)


def test_secrets_module_has_toml_keys() -> None:
    """Every secrets.toml key of the OpenTofu secrets is in the module."""
    text = (MODULES_DIR / "secrets" / "main.tf").read_text()
    for entry in load_secrets():
        if entry.secret in OPENTOFU_SECRETS:
            assert f'"{entry.secret}"' in text, f"secret {entry.secret} is not in the module"
            assert f'"{entry.key}"' in text or re.search(rf"\b{re.escape(entry.key)}\s*=", text), (
                f"key {entry.key} of {entry.secret} is not in the module"
            )


def test_okms_secrets_skips_opentofu_secrets() -> None:
    """okms_secrets skips the OpenTofu secrets, srdp-garage and the key of the backup bucket."""
    assert SKIPPED_SECRETS - {"srdp-garage", "srdp-backup-s3-writer"} == OPENTOFU_SECRETS


def test_flux_module_points_at_leaf() -> None:
    """The flux module plans the leaf path, the token Secret, TUF_ROOT and rejects a non-leaf path."""
    result = run_module_tests("flux")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b5 passed\b", result.stdout)


def test_public_lb_module_tests_pass() -> None:
    """The public-lb module puts a Floating IP on the VIP and every node on the NodePorts with a PROXY header."""
    result = run_module_tests("public-lb")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b12 passed\b", result.stdout)


def test_storage_per_service_module() -> None:
    """Each service has its own user, key and policy on its own layers, and a separate user owns the bucket."""
    result = run_module_tests("storage-per-service")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b10 passed\b", result.stdout)


@pytest.mark.parametrize("env", ENVS)
def test_env_calls_public_lb_module(env: str) -> None:
    """Each root puts the public load balancer on the subnet and the nodes of its own network."""
    text = (PAD_C_DIR / "envs" / env / "main.tf").read_text()
    block = re.search(r'module "public_lb" \{(.*?)\n\}', text, re.DOTALL)
    assert block, f"envs/{env}/main.tf has no module public_lb"
    assert re.search(r'source\s*=\s*"\.\./\.\./modules/public-lb"', block.group(1))
    assert re.search(r"network_id\s*=\s*module\.network\.network_id", block.group(1))
    assert re.search(r"subnet_id\s*=\s*module\.network\.subnet_id", block.group(1))
    assert re.search(r"node_addresses\s*=\s*(local\.node_addresses|sort\(flatten)", block.group(1))
    assert "data.kubernetes_nodes.all.nodes" in text
    assert '"InternalIP"' in text
    assert re.search(r'^data "kubernetes_nodes" "all" \{\}$', text, re.MULTILINE), (
        "the node list must not wait on the cluster"
    )


@pytest.mark.parametrize("env", ENVS)
def test_env_chart_values_get_lb_and_subnet(env: str) -> None:
    """The chart values of each root carry the Floating IP and the subnet CIDR, for Traefik."""
    text = (PAD_C_DIR / "envs" / env / "main.tf").read_text()
    assert re.search(r"public_ip\s*=\s*module\.public_lb\.floating_ip", text)
    assert re.search(r"subnet_cidr\s*=\s*module\.network\.subnet_cidr", text)


@pytest.mark.parametrize("env", ENVS)
def test_env_flux_path_is_own_leaf(env: str) -> None:
    """Each root points infra and apps at the folders of its own leaf, and those folders exist."""
    text = (PAD_C_DIR / "envs" / env / "main.tf").read_text()
    paths = re.findall(r'\bpath\s*=\s*"([^"]+)"', text)
    assert paths == [f"deploy/gitops/clusters/ovhcloud/{env}/infra", f"deploy/gitops/clusters/ovhcloud/{env}/apps"]
    assert all((REPO_ROOT / p / "kustomization.yaml").is_file() for p in paths)


@pytest.mark.parametrize("env", ENVS)
def test_env_calls_secrets_module(env: str) -> None:
    """Each root calls the secrets module without okms_id."""
    text = (PAD_C_DIR / "envs" / env / "main.tf").read_text()
    block = re.search(r'module "secrets" \{(.*?)\n\}', text, re.DOTALL)
    assert block, f"envs/{env}/main.tf has no module secrets"
    assert re.search(r'source\s*=\s*"\.\./\.\./modules/secrets"', block.group(1))
    assert not re.search(r"\bokms_id\s*=", block.group(1))


@pytest.mark.parametrize("env", ENVS)
def test_env_manages_no_okms_secret(env: str) -> None:
    """Each root only forgets its old OKMS secrets and has one sensitive output okms_secrets."""
    text = "\n".join(p.read_text() for p in sorted((PAD_C_DIR / "envs" / env).glob("*.tf")))
    assert 'resource "ovh_okms_secret"' not in text
    for address in ("module.secrets.ovh_okms_secret.this", "ovh_okms_secret.mesh_routes"):
        assert re.search(
            rf"removed \{{\s*from\s*=\s*{re.escape(address)}\s*lifecycle \{{\s*destroy\s*=\s*false\s*\}}\s*\}}", text
        ), address
    block = re.search(r'output "okms_secrets" \{.*?\n\}', text, re.DOTALL)
    assert block is not None
    assert re.search(r"sensitive\s*=\s*true", block.group())


def hcl_block(env: str, file: str, header: str) -> str:
    """Return the top-level block of a root file that starts with the header."""
    text = (PAD_C_DIR / "envs" / env / file).read_text()
    block = re.search(rf"^{re.escape(header)} \{{.*?\n\}}", text, re.DOTALL | re.MULTILINE)
    assert block, f"envs/{env}/{file} has no {header}"
    return block.group()


@pytest.mark.parametrize("env", ENVS)
def test_env_lake_prefix_matches_leaf(env: str) -> None:
    """The lake prefix of each root is the DuckLake S3 prefix of its GitOps leaf."""
    values = (GITOPS_DIR / env / "apps" / "srdp-values.yaml").read_text()
    (prefix,) = re.findall(r"ducklakeStorage:\s*\n\s*s3:\s*\n\s*prefix: (\S+)", values)
    module = hcl_block(env, "main.tf", 'module "storage_per_service"')
    assert re.search(rf'lake_prefix\s*=\s*"{prefix}"', module)
    assert re.search(rf'value\s*=\s*"{prefix}"', hcl_block(env, "outputs.tf", 'output "lake_prefix"'))


@pytest.mark.parametrize("env", ENVS)
def test_chart_reads_lake_bucket(env: str) -> None:
    """The chart gets the bucket with one S3 key per service."""
    block = hcl_block(env, "main.tf", 'module "secrets"')
    assert re.search(r"ducklake_bucket\s*=\s*module\.storage_per_service\.bucket\b", block)


@pytest.mark.parametrize("env", ENVS)
def test_env_service_secrets_need_only_storage(env: str) -> None:
    """The service secrets come from the storage module alone and are sensitive."""
    block = hcl_block(env, "outputs.tf", 'output "lake_service_secrets"')
    assert set(re.findall(r"\bmodule\.(\w+)\.", block)) == {"storage_per_service"}
    assert re.search(r"sensitive\s*=\s*true", block)


@pytest.mark.parametrize("env", ENVS)
def test_env_owner_key_stays_out_of_okms(env: str) -> None:
    """No root puts the key of the bucket owner in a Secret Manager path."""
    assert "owner_" not in (PAD_C_DIR / "envs" / env / "main.tf").read_text()
    for name in ("okms_secrets", "lake_service_secrets"):
        assert "owner_" not in hcl_block(env, "outputs.tf", f'output "{name}"')


def test_only_dev_keeps_shared_keys() -> None:
    """Only dev keeps the shared storage module and its writer and reader outputs."""
    for env in ENVS:
        main = (PAD_C_DIR / "envs" / env / "main.tf").read_text()
        outputs = (PAD_C_DIR / "envs" / env / "outputs.tf").read_text()
        names = set(re.findall(r'^output "(\w+)"', outputs, re.MULTILINE))
        shared = {*SHARED_KEY_OUTPUTS, "ducklake_bucket"}
        assert ('module "storage" {' in main) is (env == "dev"), env
        assert names & shared == (shared if env == "dev" else set()), env


@pytest.mark.parametrize("env", ["dev"])
def test_env_maps_ducklake_roles(env: str) -> None:
    """Dev maps every writer and reader S3 key to the same role of the storage module."""
    text = (PAD_C_DIR / "envs" / env / "main.tf").read_text()
    block = re.search(r'module "secrets" \{(.*?)\n\}', text, re.DOTALL)
    assert block, f"envs/{env}/main.tf has no module secrets"
    pattern = r"(writer|reader)_(access_key_id|secret_access_key)\s*=\s*module\.storage\.ducklake_\1_\2\b"
    assert len(re.findall(pattern, block.group(1))) == 4


def test_network_rejects_overlap() -> None:
    """A contained integration range and an MKS-internal range fail."""
    result = run_module_tests("network")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b6 passed\b", result.stdout)


def test_mesh_router_checks_inputs() -> None:
    """A default route, no routes and a public interface fail."""
    result = run_module_tests("mesh-router")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b13 passed\b", result.stdout)


def test_mesh_router_new_user_data_replaces() -> None:
    """A new user_data plans a replace of the router VM, the same user_data does not."""
    result = run_module_tests("mesh-router", "-verbose", "-no-color")
    assert result.returncode == 0, result.stdout + result.stderr
    runs = split_test_runs(result.stdout)
    replaced = "ovh_cloud_instance.this will be replaced"
    assert replaced in runs["new_user_data_replaces_router"]
    assert replaced not in runs["same_user_data_keeps_router"]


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
        assert len(found) == (1 if env == "dev" else 2), (env, found)
        cidrs.extend(ipaddress.IPv4Network(cidr) for cidr in found)
    return cidrs


def test_env_ranges_do_not_overlap() -> None:
    """No two env ranges overlap and none touches the MKS-internal ranges."""
    cidrs = env_cidrs()
    assert len(cidrs) == 5
    overlaps = [(a, b) for i, a in enumerate(cidrs) for b in cidrs[i + 1 :] if a.overlaps(b)]
    assert not overlaps, overlaps
    internal = [cidr for cidr in cidrs if any(cidr.overlaps(mks) for mks in MKS_INTERNAL)]
    assert not internal, internal


@pytest.mark.parametrize("env", ENVS)
def test_env_outputs_serve_pad_d(env: str) -> None:
    """The root exposes the outputs that the integration cluster needs."""
    text = (PAD_C_DIR / "envs" / env / "outputs.tf").read_text()
    names = set(re.findall(r'^output "(\w+)"', text, re.MULTILINE))
    assert set(OUTPUTS_FOR_INTEGRATION[env]) <= names


def test_dev_pool_leaves_integration_quarter() -> None:
    """The dev root text pins the pool start at host 2 and its end at the end of the third quarter."""
    text = (PAD_C_DIR / "envs" / "dev" / "main.tf").read_text()
    assert "start = cidrhost(local.subnet_cidr, 2)" in text
    assert "end   = cidrhost(cidrsubnet(local.subnet_cidr, 2, 2), -2)" in text


def test_dev_postgres_has_replication_user() -> None:
    """lakehouse/envs/dev makes hr_cdc with the role replication."""
    text = (PAD_C_DIR / "envs" / "dev" / "main.tf").read_text()
    block = re.search(r'resource "ovh_cloud_project_database_postgresql_user" "hr_cdc" \{(.*?)\n\}', text, re.DOTALL)
    assert block, "envs/dev/main.tf has no user hr_cdc"
    assert re.search(r"cluster_id\s*=\s*module\.postgres\.cluster_id\b", block.group(1))
    assert re.search(r'\bname\s*=\s*"hr_cdc"', block.group(1))
    assert re.search(r'\broles\s*=\s*\["replication"\]', block.group(1))


def test_dev_root_tests_pass() -> None:
    """The atlantis, mesh and network runs of the dev root pass offline."""
    stack = PAD_C_DIR / "envs" / "dev"
    init = run_tofu(stack, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(stack, "test")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b10 passed\b", result.stdout)


def test_access_validates() -> None:
    """The access root initialises without backend and validates."""
    stack = PAD_C_DIR / "access"
    init = run_tofu(stack, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(stack, "validate")
    assert result.returncode == 0, result.stdout + result.stderr


def test_access_grants_least_privilege() -> None:
    """Plan reads plus two refresh POSTs, apply attaches only, env, bucket, demo and ops LB gates."""
    stack = PAD_C_DIR / "access"
    init = run_tofu(stack, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(stack, "test")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b19 passed\b", result.stdout)


STACK_REL = Path("deploy") / "opentofu" / "ovhcloud"
ACCESS_KEYS = (
    "TF_VAR_vrack_id",
    "TF_VAR_okms_id",
    "OVH_PLAN_CLIENT_ID",
    "OVH_PLAN_CLIENT_SECRET",
    "OVH_APPLY_CLIENT_ID",
    "OVH_APPLY_CLIENT_SECRET",
    "OKMS_ID",
    "OKMS_REST_ENDPOINT",
    "TF_VAR_eso_okms_token",
)
PLAN_S3_KEYS = ("PADC_PLAN_S3_ACCESS_KEY_ID", "PADC_PLAN_S3_SECRET_ACCESS_KEY")
BOOTSTRAP_KEYS = ("PADC_APPLY_S3_ACCESS_KEY_ID", "PADC_APPLY_S3_SECRET_ACCESS_KEY", "TF_VAR_state_bucket")
PLAN_ID, PLAN_S3 = "plan-id", "plan-s3"
APPLY_ID, APPLY_S3 = "apply-id", "apply-s3"
KEYED_SECRETS = (
    "TF_VAR_service_name=test-project\n"
    f"OVH_PLAN_CLIENT_ID={PLAN_ID}\nOVH_PLAN_CLIENT_SECRET=plan-secret\n"
    f"OVH_APPLY_CLIENT_ID={APPLY_ID}\nOVH_APPLY_CLIENT_SECRET=apply-secret\n"
    f"PADC_PLAN_S3_ACCESS_KEY_ID={PLAN_S3}\nPADC_PLAN_S3_SECRET_ACCESS_KEY=plan-s3-secret\n"
    f"PADC_APPLY_S3_ACCESS_KEY_ID={APPLY_S3}\nPADC_APPLY_S3_SECRET_ACCESS_KEY=apply-s3-secret\n"
)
AMBIENT = {
    "OVH_CONSUMER_KEY": "ambient",
    "OVH_ACCESS_TOKEN": "ambient",
    "AWS_PROFILE": "ambient",
    "AWS_ACCESS_KEY_ID": "ambient-s3",
}
STUB_TOFU = """for a in "$@"; do echo "$a" >> "$LOG"; done
echo "service_name=$TF_VAR_service_name" >> "$LOG"
echo "call=$1 client=$OVH_CLIENT_ID aws=$AWS_ACCESS_KEY_ID tfenv=$TF_VAR_env" \
  "other=$OVH_PLAN_CLIENT_ID|$OVH_APPLY_CLIENT_ID|$PADC_PLAN_S3_ACCESS_KEY_ID|$PADC_APPLY_S3_ACCESS_KEY_ID" \
  "ambient=$OVH_CONSUMER_KEY$OVH_ACCESS_TOKEN$AWS_PROFILE" >> "$LOG"
[ "$1" = "$TOFU_FAIL" ] && exit 1
[ "$1" = state ] && [ -n "$STATE_LIST" ] && printf '%s\n' "$STATE_LIST"
[ "$1" = state ] && [ -n "$STATE_MISSING" ] && { echo "Error: No state file was found" >&2; exit 1; }
[ "$1" = show ] && printf '%s' "${PLAN_JSON:-{\\}}"
if [ "$1 $2" = "output -raw" ]; then
  case "$3" in plan_s3_*) [ -n "$PLAN_S3_NULL" ] && exit 1;; esac
  printf 'fake-%s' "$3"
fi
if [ "$1 $2 $3" = "output -json okms_secrets" ]; then
  [ -n "${TOFU_JSON+x}" ] || exit 1
  printf '%s' "$TOFU_JSON"
fi
if [ "$1 $2 $3" = "output -json lake_service_secrets" ]; then
  [ -n "${LAKE_JSON+x}" ] || exit 1
  printf '%s' "$LAKE_JSON"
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
        return self.root / ".config" / "platform"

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

    def calls(self, *names: str) -> list[dict[str, str]]:
        """Return the logged tofu calls of the given sub-commands as key-value maps."""
        parsed = [
            dict(part.split("=", 1) for part in line.split() if "=" in part)
            for line in self.log
            if line.startswith("call=")
        ]
        return [call for call in parsed if call["call"] in names]

    def just(
        self, *args: str, plan_s3_null: bool = False, extra_env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Run just in the sandbox and return the result."""
        env = {
            **os.environ,
            **(extra_env or {}),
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
    for sub in ("bootstrap", "lakehouse/access", "lakehouse/envs/dev"):
        (tmp_path / STACK_REL / sub).mkdir(parents=True)
    (tmp_path / STACK_REL / "secrets.sh").touch()
    (tmp_path / ".config" / "platform").mkdir(parents=True)
    stub = tmp_path / "tofu"
    stub.write_text(f"#!/bin/sh\n{STUB_TOFU}")
    stub.chmod(0o755)
    return Sandbox(tmp_path)


def key_lines(path: Path, key: str) -> list[str]:
    """Return the lines of a secrets file that set a key."""
    return [line for line in path.read_text().splitlines() if line.startswith(f"{key}=")]


def test_bootstrap_keeps_pad_b_state(sandbox: Sandbox) -> None:
    """Without a project the bootstrap keeps the pad B state path and reconfigures."""
    install_stub_uv(sandbox)
    result = sandbox.just("prod-bootstrap")
    assert result.returncode == 0, result.stderr
    assert f"-backend-config=path={sandbox.cfg}/ovhcloud-bootstrap.tfstate" in sandbox.log
    assert "-reconfigure" in sandbox.log


def test_padc_bootstrap_has_own_state(sandbox: Sandbox) -> None:
    """A project gets its own state file and loads its secrets with set -a."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)
    result = sandbox.just("prod-bootstrap", "platform-dev")
    assert result.returncode == 0, result.stderr
    assert f"-backend-config=path={sandbox.cfg}/ovhcloud-bootstrap-platform-dev.tfstate" in sandbox.log
    assert not [line for line in sandbox.log if line.endswith("/ovhcloud-bootstrap.tfstate")]
    assert "service_name=test-project" in sandbox.log


def test_padc_bootstrap_writes_state_bucket(sandbox: Sandbox) -> None:
    """The recipe writes each key once, keeps other keys and writes the backend file."""
    install_stub_uv(sandbox)
    secrets = sandbox.write_secrets(
        "ovhcloud-dev.secrets",
        f"{KEYED_SECRETS}TF_VAR_break_glass_cidr=203.0.113.7/32\nTF_VAR_state_bucket=old\n",
    )
    result = sandbox.just("padc-bootstrap", "dev")
    assert result.returncode == 0, result.stderr
    for key in BOOTSTRAP_KEYS:
        assert len(key_lines(secrets, key)) == 1, key
    assert key_lines(secrets, "TF_VAR_state_bucket") == ["TF_VAR_state_bucket=fake-state_bucket"]
    assert key_lines(secrets, "TF_VAR_break_glass_cidr") == ["TF_VAR_break_glass_cidr=203.0.113.7/32"]
    backend = sandbox.cfg / "ovhcloud-dev-backend.hcl"
    assert 'bucket = "fake-state_bucket"' in backend.read_text()
    assert f"-backend-config=path={sandbox.cfg}/ovhcloud-bootstrap-platform-dev.tfstate" in sandbox.log
    assert stat.S_IMODE(backend.stat().st_mode) == 0o600
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o600
    assert "fake-state_access_key_id" not in result.stdout + result.stderr


def test_padc_access_keeps_other_keys(sandbox: Sandbox) -> None:
    """Access writes its keys once, keeps the break-glass key and loads secrets with set -a."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-admin.secrets", "")
    secrets = sandbox.write_secrets(
        "ovhcloud-dev.secrets",
        "TF_VAR_service_name=test-project\nTF_VAR_vrack_id=pn-0000\nTF_VAR_break_glass_cidr=203.0.113.7/32\nOVH_PLAN_CLIENT_ID=old\n",
    )
    result = sandbox.just("padc-access", "dev")
    assert result.returncode == 0, result.stderr
    assert "service_name=test-project" in sandbox.log
    assert key_lines(secrets, "TF_VAR_break_glass_cidr") == ["TF_VAR_break_glass_cidr=203.0.113.7/32"]
    for key in (*ACCESS_KEYS, *PLAN_S3_KEYS):
        assert len(key_lines(secrets, key)) == 1, key
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o600
    assert not list(sandbox.cfg.glob("*.bak"))
    (plan,) = {line.removeprefix("-out=") for line in sandbox.log if line.endswith(".tfplan")}
    assert not Path(plan).parent.exists()


def test_padc_access_without_plan_s3_user(sandbox: Sandbox) -> None:
    """With null plan S3 outputs the recipe succeeds and writes the other keys."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-admin.secrets", "")
    secrets = sandbox.write_secrets(
        "ovhcloud-dev.secrets",
        "TF_VAR_service_name=test-project\nTF_VAR_vrack_id=pn-0000\nPADC_PLAN_S3_ACCESS_KEY_ID=kept\n",
    )
    result = sandbox.just("padc-access", "dev", plan_s3_null=True)
    assert result.returncode == 0, result.stderr
    for key in ACCESS_KEYS:
        assert len(key_lines(secrets, key)) == 1, key
    assert key_lines(secrets, "PADC_PLAN_S3_ACCESS_KEY_ID") == ["PADC_PLAN_S3_ACCESS_KEY_ID=kept"]
    assert not key_lines(secrets, "PADC_PLAN_S3_SECRET_ACCESS_KEY")


def test_padc_access_fails_on_plan_s3_error(sandbox: Sandbox) -> None:
    """With TF_VAR_state_bucket set, a failing plan S3 output fails the recipe."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-admin.secrets", "")
    sandbox.write_secrets(
        "ovhcloud-dev.secrets",
        "TF_VAR_service_name=test-project\nTF_VAR_vrack_id=pn-0000\nTF_VAR_state_bucket=test-bucket\n",
    )
    result = sandbox.just("padc-access", "dev", plan_s3_null=True)
    assert result.returncode != 0
    assert "plan S3 key follows" not in result.stdout
    assert "TF_VAR_state_bucket is set" in result.stderr


@pytest.mark.parametrize(
    "recipe", ["padc-plan", "padc-apply", "padc-access", "padc-bootstrap", "padc-use-kubeconfig", "padc-secrets"]
)
def test_padc_recipe_rejects_unknown_env(sandbox: Sandbox, recipe: str) -> None:
    """An env outside dev, stage and prod stops the recipe before tofu runs."""
    result = sandbox.just(recipe, "test")
    assert result.returncode != 0
    assert not sandbox.log


@pytest.mark.parametrize(
    "recipe", ["padc-access", "padc-bootstrap", "padc-use-kubeconfig", "prod-bootstrap", "padc-secrets"]
)
def test_padc_recipes_write_private_files(recipe: str) -> None:
    """Each recipe that writes state or keys sets umask 077."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    shown = subprocess.run([just, "--show", recipe], cwd=REPO_ROOT, capture_output=True, text=True, check=True)  # noqa: S603
    assert "umask 077" in shown.stdout


@pytest.mark.parametrize(
    ("recipe", "calls", "client", "aws"),
    [
        ("padc-plan", ("init", "plan"), PLAN_ID, PLAN_S3),
        ("padc-use-kubeconfig", ("init", "output"), PLAN_ID, PLAN_S3),
        ("padc-apply", ("init", "apply"), APPLY_ID, APPLY_S3),
        ("padc-bootstrap", ("init", "state", "plan", "show", "apply"), APPLY_ID, ""),
    ],
)
def test_padc_recipe_uses_its_account(
    sandbox: Sandbox, recipe: str, calls: tuple[str, ...], client: str, aws: str
) -> None:
    """Plan recipes carry the plan keys, apply recipes the apply keys, and no other keys or ambient ones."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)
    result = sandbox.just(recipe, "dev", extra_env=AMBIENT)
    assert result.returncode == 0, result.stderr
    seen = sandbox.calls(*calls)
    assert {call["call"] for call in seen} == set(calls)
    for call in seen:
        assert (call["client"], call["aws"]) == (client, aws), call
        assert call["other"] == "|||", call
        assert call["ambient"] == "", call


STUB_UV = """case "$*" in *srdp.setup.okms_secrets*) in=$(cat);; *) in=;; esac
echo "uv=$* client=$OVH_CLIENT_ID okms=$OKMS_ID" \
  "other=$OVH_PLAN_CLIENT_ID|$TF_VAR_eso_okms_token|$AWS_ACCESS_KEY_ID|$OVH_CONSUMER_KEY" \
  "ieso=$TF_VAR_integration_eso_okms_token" "${in:+stdin=$in}" >> "$LOG"
case "$*" in *srdp.setup.plan_guard*)
  [ -n "$GUARD_FAIL" ] && exit 1
  [ -n "$REAL_PY" ] && { shift 4; PYTHONPATH="$REAL_SRC" exec "$REAL_PY" -m "$@"; };;
esac
exit 0
"""
ESO_VALUE = "eso-token"
OKMS_SECRETS = f"OKMS_ID=okms-test\nOKMS_REST_ENDPOINT=https://okms.example\nTF_VAR_eso_okms_token={ESO_VALUE}\n"


CA_JSON = '{"srdp/postgres-ca":{"ca.crt":"fake-ca"}}'
LAKE_JSON = '{"srdp/srdp-ducklake-s3-hr":{"key-id":"fake-id","secret":"fake-lake-key"}}'
SECRET_OUTPUTS = {"TOFU_JSON": CA_JSON, "LAKE_JSON": LAKE_JSON}


def install_stub_uv(sandbox: Sandbox) -> None:
    """Put the stub uv on the sandbox PATH."""
    stub = sandbox.root / "uv"
    stub.write_text(f"#!/bin/sh\n{STUB_UV}")
    stub.chmod(0o755)


def test_padc_secrets_uses_apply_account(sandbox: Sandbox) -> None:
    """padc-secrets reads both outputs with the plan keys and writes with the apply keys, without leaking a value."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + OKMS_SECRETS)
    result = sandbox.just("padc-secrets", "dev", extra_env={**AMBIENT, **SECRET_OUTPUTS})
    assert result.returncode == 0, result.stderr
    reads = sandbox.calls("output")
    assert len(reads) == 2
    for read in reads:
        assert (read["client"], read["aws"], read["other"]) == (PLAN_ID, PLAN_S3, "|||")
        assert read["ambient"] == ""
    (line,) = [line for line in sandbox.log if "srdp.setup.okms_secrets" in line]
    args, _, stdin = line.partition(" stdin=")
    assert json.loads(stdin) == {**json.loads(CA_JSON), **json.loads(LAKE_JSON)}
    assert f"{sandbox.cfg}/ovhcloud-padc-dns.secrets" in args
    assert f"{sandbox.cfg}/entra.secrets" in args
    assert f"{sandbox.cfg}/entra-user.secrets" in args
    assert f"{sandbox.cfg}/dhi.secrets" in args
    assert "-m srdp.setup.okms_secrets dev " in args
    assert f"client={APPLY_ID} okms=okms-test other=||| ieso=" in args
    for value in ("fake-ca", "fake-lake-key"):
        assert value not in args + result.stdout + result.stderr


def test_secret_paths_env_is_apply_only(sandbox: Sandbox) -> None:
    """padc-secret-paths runs okms_paths with the apply account and no plan key or ESO token."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + OKMS_SECRETS)
    result = sandbox.just("padc-secret-paths", "dev", extra_env=AMBIENT)
    assert result.returncode == 0, result.stderr
    (line,) = [line for line in sandbox.log if "srdp.setup.okms_paths" in line]
    assert f"client={APPLY_ID} okms=okms-test other=||| ieso=" in line
    assert ESO_VALUE not in line + result.stdout + result.stderr


def test_padc_secrets_hides_integration_token(sandbox: Sandbox) -> None:
    """The okms_secrets module does not see the ESO token of the integration cluster."""
    install_stub_uv(sandbox)
    secrets = KEYED_SECRETS + OKMS_SECRETS + "TF_VAR_integration_eso_okms_token=eso-integration\n"
    sandbox.write_secrets("ovhcloud-dev.secrets", secrets)
    result = sandbox.just("padc-secrets", "dev", extra_env=SECRET_OUTPUTS)
    assert result.returncode == 0, result.stderr
    (line,) = [line for line in sandbox.log if "srdp.setup.okms_secrets" in line]
    assert "other=||| ieso= " in line + " "
    assert "eso-integration" not in line


@pytest.mark.parametrize("missing", ["TOFU_JSON", "LAKE_JSON"])
def test_padc_secrets_needs_output(sandbox: Sandbox, missing: str) -> None:
    """Without one of the two secret outputs the recipe fails before the module runs."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + OKMS_SECRETS)
    outputs = {name: value for name, value in SECRET_OUTPUTS.items() if name != missing}
    result = sandbox.just("padc-secrets", "dev", extra_env=outputs)
    assert result.returncode != 0
    assert not [line for line in sandbox.log if "srdp.setup.okms_secrets" in line]


def test_lake_service_names_agree() -> None:
    """The Python list, the OpenTofu module and the header of secrets.toml name the same services."""
    module = (REPO_ROOT / STACK_REL / "lakehouse/modules/storage-per-service/main.tf").read_text()
    block = re.search(r"^  services = \{\n(.*?)^  \}", module, re.MULTILINE | re.DOTALL)
    assert block
    assert sorted(re.findall(r'"([^"]+)"\s*=\s*\{', block.group(1))) == list(LAKE_SERVICES)
    header = (REPO_ROOT / "deploy/secrets.toml").read_text().split("[[secret]]")[0]
    for name in LAKE_SERVICES:
        assert f"srdp-ducklake-s3-{name}" in header


def test_padc_access_uses_admin_and_own_state(sandbox: Sandbox) -> None:
    """Access loads the admin file, reconfigures onto its own state path and sets TF_VAR_env."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-admin.secrets", "OVH_CLIENT_ID=admin-test\n")
    sandbox.write_secrets("ovhcloud-dev.secrets", "TF_VAR_service_name=test-project\nTF_VAR_vrack_id=pn-0000\n")
    result = sandbox.just("padc-access", "dev", extra_env=AMBIENT)
    assert result.returncode == 0, result.stderr
    assert "-reconfigure" in sandbox.log
    assert f"-backend-config=path={sandbox.cfg}/ovhcloud-access-platform-dev.tfstate" in sandbox.log
    for call in sandbox.calls("init", "apply"):
        assert call["client"] == "admin-test", call
        assert call["tfenv"] == "dev", call
        assert call["aws"] == "", call
        assert call["ambient"] == "", call


def test_padc_access_refuses_old_state(sandbox: Sandbox) -> None:
    """With only the access state under its old name, access stops before tofu and names the new file."""
    sandbox.write_secrets("ovhcloud-admin.secrets", "OVH_CLIENT_ID=admin-test\n")
    sandbox.write_secrets("ovhcloud-dev.secrets", "TF_VAR_service_name=test-project\nTF_VAR_vrack_id=pn-0000\n")
    (sandbox.cfg / "ovhcloud-access-srdp-hhs-dev.tfstate").write_text("{}")
    result = sandbox.just("padc-access", "dev")
    assert result.returncode != 0
    assert "ovhcloud-access-platform-dev.tfstate" in result.stderr
    assert not sandbox.log


@pytest.mark.parametrize("args", [("prod-bootstrap", "platform-dev"), ("padc-bootstrap", "dev")])
def test_bootstrap_refuses_old_state(sandbox: Sandbox, args: tuple[str, ...]) -> None:
    """With only the bootstrap state under its old name, bootstrap stops before tofu and names the new file."""
    secrets = sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)
    (sandbox.cfg / "ovhcloud-bootstrap-srdp-hhs-dev.tfstate").write_text("{}")
    result = sandbox.just(*args)
    assert result.returncode != 0
    assert "ovhcloud-bootstrap-platform-dev.tfstate" in result.stderr
    assert not sandbox.log
    assert secrets.read_text() == KEYED_SECRETS


def test_bootstrap_runs_next_to_old_state(sandbox: Sandbox) -> None:
    """With the state under both names, bootstrap uses the new file."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)
    for name in ("srdp-hhs", "platform"):
        (sandbox.cfg / f"ovhcloud-bootstrap-{name}-dev.tfstate").write_text("{}")
    result = sandbox.just("prod-bootstrap", "platform-dev")
    assert result.returncode == 0, result.stderr
    assert f"-backend-config=path={sandbox.cfg}/ovhcloud-bootstrap-platform-dev.tfstate" in sandbox.log


@pytest.mark.parametrize("env", ENVS)
def test_env_has_own_state_key(env: str) -> None:
    """The backend key of each root is lakehouse/<env>.tfstate."""
    text = (PAD_C_DIR / "envs" / env / "versions.tf").read_text()
    assert re.findall(r'^\s*key\s*=\s*"([^"]+)"', text, re.MULTILINE) == [f"lakehouse/{env}.tfstate"]


def test_bootstrap_uses_platform_names() -> None:
    """The bootstrap names its state bucket and state user after the platform."""
    text = (REPO_ROOT / "deploy/opentofu/ovhcloud/bootstrap/main.tf").read_text()
    assert re.search(r'state_bucket\s*=\s*"platform-tfstate-\$\{random_id\.suffix\.hex\}"', text)
    assert re.search(r'description\s*=\s*"platform OpenTofu state"', text)


@pytest.mark.parametrize("name", ["lakehouse/modules/network/.terraform.lock.hcl"])
def test_module_lock_file_is_ignored(name: str) -> None:
    """Git ignores the lock file that `tofu init` writes in a module."""
    git = shutil.which("git")
    if git is None:
        pytest.skip("needs git")
    # Fixed argv, no shell: the path comes from this test module.
    result = subprocess.run([git, "check-ignore", "-q", f"{STACK_REL}/{name}"], cwd=REPO_ROOT, check=False)  # noqa: S603
    assert result.returncode == 0


@pytest.mark.parametrize(
    "args", [("padc-plan", "dev"), ("_ops-lb-tofu", "dev", "APPLY", "plan")], ids=["lakehouse", "ops-lb"]
)
def test_stack_init_reconfigures(sandbox: Sandbox, args: tuple[str, ...]) -> None:
    """A stack init takes a new state bucket without `Backend configuration changed`."""
    (sandbox.root / STACK_REL / "ops-lb/envs/dev").mkdir(parents=True)
    (sandbox.cfg / "ovhcloud-dev-backend.hcl").write_text(
        'bucket = "state-test"\nregion = "gra"\nendpoints = {\n  s3 = "https://s3.gra.example"\n}\n'
    )
    sandbox.write_secrets(
        "ovhcloud-dev.secrets",
        KEYED_SECRETS
        + "OKMS_ID=okms-data\nINTEGRATION_OKMS_ID=okms-integration\nTF_VAR_integration_service_name=demo-project\n",
    )
    result = sandbox.just(*args)
    assert result.returncode == 0, result.stderr
    assert sandbox.log[: sandbox.log.index("-input=false")] == ["init", "-reconfigure"]
    assert "-migrate-state" not in sandbox.log


def test_padc_access_needs_vrack_id(sandbox: Sandbox) -> None:
    """Access stops before tofu runs when the secrets file has no TF_VAR_vrack_id."""
    sandbox.write_secrets("ovhcloud-admin.secrets", "")
    sandbox.write_secrets("ovhcloud-dev.secrets", "TF_VAR_service_name=test-project\n")
    result = sandbox.just("padc-access", "dev")
    assert result.returncode != 0
    assert "TF_VAR_vrack_id missing" in result.stderr
    assert not sandbox.calls("init", "apply")


@pytest.mark.parametrize("project", ["dev", "platform-test", "platform-dev2", "srdp-hhs-dev"])
def test_prod_bootstrap_rejects_unknown_project(sandbox: Sandbox, project: str) -> None:
    """A project outside platform-dev, -stage and -prod stops before tofu and writes no state."""
    env = project.removeprefix("platform-").removeprefix("srdp-hhs-")
    sandbox.write_secrets(f"ovhcloud-{env}.secrets", KEYED_SECRETS)
    result = sandbox.just("prod-bootstrap", project)
    assert result.returncode != 0
    assert not sandbox.log


@pytest.mark.parametrize("missing", ["OVH_APPLY_CLIENT_ID", "OVH_APPLY_CLIENT_SECRET"])
def test_prod_bootstrap_needs_apply_key(sandbox: Sandbox, missing: str) -> None:
    """Without an apply key the project bootstrap stops before tofu runs."""
    lines = [line for line in KEYED_SECRETS.splitlines() if not line.startswith(f"{missing}=")]
    sandbox.write_secrets("ovhcloud-dev.secrets", "\n".join(lines) + "\n")
    result = sandbox.just("prod-bootstrap", "platform-dev", extra_env={"OVH_CLIENT_ID": "ambient-id"})
    assert result.returncode != 0
    assert "padc-access" in result.stderr
    assert not sandbox.log


def test_unknown_env_leaves_no_kubeconfig_tmp(sandbox: Sandbox) -> None:
    """An unknown env creates no kubeconfig temp file."""
    result = sandbox.just("padc-use-kubeconfig", "test")
    assert result.returncode != 0
    assert not list(sandbox.cfg.glob("kubeconfig-padc-*"))


def test_failed_kubeconfig_leaves_no_tmp(sandbox: Sandbox) -> None:
    """When tofu fails the temp file is removed and no kubeconfig is written."""
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)
    result = sandbox.just("padc-use-kubeconfig", "dev", extra_env={"TOFU_FAIL": "output"})
    assert result.returncode != 0
    assert not list(sandbox.cfg.glob("kubeconfig-padc-*"))


def test_hub_plan_loads_router_keys(sandbox: Sandbox) -> None:
    """padc-hub-plan hands every router key file to tofu in TF_VAR_router_auth_keys, not in argv."""
    hub = sandbox.root / STACK_REL / "lakehouse" / "hub"
    hub.mkdir(parents=True)
    sandbox.write_secrets("ovhcloud-hub.secrets", "")
    sandbox.write_secrets("ovhcloud-padc-router-dev.key", "ROUTER_DEV_AUTH_KEY=hskey-test-1\n")
    stub = sandbox.root / "tofu"
    stub.write_text(
        '#!/bin/sh\nfor a in "$@"; do echo "$a" >> "$LOG"; done\necho "keys=$TF_VAR_router_auth_keys" >> "$LOG.env"\n'
    )
    result = sandbox.just("padc-hub-plan")
    assert result.returncode == 0, result.stderr
    env_log = (sandbox.root / "log.env").read_text().splitlines()
    assert env_log
    assert all(line == 'keys={"dev":"hskey-test-1"}' for line in env_log)
    assert not [line for line in sandbox.log if "hskey-test-1" in line]
    assert "hskey-test-1" not in result.stdout + result.stderr


def test_hub_plan_passes_extra_args(sandbox: Sandbox) -> None:
    """padc-hub-plan hands extra arguments to tofu plan."""
    hub = sandbox.root / STACK_REL / "lakehouse" / "hub"
    hub.mkdir(parents=True)
    sandbox.write_secrets("ovhcloud-hub.secrets", "")
    stub = sandbox.root / "tofu"
    stub.write_text('#!/bin/sh\nfor a in "$@"; do echo "$a" >> "$LOG"; done\n')
    result = sandbox.just("padc-hub-plan", "-exclude=ovh_iam_policy.dns")
    assert result.returncode == 0, result.stderr
    assert "-exclude=ovh_iam_policy.dns" in sandbox.log


@pytest.mark.parametrize("env", ENVS)
def test_env_postgres_allows_destroy(env: str) -> None:
    """Each root turns off deletion protection on its Postgres, so a destroy can remove it."""
    text = (PAD_C_DIR / "envs" / env / "main.tf").read_text()
    block = re.search(r'module "postgres" \{(.*?)\n\}', text, re.DOTALL)
    assert block, f"envs/{env}/main.tf has no module postgres"
    assert re.search(r"deletion_protection\s*=\s*false", block.group(1))


GUARDED = ("_ovhcloud-guarded-apply", "lakehouse", "dev", "-target=module.cluster")


def tofu_subcommands(sandbox: Sandbox) -> list[str]:
    """Return the logged tofu sub-commands without init."""
    return [call["call"] for call in sandbox.calls("state", "plan", "show", "apply", "destroy", "output")]


def test_guarded_apply_order(sandbox: Sandbox) -> None:
    """The recipe lists the state, plans, shows, checks and then applies the saved plan."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)
    result = sandbox.just(*GUARDED)
    assert result.returncode == 0, result.stderr
    assert tofu_subcommands(sandbox) == ["state", "plan", "show", "apply"]
    assert "-target=module.cluster" in sandbox.log
    assert [line for line in sandbox.log if line.endswith(".tfplan")]
    (guard,) = [line for line in sandbox.log if "srdp.setup.plan_guard" in line]
    assert "just padc-apply dev" in guard
    assert guard.split(" client=")[0].endswith(" module.storage")


def test_guarded_apply_stops_on_guard(sandbox: Sandbox) -> None:
    """A finding of the check stops the recipe before apply."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)
    result = sandbox.just(*GUARDED, extra_env={"GUARD_FAIL": "1"})
    assert result.returncode != 0
    assert not sandbox.calls("apply")


def test_guarded_apply_stops_on_state(sandbox: Sandbox) -> None:
    """A state list that fails for another reason stops the recipe before plan."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)
    result = sandbox.just(*GUARDED, extra_env={"TOFU_FAIL": "state"})
    assert result.returncode != 0
    assert not sandbox.calls("plan")


def test_guarded_apply_fresh_state(sandbox: Sandbox) -> None:
    """A fresh environment without a state object counts as an empty state."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)
    result = sandbox.just(*GUARDED, extra_env={"STATE_MISSING": "1"})
    assert result.returncode == 0, result.stderr
    assert sandbox.calls("plan")
    assert sandbox.calls("apply")
    assert [line for line in sandbox.log if "srdp.setup.plan_guard" in line]


@pytest.mark.parametrize("bucket", PROTECTED_BUCKETS)
@pytest.mark.parametrize("action", ["create", "delete"])
def test_guarded_apply_feeds_state_to_guard(sandbox: Sandbox, bucket: str, action: str) -> None:
    """The real guard stops a plan that creates a state address again or deletes a bucket."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)
    plan = json.dumps({"resource_changes": [{"address": bucket, "change": {"actions": [action]}}]})
    result = sandbox.just(
        *GUARDED,
        extra_env={
            "STATE_LIST": bucket,
            "PLAN_JSON": plan,
            "REAL_PY": sys.executable,
            "REAL_SRC": str(REPO_ROOT / "src"),
        },
    )
    assert result.returncode != 0
    assert not sandbox.calls("apply")
    assert bucket in result.stderr


def test_guarded_apply_removes_plan(sandbox: Sandbox) -> None:
    """The saved plan and its directory are gone after a stopped run."""
    install_stub_uv(sandbox)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)
    result = sandbox.just(*GUARDED, extra_env={"GUARD_FAIL": "1"})
    assert result.returncode != 0
    (plan,) = {line.removeprefix("-out=") for line in sandbox.log if line.endswith(".tfplan")}
    assert not Path(plan).exists()
    assert not Path(plan).parent.exists()


def prepare_integration(sandbox: Sandbox) -> None:
    """Install the stub uv and write the stack directory, backend file and secrets of integration dev."""
    install_stub_uv(sandbox)
    (sandbox.root / STACK_REL / "integration/envs/dev").mkdir(parents=True)
    (sandbox.cfg / "ovhcloud-dev-backend.hcl").write_text(
        'bucket = "state-test"\nregion = "gra"\nendpoints = {\n  s3 = "https://s3.gra.example"\n}\n'
    )
    sandbox.write_secrets(
        "ovhcloud-dev.secrets",
        KEYED_SECRETS
        + "OKMS_ID=okms-data\nINTEGRATION_OKMS_ID=okms-integration\nTF_VAR_integration_service_name=demo-project\n",
    )


def test_guarded_apply_pad_d(sandbox: Sandbox) -> None:
    """Pad D runs through _padd-tofu and the check has no protected prefix."""
    prepare_integration(sandbox)
    result = sandbox.just("_ovhcloud-guarded-apply", "integration", "dev")
    assert result.returncode == 0, result.stderr
    (guard,) = [line for line in sandbox.log if "srdp.setup.plan_guard" in line]
    assert "just padd-apply dev  client=" in guard


@pytest.mark.parametrize(
    "recipe",
    [GUARDED, ("_ovhcloud-guarded-apply", "integration", "dev")],
    ids=["lakehouse", "integration"],
)
def test_guarded_apply_stops_cluster_replace(sandbox: Sandbox, recipe: tuple[str, ...]) -> None:
    """The real guard stops a plan that replaces the cluster, with and without a protected prefix."""
    prepare_integration(sandbox)
    cluster = "module.cluster.ovh_cloud_project_kube.this"
    change = {"actions": ["delete", "create"]}
    resource = {"address": cluster, "type": "ovh_cloud_project_kube", "mode": "managed", "change": change}
    result = sandbox.just(
        *recipe,
        extra_env={
            "STATE_LIST": cluster,
            "PLAN_JSON": json.dumps({"resource_changes": [resource]}),
            "REAL_PY": sys.executable,
            "REAL_SRC": str(REPO_ROOT / "src"),
        },
    )
    assert result.returncode != 0
    assert not sandbox.calls("apply")
    assert f"{cluster} (delete/create)" in result.stderr
    assert '"Pad C: rename a cloud resource" in docs/06-deployment.md' in result.stderr


def test_guarded_apply_rejects_stack(sandbox: Sandbox) -> None:
    """An unknown stack stops the recipe before any tofu call."""
    result = sandbox.just("_ovhcloud-guarded-apply", "pad-c", "dev")
    assert result.returncode != 0
    assert "unknown stack 'pad-c'" in result.stderr
    assert "use lakehouse, integration, integration-kafka or ops-lb" in result.stderr
    assert not sandbox.log


BOOTSTRAP_ACCESS = [
    ("padc-access", "dev", "just padc-access dev", "ovh_cloud_project_user_s3_credential.plan_state"),
    ("padc-bootstrap", "dev", "just padc-bootstrap dev", "ovh_cloud_project_user_s3_credential.state"),
    ("prod-bootstrap", "", "just prod-bootstrap", "ovh_cloud_project_user_s3_credential.state"),
]


def prepare_bootstrap_access(sandbox: Sandbox, recipe: str) -> None:
    """Install the stub uv and write the secrets that the recipe needs."""
    install_stub_uv(sandbox)
    if recipe == "padc-access":
        sandbox.write_secrets("ovhcloud-admin.secrets", "")
        sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + "TF_VAR_vrack_id=pn-0000\n")
    elif recipe == "padc-bootstrap":
        sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)


@pytest.mark.parametrize(("recipe", "arg", "retry", "address"), BOOTSTRAP_ACCESS)
def test_bootstrap_access_guarded_order(sandbox: Sandbox, recipe: str, arg: str, retry: str, address: str) -> None:
    """The recipe lists the state, plans, shows, checks and applies the saved plan."""
    prepare_bootstrap_access(sandbox, recipe)
    result = sandbox.just(recipe, arg)
    assert result.returncode == 0, result.stderr
    assert tofu_subcommands(sandbox)[:4] == ["state", "plan", "show", "apply"]
    (guard,) = [line for line in sandbox.log if "srdp.setup.plan_guard" in line]
    prefix = "" if recipe == "padc-access" else "ovh_cloud_storage_object_bucket."
    assert f"{retry} {prefix} client=" in guard
    assert "-auto-approve" not in sandbox.log


@pytest.mark.parametrize(("recipe", "arg", "retry", "address"), BOOTSTRAP_ACCESS[:2])
def test_bootstrap_access_stops_on_guard(sandbox: Sandbox, recipe: str, arg: str, retry: str, address: str) -> None:
    """A finding of the check stops the recipe before apply and writes no output."""
    prepare_bootstrap_access(sandbox, recipe)
    result = sandbox.just(recipe, arg, extra_env={"GUARD_FAIL": "1"})
    assert result.returncode != 0
    assert not sandbox.calls("apply")
    assert not sandbox.calls("output")


@pytest.mark.parametrize(("recipe", "arg", "retry", "address"), BOOTSTRAP_ACCESS[:2])
def test_bootstrap_access_real_guard(sandbox: Sandbox, recipe: str, arg: str, retry: str, address: str) -> None:
    """The real guard stops a plan that creates an address from the state list."""
    prepare_bootstrap_access(sandbox, recipe)
    plan = json.dumps({"resource_changes": [{"address": address, "change": {"actions": ["create"]}}]})
    result = sandbox.just(
        recipe,
        arg,
        extra_env={
            "STATE_LIST": address,
            "PLAN_JSON": plan,
            "REAL_PY": sys.executable,
            "REAL_SRC": str(REPO_ROOT / "src"),
        },
    )
    assert result.returncode != 0
    assert not sandbox.calls("apply")
    assert address in result.stderr


@pytest.mark.parametrize(("recipe", "arg", "retry", "address"), BOOTSTRAP_ACCESS[:2])
def test_bootstrap_access_fresh_state(sandbox: Sandbox, recipe: str, arg: str, retry: str, address: str) -> None:
    """A fresh environment without a state object counts as an empty state."""
    prepare_bootstrap_access(sandbox, recipe)
    plan = json.dumps({"resource_changes": [{"address": address, "change": {"actions": ["create"]}}]})
    result = sandbox.just(
        recipe,
        arg,
        extra_env={
            "STATE_MISSING": "1",
            "PLAN_JSON": plan,
            "REAL_PY": sys.executable,
            "REAL_SRC": str(REPO_ROOT / "src"),
        },
    )
    assert result.returncode == 0, result.stderr
    assert sandbox.calls("plan")
    assert sandbox.calls("apply")
    assert [line for line in sandbox.log if "srdp.setup.plan_guard" in line]


@pytest.mark.parametrize(("recipe", "arg", "retry", "address"), BOOTSTRAP_ACCESS[:2])
def test_bootstrap_access_stops_on_state(sandbox: Sandbox, recipe: str, arg: str, retry: str, address: str) -> None:
    """A state list that fails for another reason stops the recipe before plan."""
    prepare_bootstrap_access(sandbox, recipe)
    result = sandbox.just(recipe, arg, extra_env={"TOFU_FAIL": "state"})
    assert result.returncode != 0
    assert not sandbox.calls("plan")


STATE_BUCKET = "ovh_cloud_storage_object_bucket.state"
BOOTSTRAP_ROOTS = [("prod-bootstrap",), ("prod-bootstrap", "platform-dev")]


def real_guard_env(plan_actions: dict[str, list[str]]) -> dict[str, str]:
    """Return the environment that runs the real plan guard on a plan with these changes."""
    changes = [{"address": address, "change": {"actions": actions}} for address, actions in plan_actions.items()]
    return {
        "PLAN_JSON": json.dumps({"resource_changes": changes}),
        "REAL_PY": sys.executable,
        "REAL_SRC": str(REPO_ROOT / "src"),
    }


@pytest.mark.parametrize("args", BOOTSTRAP_ROOTS, ids=["pad-b", "platform-dev"])
@pytest.mark.parametrize("actions", [["delete", "create"], ["create", "delete"], ["delete"]])
def test_bootstrap_keeps_state_bucket(sandbox: Sandbox, args: tuple[str, ...], actions: list[str]) -> None:
    """A plan that replaces or deletes the state bucket stops before apply."""
    prepare_bootstrap_access(sandbox, "padc-bootstrap")
    result = sandbox.just(*args, extra_env={"STATE_LIST": STATE_BUCKET, **real_guard_env({STATE_BUCKET: actions})})
    assert result.returncode != 0
    assert not sandbox.calls("apply")
    assert STATE_BUCKET in result.stderr
    assert "OpenTofu state bucket" in result.stderr


@pytest.mark.parametrize("args", BOOTSTRAP_ROOTS, ids=["pad-b", "platform-dev"])
def test_first_bootstrap_passes_guard(sandbox: Sandbox, args: tuple[str, ...]) -> None:
    """A first bootstrap that only creates, with an empty state, applies."""
    prepare_bootstrap_access(sandbox, "padc-bootstrap")
    creates = {STATE_BUCKET: ["create"], "ovh_cloud_project_user.state": ["create"]}
    result = sandbox.just(*args, extra_env={"STATE_MISSING": "1", **real_guard_env(creates)})
    assert result.returncode == 0, result.stderr
    assert sandbox.calls("apply")


def test_padc_access_removes_plan(sandbox: Sandbox) -> None:
    """The saved plan and its directory are gone after a stopped run."""
    prepare_bootstrap_access(sandbox, "padc-access")
    result = sandbox.just("padc-access", "dev", extra_env={"GUARD_FAIL": "1"})
    assert result.returncode != 0
    (plan,) = {line.removeprefix("-out=") for line in sandbox.log if line.endswith(".tfplan")}
    assert not Path(plan).exists()
    assert not Path(plan).parent.exists()
