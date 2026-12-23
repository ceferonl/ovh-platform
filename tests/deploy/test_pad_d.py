# SPDX-License-Identifier: MPL-2.0
"""Check the OpenTofu pieces of pad D, the integration cluster."""

import re
import shutil
import stat
from pathlib import Path

import pytest
from tests.deploy.test_pad_c import (
    AMBIENT,
    APPLY_ID,
    APPLY_S3,
    KEYED_SECRETS,
    PAD_C_DIR,
    PLAN_ID,
    PLAN_S3,
    REPO_ROOT,
    STACK_REL,
    STUB_TOFU,
    Sandbox,
    run_tofu,
)

pytestmark = pytest.mark.xdist_group("tofu")

ACCESS_MAIN = PAD_C_DIR / "access" / "main.tf"
PAD_D_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "pad-d"
ENVS = ("dev", "stage", "prod")
IP_LITERAL = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?\b")
KUSTOMIZATION_ORDER = ("infra", "config", "network", "apps")
KUSTOMIZATION_DEPENDS = {"infra": [], "config": ["infra"], "network": ["config"], "apps": ["network"]}


def hcl_block(text: str, header: str) -> str:
    """Return the text of a top-level HCL block, from its header to the closing brace.

    Args:
        text: The HCL source.
        header: The exact header line start, such as `resource "x" "y"`.

    Returns:
        The block text up to the first `}` at column 0.

    Raises:
        ValueError: If the header is not in the text.
    """
    start = text.find(header)
    if start == -1:
        msg = f"block not found: {header}"
        raise ValueError(msg)
    end = text.find("\n}", start)
    return text[start : end + 2]


def test_integration_eso_reads_own_domain() -> None:
    """The integration ESO policy names only the integration OKMS domain."""
    block = hcl_block(ACCESS_MAIN.read_text(), 'resource "ovh_iam_policy" "eso_read_integration"')
    assert "ovh_okms.integration.iam.urn" in block
    assert "ovh_okms.this" not in block
    assert "okms:apikms:secret/create" not in block


@pytest.mark.parametrize("name", ["apply_secrets", "okms_plan"])
def test_apply_writes_both_domains(name: str) -> None:
    """The apply and plan OKMS policies cover the integration domain."""
    block = hcl_block(ACCESS_MAIN.read_text(), f'resource "ovh_iam_policy" "{name}"')
    assert "ovh_okms.integration.iam.urn" in block


def test_plan_state_reads_padd_key() -> None:
    """The plan S3 policy reads pad-d/<env>.tfstate and holds its lock."""
    block = hcl_block(ACCESS_MAIN.read_text(), 'resource "ovh_cloud_project_user_s3_policy" "plan_state"')
    assert "local.padd_state_key" in block
    assert "${local.padd_state_key}.tflock" in block


def root_text(env: str, name: str) -> str:
    """Return the text of one file of a pad D root."""
    return (PAD_D_DIR / "envs" / env / name).read_text()


def kustomization_items(main: str) -> dict[str, str]:
    """Split the kustomizations list of the flux module into items, keyed by name.

    Args:
        main: The text of main.tf.

    Returns:
        The text of each item, keyed by its name, in file order.
    """
    flux = hcl_block(main, 'module "flux"')
    start = flux.index("kustomizations = [")
    block = flux[start : flux.index("\n  ]", start)]
    heads = list(re.finditer(r'\{\s*name\s*=\s*"([a-z0-9-]+)"', block))
    ends = [head.start() for head in heads[1:]] + [len(block)]
    return {head.group(1): block[head.start() : end] for head, end in zip(heads, ends, strict=True)}


@pytest.mark.parametrize("env", ENVS)
def test_padd_envs_validate(env: str) -> None:
    """Each pad D root initialises without backend and validates."""
    stack = PAD_D_DIR / "envs" / env
    init = run_tofu(stack, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(stack, "validate")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("env", ENVS)
def test_padd_state_key_is_own(env: str) -> None:
    """The backend key is pad-d/<env>.tfstate and the remote state reads pad-c/<env>.tfstate."""
    key = re.compile(r'^\s*key\s*=\s*"([^"]+)"', re.MULTILINE)
    assert key.findall(root_text(env, "versions.tf")) == [f"pad-d/{env}.tfstate"]
    remote = hcl_block(root_text(env, "main.tf"), 'data "terraform_remote_state" "padc"')
    assert key.findall(remote) == [f"pad-c/{env}.tfstate"]


@pytest.mark.parametrize("env", ENVS)
def test_padd_roots_hold_no_ip_literal(env: str) -> None:
    """No .tf file of a pad D root holds an IPv4 address or CIDR literal."""
    files = sorted((PAD_D_DIR / "envs" / env).glob("*.tf"))
    assert files
    found = {path.name: IP_LITERAL.findall(path.read_text()) for path in files}
    assert {name: hits for name, hits in found.items() if hits} == {}


@pytest.mark.parametrize("env", ENVS)
def test_padd_kustomization_order(env: str) -> None:
    """infra, config, network, apps in order; only network substitutes, from integration-network."""
    items = kustomization_items(root_text(env, "main.tf"))
    assert tuple(items) == KUSTOMIZATION_ORDER
    for name, item in items.items():
        depends = re.search(r"depends_on\s*=\s*\[([^\]]*)\]", item)
        assert (re.findall(r'"([^"]+)"', depends.group(1)) if depends else []) == KUSTOMIZATION_DEPENDS[name]
        assert re.findall(r'path\s*=\s*"([^"]+)"', item) == [
            f"deploy/gitops/clusters/ovhcloud/integration-{env}/{name}"
        ]
    substituting = {name: item for name, item in items.items() if "substitute_from" in item}
    assert list(substituting) == ["network"]
    assert substituting["network"].count("substitute_from") == 1
    assert '{ kind = "Secret", name = "integration-network" }' in substituting["network"]


@pytest.mark.parametrize("env", ENVS)
def test_padd_api_allows_both_gateways(env: str) -> None:
    """api_allowed_cidrs holds the pad C gateway IP and the own gateway IP."""
    block = hcl_block(root_text(env, "main.tf"), 'module "cluster"')
    assert "terraform_remote_state.padc.outputs.gateway_ip" in block
    assert "ovh_cloud_gateway.integration.current_state.external_ip" in block


@pytest.mark.parametrize("env", ENVS)
def test_postgres_allows_integration_subnet(env: str) -> None:
    """The pad C variable that lets the integration subnet reach Postgres defaults to true."""
    variables = (PAD_C_DIR / "envs" / env / "variables.tf").read_text()
    block = hcl_block(variables, 'variable "postgres_allow_integration_subnet"')
    assert "default     = true" in block


def test_padc_api_does_not_allow_integration() -> None:
    """No pad C root references the pad D gateway or state."""
    for main in sorted((PAD_C_DIR / "envs").glob("*/main.tf")):
        text = main.read_text()
        assert "pad-d" not in text, main
        assert "integration.current_state" not in text, main


STUB_PADD = """echo "inputs=$1 dir=$(pwd) okms=$TF_VAR_okms_id iokms=$TF_VAR_integration_okms_id" \\
  "region=$TF_VAR_state_s3_region endpoint=$TF_VAR_state_s3_endpoint" \\
  "eso=$TF_VAR_eso_okms_token ieso=$TF_VAR_integration_eso_okms_token" >> "$LOG"
"""
PADD_SECRETS = "OKMS_ID=okms-data\nINTEGRATION_OKMS_ID=okms-integration\nTF_VAR_okms_id=okms-data\n"
ESO_TOKENS = "TF_VAR_eso_okms_token=eso-data\nTF_VAR_integration_eso_okms_token=eso-integration\n"
PADD_BACKEND = 'bucket = "state-test"\nregion = "gra"\nendpoints = {\n  s3 = "https://s3.gra.example"\n}\n'


@pytest.fixture
def padd_sandbox(tmp_path: Path) -> Sandbox:
    """Build a sandbox with the pad C and pad D dev roots and a stub tofu that logs the pad D inputs."""
    if shutil.which("just") is None:
        pytest.skip("needs just")
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    for sub in ("pad-c/envs/dev", "pad-d/envs/dev"):
        (tmp_path / STACK_REL / sub).mkdir(parents=True)
    cfg = tmp_path / ".config" / "srdp-hhs"
    cfg.mkdir(parents=True)
    (cfg / "ovhcloud-dev-backend.hcl").write_text(PADD_BACKEND)
    stub = tmp_path / "tofu"
    stub.write_text(f"#!/bin/sh\n{STUB_PADD}{STUB_TOFU}")
    stub.chmod(0o755)
    return Sandbox(tmp_path)


def padd_calls(sandbox: Sandbox) -> list[dict[str, str]]:
    """Return the logged stack inputs of each tofu call as key-value maps."""
    return [
        dict(part.split("=", 1) for part in line.split() if "=" in part)
        for line in sandbox.log
        if line.startswith("inputs=")
    ]


@pytest.mark.parametrize(
    ("recipe", "client", "aws"),
    [("padd-plan", PLAN_ID, PLAN_S3), ("padd-apply", APPLY_ID, APPLY_S3), ("padd-use-kubeconfig", PLAN_ID, PLAN_S3)],
)
def test_padd_recipe_uses_its_account(padd_sandbox: Sandbox, recipe: str, client: str, aws: str) -> None:
    """Each padd recipe runs in pad-d/envs/dev with its account, both OKMS IDs and the state region and endpoint."""
    padd_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + PADD_SECRETS)
    result = padd_sandbox.just(recipe, "dev", extra_env=AMBIENT)
    assert result.returncode == 0, result.stderr
    calls = padd_sandbox.calls("init", "plan", "apply", "output")
    assert len(calls) == 2, calls
    for call in calls:
        assert (call["client"], call["aws"], call["other"], call["ambient"]) == (client, aws, "|||", ""), call
    inputs = padd_calls(padd_sandbox)
    assert len(inputs) == 2, inputs
    for call in inputs:
        assert call["dir"] == str(padd_sandbox.root / STACK_REL / "pad-d" / "envs" / "dev"), call
        assert (call["okms"], call["iokms"]) == ("okms-data", "okms-integration"), call
        assert (call["region"], call["endpoint"]) == ("gra", "https://s3.gra.example"), call


def test_padd_kubeconfig_is_private(padd_sandbox: Sandbox) -> None:
    """padd-use-kubeconfig writes kubeconfig-padd-<env>.yaml with mode 600."""
    padd_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + PADD_SECRETS)
    result = padd_sandbox.just("padd-use-kubeconfig", "dev")
    assert result.returncode == 0, result.stderr
    kubeconfig = padd_sandbox.cfg / "kubeconfig-padd-dev.yaml"
    assert kubeconfig.read_text() == "fake-kubeconfig"
    assert stat.S_IMODE(kubeconfig.stat().st_mode) == 0o600


def test_padd_needs_integration_okms_id(padd_sandbox: Sandbox) -> None:
    """Without INTEGRATION_OKMS_ID the padd recipe stops before tofu runs."""
    padd_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + "OKMS_ID=okms-data\n")
    result = padd_sandbox.just("padd-plan", "dev")
    assert result.returncode != 0
    assert "INTEGRATION_OKMS_ID" in result.stderr
    assert not padd_sandbox.log


@pytest.mark.parametrize("recipe", ["padd-plan", "padd-apply", "padd-use-kubeconfig"])
def test_padd_recipe_rejects_unknown_env(padd_sandbox: Sandbox, recipe: str) -> None:
    """An env outside dev, stage and prod stops the padd recipe before tofu runs."""
    result = padd_sandbox.just(recipe, "test")
    assert result.returncode != 0
    assert "unknown env 'test', use dev, stage or prod" in result.stderr
    assert not padd_sandbox.log


@pytest.mark.parametrize(
    ("recipe", "stack", "tokens"),
    [("padd-plan", "pad-d", ("", "eso-integration")), ("padc-plan", "pad-c", ("eso-data", ""))],
)
def test_stack_sees_only_own_eso_token(padd_sandbox: Sandbox, recipe: str, stack: str, tokens: tuple[str, str]) -> None:
    """With both ESO tokens in the secrets file, tofu of each stack sees only its own token."""
    padd_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + PADD_SECRETS + ESO_TOKENS)
    result = padd_sandbox.just(recipe, "dev")
    assert result.returncode == 0, result.stderr
    inputs = padd_calls(padd_sandbox)
    assert len(inputs) == 2, inputs
    for call in inputs:
        assert call["dir"] == str(padd_sandbox.root / STACK_REL / stack / "envs" / "dev"), call
        assert (call["eso"], call["ieso"]) == tokens, call
