# SPDX-License-Identifier: MPL-2.0
"""Check the OpenTofu pieces of pad D, the integration cluster."""

import re
import stat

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
    Sandbox,
    install_stub_uv,
    run_tofu,
)

pytestmark = pytest.mark.xdist_group("tofu")

ACCESS_MAIN = PAD_C_DIR / "access" / "main.tf"
PAD_D_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "integration"
ENVS = ("dev", "stage", "prod")
IP_LITERAL = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?\b")
KUSTOMIZATION_ORDER = ("infra", "config", "network", "apps")
KUSTOMIZATION_DEPENDS = {
    "infra": [],
    "config": ["infra"],
    "network": ["config"],
    "apps": ["network"],
    "monitoring": ["config"],
}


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
    """The plan S3 policy reads integration/<env>.tfstate and holds its lock."""
    block = hcl_block(ACCESS_MAIN.read_text(), 'resource "ovh_cloud_project_user_s3_policy" "plan_state"')
    assert "local.padd_state_key" in block
    assert "${local.padd_state_key}.tflock" in block


def test_plan_state_reads_padd_kafka_key() -> None:
    """The plan S3 policy reads integration/<env>-kafka.tfstate and holds its lock."""
    block = hcl_block(ACCESS_MAIN.read_text(), 'resource "ovh_cloud_project_user_s3_policy" "plan_state"')
    assert "local.padd_kafka_state_key" in block
    assert "${local.padd_kafka_state_key}.tflock" in block


def kafka_actions_block(text: str) -> str:
    """Return the text of the `integration_kafka_actions` list in the locals.

    Args:
        text: The HCL source of the access root.

    Returns:
        The text from the local name to the first `]`.

    Raises:
        ValueError: If the local is not in the text.
    """
    start = text.find("integration_kafka_actions")
    if start == -1:
        msg = "local not found: integration_kafka_actions"
        raise ValueError(msg)
    return text[start : text.find("]", start)]


def test_apply_integration_has_kafka_actions() -> None:
    """The apply policy on the demo project holds the Kafka actions, without a wildcard."""
    text = ACCESS_MAIN.read_text()
    assert "local.integration_kafka_actions" in hcl_block(text, 'resource "ovh_iam_policy" "apply_integration"')
    actions = re.findall(r'"(publicCloudProject:apiovh:[^"]+)"', kafka_actions_block(text))
    assert actions
    assert all(a.startswith("publicCloudProject:apiovh:database/") for a in actions)
    assert not [a for a in actions if "*" in a]


def test_apply_secrets_deletes_only_on_api() -> None:
    """The only delete action of apply_secrets is okms:apiovh:secret/delete."""
    block = hcl_block(ACCESS_MAIN.read_text(), 'resource "ovh_iam_policy" "apply_secrets"')
    assert [a for a in re.findall(r'"(okms:[^"]+)"', block) if "delete" in a] == ["okms:apiovh:secret/delete"]


def test_padd_dev_outputs_network_ids() -> None:
    """integration/envs/dev gives the network and subnet ID to the Kafka root."""
    outputs = root_text("dev", "outputs.tf")
    assert 'output "network_id"' in outputs
    assert 'output "subnet_id"' in outputs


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
    """The backend key is integration/<env>.tfstate and the remote state reads lakehouse/<env>.tfstate."""
    key = re.compile(r'^\s*key\s*=\s*"([^"]+)"', re.MULTILINE)
    assert key.findall(root_text(env, "versions.tf")) == [f"integration/{env}.tfstate"]
    remote = hcl_block(root_text(env, "main.tf"), 'data "terraform_remote_state" "padc"')
    assert key.findall(remote) == [f"lakehouse/{env}.tfstate"]


@pytest.mark.parametrize("env", ENVS)
def test_padd_roots_hold_no_ip_literal(env: str) -> None:
    """No .tf file of a pad D root holds an IPv4 address or CIDR literal."""
    files = sorted((PAD_D_DIR / "envs" / env).glob("*.tf"))
    assert files
    found = {path.name: IP_LITERAL.findall(path.read_text()) for path in files}
    assert {name: hits for name, hits in found.items() if hits} == {}


@pytest.mark.parametrize("env", ENVS)
def test_padd_kustomization_order(env: str) -> None:
    """Dev adds monitoring after apps; network and monitoring substitute from integration-network."""
    items = kustomization_items(root_text(env, "main.tf"))
    dev = env == "dev"
    assert tuple(items) == KUSTOMIZATION_ORDER + (("monitoring",) if dev else ())
    for name, item in items.items():
        depends = re.search(r"depends_on\s*=\s*\[([^\]]*)\]", item)
        assert (re.findall(r'"([^"]+)"', depends.group(1)) if depends else []) == KUSTOMIZATION_DEPENDS[name]
        assert re.findall(r'path\s*=\s*"([^"]+)"', item) == [
            f"deploy/gitops/clusters/ovhcloud/integration-{env}/{name}"
        ]
    substituting = {name: item for name, item in items.items() if "substitute_from" in item}
    assert list(substituting) == ["network", *(["monitoring"] if dev else [])]
    for item in substituting.values():
        assert item.count("substitute_from") == 1
        assert '{ kind = "Secret", name = "integration-network" }' in item


@pytest.mark.parametrize("env", ENVS)
def test_padd_api_allows_both_gateways(env: str) -> None:
    """api_allowed_cidrs holds the pad C gateway IP and the own gateway IP."""
    block = hcl_block(root_text(env, "main.tf"), 'module "cluster"')
    assert "terraform_remote_state.padc.outputs.gateway_ip" in block
    assert "ovh_cloud_gateway.integration.current_state.external_ip" in block


SERVICE_NAME = re.compile(r"^\s*service_name\s*=\s*(\S+)", re.MULTILINE)


@pytest.mark.parametrize("env", ["stage", "prod"])
def test_padd_stage_prod_use_one_project(env: str) -> None:
    """Stage and prod keep every resource in the project of the environment (D8-1)."""
    projects = SERVICE_NAME.findall(root_text(env, "main.tf"))
    assert projects
    assert set(projects) == {"var.service_name"}
    assert "integration_service_name" not in root_text(env, "variables.tf")


def test_padd_dev_builds_in_demo_project() -> None:
    """Every service_name in the pad D dev root is the project platform-demo."""
    projects = SERVICE_NAME.findall(root_text("dev", "main.tf"))
    assert projects
    assert set(projects) == {"var.integration_service_name"}


def test_padd_dev_root_tests_pass() -> None:
    """The pad D dev root builds every resource in the demo project, offline."""
    stack = PAD_D_DIR / "envs" / "dev"
    init = run_tofu(stack, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(stack, "test")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b6 passed, 0 failed\b", result.stdout), result.stdout


@pytest.mark.parametrize("env", ENVS)
def test_padd_network_secret_has_postgres_port(env: str) -> None:
    """integration/network holds postgres-port, which allow-postgres substitutes."""
    block = hcl_block(root_text(env, "main.tf"), 'resource "ovh_okms_secret" "network"')
    assert '"postgres-port"' in block


@pytest.mark.parametrize("env", ENVS)
def test_padd_network_secret_ops_lb_ip(env: str) -> None:
    """Only dev has the ops load balancer, so only its integration/network holds ops-lb-ip."""
    block = hcl_block(root_text(env, "main.tf"), 'resource "ovh_okms_secret" "network"')
    values = re.findall(r'"ops-lb-ip"\s*=\s*(\S+)', block)
    assert values == (["local.padc.ops_lb_ip"] if env == "dev" else [])


def test_padd_dev_network_secret_has_kafka_port() -> None:
    """integration/network of dev holds kafka-port, which allow-kafka substitutes."""
    block = hcl_block(root_text("dev", "main.tf"), 'resource "ovh_okms_secret" "network"')
    assert re.search(r'"kafka-port"\s*=\s*tostring\(var\.kafka_port\)', block), block


@pytest.mark.parametrize("env", ["stage", "prod"])
def test_postgres_allows_integration_subnet(env: str) -> None:
    """The pad C variable that lets the integration subnet reach Postgres defaults to true."""
    variables = (PAD_C_DIR / "envs" / env / "variables.tf").read_text()
    block = hcl_block(variables, 'variable "postgres_allow_integration_subnet"')
    assert "default     = true" in block


def test_dev_postgres_allows_dev_subnet_only() -> None:
    """The shared subnet of dev already covers the demo pool, so Postgres lists only that subnet."""
    block = hcl_block((PAD_C_DIR / "envs" / "dev" / "main.tf").read_text(), 'module "postgres"')
    assert "allowed_cidrs = [module.network.subnet_cidr]" in block
    assert "integration" not in block


def test_padc_api_does_not_allow_integration() -> None:
    """No pad C root references the pad D gateway or state."""
    for main in sorted((PAD_C_DIR / "envs").glob("*/main.tf")):
        text = main.read_text()
        assert "integration/" not in text, main
        assert "integration.current_state" not in text, main


# KAFKA_STATE is the state list of integration/envs/dev-kafka, which is empty by default.
STUB_PADD = """case "$1 $(pwd)" in "state "*/integration/envs/dev-kafka)
  echo "kafka-state" >> "$LOG"
  [ -n "$KAFKA_STATE_MISSING" ] && { echo "Error: No state file was found" >&2; exit 1; }
  [ -n "$KAFKA_STATE_FAIL" ] && { echo "Error: access denied" >&2; exit 1; }
  [ -z "$KAFKA_STATE" ] || echo "$KAFKA_STATE"
  exit 0;;
esac
[ "$1" = state ] && [ -n "$STATE_MISSING" ] && { echo "Error: No state file was found" >&2; exit 1; }
[ "$1" = state ] && { [ -n "$STATE_EMPTY" ] || echo module.cluster.ovh_cloud_kube.this; }
[ "$1" = state ] && [ -n "$STATE_FAIL" ] && exit 1
echo "inputs=$1 dir=$(pwd) okms=$TF_VAR_okms_id iokms=$TF_VAR_integration_okms_id" \\
  "region=$TF_VAR_state_s3_region endpoint=$TF_VAR_state_s3_endpoint" \\
  "eso=$TF_VAR_eso_okms_token ieso=$TF_VAR_integration_eso_okms_token" >> "$LOG"
"""
DEMO_PROJECT = "TF_VAR_integration_service_name=demo-project\n"
PADD_SECRETS = "OKMS_ID=okms-data\nINTEGRATION_OKMS_ID=okms-integration\nTF_VAR_okms_id=okms-data\n" + DEMO_PROJECT
ESO_TOKENS = "TF_VAR_eso_okms_token=eso-data\nTF_VAR_integration_eso_okms_token=eso-integration\n"
PADD_BACKEND = 'bucket = "state-test"\nregion = "gra"\nendpoints = {\n  s3 = "https://s3.gra.example"\n}\n'


def padd_calls(sandbox: Sandbox) -> list[dict[str, str]]:
    """Return the logged stack inputs of each tofu call as key-value maps."""
    return [
        dict(part.split("=", 1) for part in line.split() if "=" in part)
        for line in sandbox.log
        if line.startswith("inputs=")
    ]


@pytest.mark.parametrize(
    ("recipe", "client", "aws", "count"),
    [
        ("padd-plan", PLAN_ID, PLAN_S3, 2),
        ("padd-apply", APPLY_ID, APPLY_S3, 8),
        ("padd-use-kubeconfig", PLAN_ID, PLAN_S3, 2),
    ],
)
def test_padd_recipe_uses_its_account(padd_sandbox: Sandbox, recipe: str, client: str, aws: str, count: int) -> None:
    """Each padd recipe runs in integration/envs/dev with its account, both OKMS IDs and the state region and endpoint."""
    install_stub_uv(padd_sandbox)
    padd_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + PADD_SECRETS)
    result = padd_sandbox.just(recipe, "dev", extra_env=AMBIENT)
    assert result.returncode == 0, result.stderr
    # padd-apply runs state, plan, show and apply, each after an init.
    calls = padd_sandbox.calls("init", "plan", "apply", "output", "state", "show")
    assert len(calls) == count, calls
    for call in calls:
        assert (call["client"], call["aws"], call["other"], call["ambient"]) == (client, aws, "|||", ""), call
    inputs = padd_calls(padd_sandbox)
    assert len(inputs) == count, inputs
    for call in inputs:
        assert call["dir"] == str(padd_sandbox.root / STACK_REL / "integration" / "envs" / "dev"), call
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


def test_padd_dev_needs_demo_project(padd_sandbox: Sandbox) -> None:
    """Without TF_VAR_integration_service_name the padd recipe of dev stops before tofu runs."""
    padd_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + PADD_SECRETS.replace(DEMO_PROJECT, ""))
    result = padd_sandbox.just("padd-plan", "dev")
    assert result.returncode != 0
    assert "TF_VAR_integration_service_name missing in" in result.stderr
    assert "set the project ID of platform-demo, then run just padc-access dev" in result.stderr
    assert not padd_sandbox.log


def test_padd_stage_needs_no_demo_project(padd_sandbox: Sandbox) -> None:
    """Stage runs without TF_VAR_integration_service_name."""
    (padd_sandbox.root / STACK_REL / "integration/envs/stage").mkdir(parents=True)
    (padd_sandbox.cfg / "ovhcloud-stage-backend.hcl").write_text(PADD_BACKEND)
    padd_sandbox.write_secrets("ovhcloud-stage.secrets", KEYED_SECRETS + PADD_SECRETS.replace(DEMO_PROJECT, ""))
    result = padd_sandbox.just("padd-plan", "stage")
    assert result.returncode == 0, result.stderr
    assert "TF_VAR_integration_service_name" not in result.stderr


@pytest.mark.parametrize("recipe", ["padd-plan", "padd-apply", "padd-use-kubeconfig"])
def test_padd_recipe_rejects_unknown_env(padd_sandbox: Sandbox, recipe: str) -> None:
    """An env outside dev, stage and prod stops the padd recipe before tofu runs."""
    result = padd_sandbox.just(recipe, "test")
    assert result.returncode != 0
    assert "unknown env 'test', use dev, stage or prod" in result.stderr
    assert not padd_sandbox.log


@pytest.mark.parametrize(
    ("recipe", "stack", "tokens"),
    [("padd-plan", "integration", ("", "eso-integration")), ("padc-plan", "lakehouse", ("eso-data", ""))],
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


# `apply -f -` reads all of stdin. Without that, the writer of the pipe can get SIGPIPE, and pipefail stops the recipe.
STUB_KUBECTL = """echo "kubectl $*" >> "$LOG"
case "$*" in
  *"apply -f -"*) cat > /dev/null;;
  *"exec padd-kafka-slot"*) [ -n "$SLOT_FAIL" ] && exit 1;;
  *"get helmreleases"*) printf 'flux-system helm-controller\\nexternal-secrets eso\\nintegration demo\\n';;
  *"get namespace"*) [ -n "$NS_FAIL" ] && exit 1;;
  *"get kustomization.kustomize.toolkit.fluxcd.io monitoring"*)
    [ -n "$MONITORING_FAIL" ] && exit 1
    [ -n "$MONITORING_KUSTOMIZATION" ] && echo "$MONITORING_KUSTOMIZATION";;
  *"get svc"*)
    n=$(cat "$LOG.polls" 2>/dev/null || echo 0)
    echo $((n + 1)) > "$LOG.polls"
    [ -n "$SVC_FAIL" ] && [ "$n" -ge 1 ] && exit 1
    [ "$n" -lt "$LB_POLLS" ] && echo LoadBalancer
    echo ClusterIP;;
esac
exit 0
"""
STUB_FLUX = 'echo "flux $*" >> "$LOG"\n'


def down_steps(sandbox: Sandbox) -> list[str]:
    """Return the logged steps of padd-down as short labels."""
    labels = (
        ("flux ", "flux suspend"),
        ("kubectl --kubeconfig", "kubectl"),
        ("call=destroy", "tofu destroy"),
    )
    steps = []
    for line in sandbox.log:
        for prefix, label in labels:
            if line.startswith(prefix):
                steps.append(f"{label}: {line}" if label == "kubectl" else label)
    return steps


def test_padd_down_runs_in_order(down_sandbox: Sandbox) -> None:
    """Kafka goes first, then Flux suspend, HelmRelease delete, Service poll and destroy run in that order."""
    result = down_sandbox.just(
        "padd-down",
        "dev",
        extra_env={"LB_POLLS": "2", "PADD_DOWN_LB_INTERVAL": "0", "KAFKA_STATE": "ovh_cloud_project_database.kafka"},
    )
    assert result.returncode == 0, result.stderr
    destroys = [call["dir"].rsplit("/", 1)[1] for call in padd_calls(down_sandbox) if call["inputs"] == "destroy"]
    assert destroys == ["dev-kafka", "dev"]
    kafka_destroy = next(i for i, line in enumerate(down_sandbox.log) if line.startswith("call=destroy"))
    suspend = next(i for i, line in enumerate(down_sandbox.log) if " suspend kustomization " in line)
    assert kafka_destroy < suspend
    steps = down_steps(down_sandbox)[-7:]
    kinds = [
        "suspend"
        if s == "flux suspend"
        else "destroy"
        if s == "tofu destroy"
        else "delete"
        if " delete helmrelease " in s
        else "poll"
        if " get svc " in s
        else "other"
        for s in steps
    ]
    assert kinds.index("suspend") < kinds.index("delete") < kinds.index("poll") < kinds.index("destroy"), steps
    assert kinds.count("poll") == 3
    assert [s for s in steps if " delete helmrelease " in s] == [
        f"kubectl: kubectl --kubeconfig {down_sandbox.cfg}/kubeconfig-padd-dev.yaml delete helmrelease demo -n integration"
    ]
    assert "suspend kustomization infra config network apps -n flux-system" in " ".join(down_sandbox.log)
    assert (
        "set TF_VAR_integration_api=false in the secrets file or remove the line, then run just padc-apply dev"
        in result.stdout
    )


def test_padd_down_suspends_monitoring(down_sandbox: Sandbox) -> None:
    """With the Kustomization monitoring in the cluster, padd-down suspends it with the other four."""
    result = down_sandbox.just(
        "padd-down",
        "dev",
        extra_env={"LB_POLLS": "0", "MONITORING_KUSTOMIZATION": "kustomization.kustomize.toolkit.fluxcd.io/monitoring"},
    )
    assert result.returncode == 0, result.stderr
    log = "\n".join(down_sandbox.log)
    assert "suspend kustomization infra config network apps monitoring -n flux-system" in log


def test_padd_down_stops_on_failed_lookup(down_sandbox: Sandbox) -> None:
    """A failing lookup of the Kustomization monitoring stops padd-down before Flux and the destroy."""
    result = down_sandbox.just("padd-down", "dev", extra_env={"LB_POLLS": "0", "MONITORING_FAIL": "1"})
    assert result.returncode != 0
    log = "\n".join(down_sandbox.log)
    assert "get kustomization.kustomize.toolkit.fluxcd.io monitoring" in log
    assert " suspend kustomization " not in log
    assert "call=destroy" not in log


@pytest.mark.parametrize("state", [{}, {"KAFKA_STATE_MISSING": "1"}])
def test_padd_down_skips_kafka_without_state(down_sandbox: Sandbox, state: dict[str, str]) -> None:
    """Without resources in the state of dev-kafka, padd-down does not touch Kafka."""
    result = down_sandbox.just("padd-down", "dev", extra_env={"LB_POLLS": "0", **state})
    assert result.returncode == 0, result.stderr
    assert "kafka-state" in down_sandbox.log
    assert not [line for line in down_sandbox.log if "integration-kafka-replicas" in line]
    assert [call["dir"].rsplit("/", 1)[1] for call in padd_calls(down_sandbox) if call["inputs"] == "destroy"] == [
        "dev"
    ]


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ({"KAFKA_STATE_FAIL": "1"}, "cannot read the state of integration/envs/dev-kafka, padd-down stopped"),
        ({"KAFKA_STATE": "ovh_cloud_project_database.kafka", "SLOT_FAIL": "1"}, "pg_drop_replication_slot"),
    ],
)
def test_padd_down_stops_when_kafka_stays(down_sandbox: Sandbox, failure: dict[str, str], message: str) -> None:
    """An unreadable Kafka state or a failed padd-kafka-down stops padd-down before Flux and any destroy."""
    result = down_sandbox.just("padd-down", "dev", extra_env={"LB_POLLS": "0", **failure})
    assert result.returncode != 0
    assert message in result.stderr
    log = "\n".join(down_sandbox.log)
    assert " suspend kustomization " not in log
    assert "call=destroy" not in log


def test_padd_down_stage_has_no_kafka(down_sandbox: Sandbox) -> None:
    """Only dev has a Kafka root, so padd-down of stage does not read its state."""
    (down_sandbox.root / STACK_REL / "integration/envs/stage").mkdir(parents=True)
    (down_sandbox.cfg / "ovhcloud-stage-backend.hcl").write_text(PADD_BACKEND)
    down_sandbox.write_secrets("ovhcloud-stage.secrets", KEYED_SECRETS + PADD_SECRETS)
    result = down_sandbox.just("padd-down", "stage", extra_env={"LB_POLLS": "0"})
    assert result.returncode == 0, result.stderr
    assert "kafka-state" not in down_sandbox.log


def test_padd_down_times_out_on_loadbalancer(down_sandbox: Sandbox) -> None:
    """A LoadBalancer that stays makes padd-down exit 1 without destroy."""
    result = down_sandbox.just(
        "padd-down", "dev", extra_env={"LB_POLLS": "99", "PADD_DOWN_LB_TIMEOUT": "1", "PADD_DOWN_LB_INTERVAL": "1"}
    )
    assert result.returncode == 1
    assert "LoadBalancer" in result.stderr
    assert "tofu destroy" not in down_steps(down_sandbox)


def test_padd_down_skips_cluster_not_in_state(down_sandbox: Sandbox) -> None:
    """A state without the cluster makes padd-down skip the Flux steps and destroy."""
    result = down_sandbox.just("padd-down", "dev", extra_env={"STATE_EMPTY": "1"})
    assert result.returncode == 0, result.stderr
    assert "no integration cluster" in result.stdout
    assert not [line for line in down_sandbox.log if line.startswith(("flux ", "kubectl "))]
    assert "tofu destroy" in down_steps(down_sandbox)


def test_padd_down_stops_when_api_is_down(down_sandbox: Sandbox) -> None:
    """A cluster in the state with an API that does not answer stops padd-down before destroy."""
    result = down_sandbox.just("padd-down", "dev", extra_env={"NS_FAIL": "1", "PADD_DOWN_LB_INTERVAL": "0"})
    assert result.returncode == 1
    assert "tofu destroy" not in down_steps(down_sandbox)


def test_padd_down_stops_when_state_fails(down_sandbox: Sandbox) -> None:
    """A failing state list stops padd-down before destroy."""
    result = down_sandbox.just("padd-down", "dev", extra_env={"STATE_FAIL": "1"})
    assert result.returncode != 0
    assert "tofu destroy" not in down_steps(down_sandbox)


def test_padd_down_stops_when_svc_poll_fails(down_sandbox: Sandbox) -> None:
    """A failing kubectl get svc during the wait stops padd-down before destroy."""
    result = down_sandbox.just(
        "padd-down", "dev", extra_env={"LB_POLLS": "5", "SVC_FAIL": "1", "PADD_DOWN_LB_INTERVAL": "0"}
    )
    assert result.returncode != 0
    assert "tofu destroy" not in down_steps(down_sandbox)


def padc_calls(sandbox: Sandbox) -> list[dict[str, str]]:
    """Return the logged tofu calls in lakehouse/envs/dev."""
    padc_dir = str(sandbox.root / STACK_REL / "lakehouse" / "envs" / "dev")
    return [call for call in padd_calls(sandbox) if call["dir"] == padc_dir]


def test_padc_down_stops_on_padd_resources(down_sandbox: Sandbox) -> None:
    """A pad D state with resources stops padc-down before pad C is touched."""
    result = down_sandbox.just("padc-down", "dev")
    assert result.returncode == 1
    assert "just padd-down dev" in result.stderr
    assert [call["inputs"] for call in padd_calls(down_sandbox)] == ["init", "state"]
    assert padc_calls(down_sandbox) == []


@pytest.mark.parametrize("demo_key", [DEMO_PROJECT, ""])
def test_padc_down_dev_stops_on_padd_in_demo(down_sandbox: Sandbox, demo_key: str) -> None:
    """The pad D state of dev lives in the bucket of dev, also with the cluster in demo."""
    secrets = PADD_SECRETS.replace(DEMO_PROJECT, demo_key)
    down_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + secrets)
    result = down_sandbox.just("padc-down", "dev")
    assert result.returncode == 1
    assert "integration/envs/dev still has resources" in result.stderr
    assert "call=destroy" not in "\n".join(down_sandbox.log)
    assert padc_calls(down_sandbox) == []


def test_padc_down_stops_on_padd_state_error(down_sandbox: Sandbox) -> None:
    """A failing read of the pad D state stops padc-down before pad C is touched."""
    result = down_sandbox.just("padc-down", "dev", extra_env={"STATE_FAIL": "1", "STATE_EMPTY": "1"})
    assert result.returncode == 1
    assert "cannot read the state of integration/envs/dev" in result.stderr
    assert padc_calls(down_sandbox) == []


@pytest.mark.parametrize("state", ["STATE_EMPTY", "STATE_MISSING"])
def test_padc_down_goes_on_without_padd(down_sandbox: Sandbox, state: str) -> None:
    """An empty or missing pad D state lets padc-down go on to its kubeconfig step."""
    result = down_sandbox.just("padc-down", "dev", extra_env={state: "1", "TOFU_FAIL": "output"})
    assert result.returncode != 0
    assert "padd-down" not in result.stderr
    assert [call["inputs"] for call in padc_calls(down_sandbox)] == ["init", "output"]


def test_padc_down_needs_no_integration_okms_id(down_sandbox: Sandbox) -> None:
    """A secrets file without INTEGRATION_OKMS_ID and an empty pad D state let padc-down go on."""
    down_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + "OKMS_ID=okms-data\n")
    result = down_sandbox.just("padc-down", "dev", extra_env={"STATE_EMPTY": "1", "TOFU_FAIL": "output"})
    assert "INTEGRATION_OKMS_ID" not in result.stderr
    assert [call["inputs"] for call in padc_calls(down_sandbox)] == ["init", "output"]


def test_padc_down_says_padd_has_no_state(down_sandbox: Sandbox) -> None:
    """A missing pad D state gives one line on stdout."""
    result = down_sandbox.just("padc-down", "dev", extra_env={"STATE_MISSING": "1", "TOFU_FAIL": "output"})
    assert "integration/envs/dev has no state, go on" in result.stdout


def test_padc_down_stops_without_backend(down_sandbox: Sandbox) -> None:
    """A missing backend file stops padc-down before pad C is touched."""
    (down_sandbox.cfg / "ovhcloud-dev-backend.hcl").unlink()
    result = down_sandbox.just("padc-down", "dev", extra_env={"STATE_EMPTY": "1", "TOFU_FAIL": "init"})
    assert result.returncode == 1
    assert "cannot read the state of integration/envs/dev" in result.stderr
    assert padc_calls(down_sandbox) == []


PADD_SECRETS_KEYS = (
    "OKMS_ID=okms-data\nOKMS_REST_ENDPOINT=https://okms.example\n"
    "INTEGRATION_OKMS_ID=okms-integration\nINTEGRATION_OKMS_REST_ENDPOINT=https://okms-i.example\n"
)


def test_padd_secrets_hides_both_eso_tokens(padd_sandbox: Sandbox) -> None:
    """The okms_integration module sees neither ESO token."""
    install_stub_uv(padd_sandbox)
    padd_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + PADD_SECRETS_KEYS + ESO_TOKENS)
    result = padd_sandbox.just("padd-secrets", "dev")
    assert result.returncode == 0, result.stderr
    (line,) = [line for line in padd_sandbox.log if "srdp.setup.okms_integration" in line]
    assert f"client={APPLY_ID} okms=okms-data other=||| ieso= " in line + " "
    assert "eso-" not in line
