"""Check the Scaleway lakehouse stack files offline, without credentials."""

import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml
from tests.deploy.hcl import SENSITIVE_OUTPUT_NAME, policy_actions, sensitive_outputs
from tests.deploy.test_chart import PADC_SCALARS, find
from tests.deploy.test_gitops import StrictLoader, chart_with_layers, kustomize_build
from tests.deploy.test_ovhcloud import run_just, write_stub

REPO_ROOT = Path(__file__).resolve().parents[2]
SCALEWAY_DIR = REPO_ROOT / "deploy" / "opentofu" / "scaleway"
FLUX_LEAF_PREFIX = "deploy/gitops/clusters/scaleway/lakehouse/"
PLACEHOLDER = re.compile(r"CHANGE_ME_[A-Z0-9_]+")
SECRETS_EXAMPLE_KEYS = {
    "SCW_ACCESS_KEY",
    "SCW_SECRET_KEY",
    "SCW_DEFAULT_ORGANIZATION_ID",
    "SCW_DEFAULT_PROJECT_ID",
    "SRDP_BILLING_ALERT",
}
READER_ACTIONS = {"s3:GetObject", "s3:ListBucket", "s3:GetBucketLocation"}
TOFU_PRINCIPAL = "application_id:${data.scaleway_iam_api_key.tofu.application_id}"
WRITER_PRINCIPAL = "application_id:${scaleway_iam_application.ducklake_writer.id}"
READER_PRINCIPAL = "application_id:${scaleway_iam_application.ducklake_reader.id}"
PRINCIPAL_VALUE = re.compile(r'\b(?:Not)?Principal\s*=\s*(\{(?:[^{}]|\$\{[^}]*\})*\}|"[^"]*")')
SECRET_MANAGER_NAMES = {
    "srdp-postgres",
    "postgres-ca",
    "srdp-ducklake-s3-writer",
    "srdp-ducklake-s3-reader",
    "srdp-chart-values",
}
UNGENERATED_SECRETS = {"postgres-ca", "srdp-chart-values"}


def policy_statements(text: str) -> dict[str, str]:
    """Map the Sid of each statement in an HCL policy to the text of that statement."""
    parts = re.split(r'\bSid\s*=\s*"([^"]+)"', text)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def statement_principals(statement: str) -> set[str]:
    """Return every quoted string in the Principal and NotPrincipal values of a statement."""
    return {quoted for value in PRINCIPAL_VALUE.findall(statement) for quoted in re.findall(r'"([^"]*)"', value)}


def assert_allows_only(statement: str, principal: str) -> None:
    """Assert that a statement allows, names one principal, and has no wildcard principal."""
    assert re.findall(r'\bEffect\s*=\s*"([^"]*)"', statement) == ["Allow"]
    assert "NotPrincipal" not in statement
    assert '"*"' not in statement
    assert statement_principals(statement) == {principal}


def resource_block(text: str, resource_type: str) -> list[str]:
    """Return the text of every top-level resource block of one type."""
    pattern = rf'^resource "{resource_type}" "\w+" \{{.*?^\}}'
    return re.findall(pattern, text, re.DOTALL | re.MULTILINE)


@pytest.mark.parametrize(
    "local_file",
    ["backend.hcl", "secrets.sh", "kubeconfig.yaml", "terraform.tfstate", "bootstrap/terraform.tfstate"],
)
def test_stack_files_are_ignored(local_file: str) -> None:
    """Files with keys, endpoints or state never reach git."""
    git = shutil.which("git")
    assert git
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [git, "check-ignore", "--quiet", str(SCALEWAY_DIR / local_file)], cwd=REPO_ROOT, check=False
    )
    assert result.returncode == 0, local_file


def test_secrets_example_has_placeholders_only() -> None:
    """The example names the five keys of scaleway.secrets, each with a CHANGE_ME_ value."""
    text = (SCALEWAY_DIR / "scaleway.secrets.example").read_text()
    pairs = dict(re.findall(r"^(\w+)=(.*)$", text, re.MULTILINE))
    assert set(pairs) == SECRETS_EXAMPLE_KEYS
    assert all(PLACEHOLDER.fullmatch(value) for value in pairs.values()), pairs


@pytest.mark.parametrize("stack", [SCALEWAY_DIR, SCALEWAY_DIR / "bootstrap"], ids=["main", "bootstrap"])
def test_sensitive_outputs_are_marked(stack: Path) -> None:
    """Every output with key, secret, kubeconfig, token or password in its name is sensitive."""
    outputs = sensitive_outputs((stack / "outputs.tf").read_text())
    assert outputs
    exposed = [name for name, sensitive in outputs.items() if SENSITIVE_OUTPUT_NAME.search(name) and not sensitive]
    assert not exposed, exposed


def lakehouse_policy_statements() -> dict[str, str]:
    """Return the statements of the one bucket policy in storage.tf."""
    policies = resource_block((SCALEWAY_DIR / "storage.tf").read_text(), "scaleway_object_bucket_policy")
    assert len(policies) == 1
    return policy_statements(policies[0])


def test_reader_statement_is_read_only() -> None:
    """The DuckLakeReadOnly statement allows only the three read actions."""
    statements = lakehouse_policy_statements()
    reader = statements["DuckLakeReadOnly"]
    assert "NotAction" not in reader
    assert policy_actions(reader)
    assert policy_actions(reader) <= READER_ACTIONS


def test_bucket_policy_names_tofu_app() -> None:
    """The lakehouse bucket policy keeps the tofu application in, so apply can manage the bucket."""
    assert_allows_only(lakehouse_policy_statements()["TofuManage"], TOFU_PRINCIPAL)


@pytest.mark.parametrize(
    ("sid", "principal"),
    [("DuckLakeReadWrite", WRITER_PRINCIPAL), ("DuckLakeReadOnly", READER_PRINCIPAL)],
    ids=["writer", "reader"],
)
def test_ducklake_statement_names_its_app(sid: str, principal: str) -> None:
    """The writer statement names only the writer app, the reader statement only the reader app."""
    assert_allows_only(lakehouse_policy_statements()[sid], principal)


def test_state_bucket_policy_names_only_tofu_app() -> None:
    """The state bucket policy has one statement, for the tofu application only."""
    policies = resource_block((SCALEWAY_DIR / "bootstrap" / "main.tf").read_text(), "scaleway_object_bucket_policy")
    assert len(policies) == 1
    statements = policy_statements(policies[0])
    assert list(statements) == ["TofuStateOnly"]
    assert_allows_only(statements["TofuStateOnly"], TOFU_PRINCIPAL)


def test_flux_paths_are_scaleway_leaf_folders() -> None:
    """Each Kustomization path in flux.tf is a folder of the Scaleway leaf that exists."""
    paths = re.findall(r'\bpath\s*=\s*"([^"]+)"', (SCALEWAY_DIR / "flux.tf").read_text())
    assert paths
    for path in paths:
        assert path.startswith(FLUX_LEAF_PREFIX), path
        assert (REPO_ROOT / path / "kustomization.yaml").is_file(), path


def test_secret_manager_names_match_secrets_toml() -> None:
    """Secret Manager holds the five fixed Secret names, and each generated one is in secrets.toml."""
    text = (SCALEWAY_DIR / "secrets.tf").read_text()
    secrets = resource_block(text, "scaleway_secret")
    assert len(secrets) == 1
    assert re.search(r"^\s*for_each\s*=\s*local\.secret_data$", secrets[0], re.MULTILINE)
    assert re.search(r"^\s*name\s*=\s*each\.key$", secrets[0], re.MULTILINE)
    secret_data = re.search(r"^  secret_data = \{$(.*?)^  \}$", text, re.DOTALL | re.MULTILINE)
    assert secret_data
    names = set(re.findall(r'^    "([\w.-]+)" = \{$', secret_data[1], re.MULTILINE))
    assert names == SECRET_MANAGER_NAMES
    listed = {entry["secret"] for entry in tomllib.loads((REPO_ROOT / "deploy" / "secrets.toml").read_text())["secret"]}
    assert names - UNGENERATED_SECRETS <= listed


def test_no_public_postgres_endpoint() -> None:
    """The database has a private network endpoint, no load balancer and no public exposition."""
    postgres = (SCALEWAY_DIR / "postgres.tf").read_text()
    assert not re.search(r"^\s*load_balancer\s*\{", postgres, re.MULTILINE)
    assert re.search(r"^\s*private_network\s*\{", postgres, re.MULTILINE)
    assert re.search(r"^\s*public_exposition\s*=\s*false$", postgres, re.MULTILINE)


SCALEWAY_CLUSTERS = REPO_ROOT / "deploy" / "gitops" / "clusters" / "scaleway"
LEAF_APPS = SCALEWAY_CLUSTERS / "lakehouse" / "apps"
OVERLAY_DIR = REPO_ROOT / "deploy" / "gitops" / "srdp" / "scaleway"
STORE_NAME = "scaleway-secret-manager"
LB_IP_ANNOTATION = "service.beta.kubernetes.io/scw-loadbalancer-ip-ids"
IPV4 = re.compile(r"\b\d{1,3}(\.\d{1,3}){3}\b")
NODEPORT_VALUES_KEYS = {"traefik-ingress-endpoint", "subnet-cidr"}


@pytest.fixture(scope="module")
def leaf_build() -> list[dict]:
    """Return every document of the Scaleway leaf, built once per module."""
    return [d for d in yaml.safe_load_all(kustomize_build(LEAF_APPS)) if d]


def leaf_release(built: list[dict]) -> dict:
    """Return the HelmRelease srdp of the built Scaleway leaf."""
    return next(d for d in built if d["kind"] == "HelmRelease" and d["metadata"]["name"] == "srdp")


def leaf_documents(built: list[dict], kind: str) -> list[dict]:
    """Return every built document of one kind from the Scaleway leaf."""
    return [d for d in built if d["kind"] == kind]


def test_leaf_traefik_is_a_load_balancer(leaf_build: list[dict]) -> None:
    """The HelmRelease asks for a load balancer with the IP from cluster-vars and the published service."""
    traefik = leaf_release(leaf_build)["spec"]["values"]["traefik"]
    assert traefik["service"]["type"] == "LoadBalancer"
    assert traefik["service"]["annotations"][LB_IP_ANNOTATION] == "${LB_IP_ID}"
    assert traefik["providers"]["kubernetesIngress"]["publishedService"]["enabled"] is True


def test_leaf_values_from_has_no_nodeport_keys(leaf_build: list[dict]) -> None:
    """ValuesFrom drops the NodePort keys and keeps the Postgres and bucket paths."""
    values_from = leaf_release(leaf_build)["spec"]["valuesFrom"]
    assert not {entry["valuesKey"] for entry in values_from} & NODEPORT_VALUES_KEYS
    paths = {entry["targetPath"] for entry in values_from}
    assert {"global.postgresqlHost", "ducklakeStorage.s3.bucket"} <= paths


def test_leaf_external_secrets_use_scaleway_store(leaf_build: list[dict]) -> None:
    """Each ExternalSecret reads the Scaleway store and the store is usable only in namespace srdp."""
    secrets = leaf_documents(leaf_build, "ExternalSecret")
    assert {d["spec"]["target"]["name"] for d in secrets} == SECRET_MANAGER_NAMES
    for secret in secrets:
        assert secret["spec"]["secretStoreRef"] == {"kind": "ClusterSecretStore", "name": STORE_NAME}
        assert secret["spec"]["dataFrom"] == [{"extract": {"key": f"name:{secret['spec']['target']['name']}"}}]
    assert "template" not in next(d for d in secrets if d["metadata"]["name"] == "srdp-chart-values")["spec"]["target"]
    store = leaf_documents(leaf_build, "ClusterSecretStore")[0]
    assert store["metadata"]["name"] == STORE_NAME
    assert store["spec"]["conditions"] == [{"namespaces": ["srdp"]}]


def test_leaf_has_no_ip_or_fixed_domain() -> None:
    """No file of the Scaleway clusters or the overlay holds an IPv4 address or sslip.io, and the domain is a variable."""
    files = [f for root in (SCALEWAY_CLUSTERS, OVERLAY_DIR) for f in root.rglob("*") if f.is_file()]
    assert files
    for file in files:
        text = file.read_text()
        assert not IPV4.search(text), file
        assert "sslip.io" not in text, file
    assert "${SRDP_DOMAIN}" in (LEAF_APPS / "srdp-values.yaml").read_text()


def test_setup_admin_matches_postgres_stack(leaf_build: list[dict]) -> None:
    """setup.pgUser in the leaf patch equals the administrator user_name of the OpenTofu database."""
    user = re.search(r'^\s*user_name\s*=\s*"([^"]+)"', (SCALEWAY_DIR / "postgres.tf").read_text(), re.MULTILINE)
    assert user
    assert leaf_release(leaf_build)["spec"]["values"]["setup"]["pgUser"] == user[1]


def test_scaleway_leaf_render_has_unique_keys(tmp_path: Path, leaf_build: list[dict]) -> None:
    """The packaged chart renders with the leaf values without a duplicate key, and Traefik is a LoadBalancer."""
    if not shutil.which("helm"):
        pytest.skip("needs helm")
    values_file = tmp_path / "leaf-values.yaml"
    values_file.write_text(json.dumps(leaf_release(leaf_build)["spec"]["values"]))
    args = ["helm", "template", "srdp", str(chart_with_layers(tmp_path)), "--namespace", "srdp", "-f", str(values_file)]
    for scalar in PADC_SCALARS:
        args += ["--set", scalar]
    result = subprocess.run(args, capture_output=True, text=True, check=True)  # noqa: S603
    docs = [doc for doc in yaml.load_all(result.stdout, Loader=StrictLoader) if doc]
    assert find(docs, "Service", "srdp-traefik")["spec"]["type"] == "LoadBalancer"


PRELUDE_VARIABLE = re.compile(r"\{\{\s*(_[a-z_]+)\s*\}\}")
SYNTHETIC_SCALEWAY_SECRETS = """SCW_ACCESS_KEY=SCWSYNTHETIC000000000
SCW_SECRET_KEY=synthetic-secret-key
SCW_DEFAULT_ORGANIZATION_ID=synthetic-organization
SCW_DEFAULT_PROJECT_ID=synthetic-project
"""
LEFTOVER_PATHS = ("k8s/v1/regions/", "lb/v1/zones/", "rdb/v1/regions/", "vpc-gw/v2/zones/")
ESO_READY_WAIT = "--for=condition=Ready externalsecret"
STACK_DESTROY = "scaleway destroy -input=false -auto-approve"


def recipe_script(name: str) -> str:
    """Return the text of a recipe with each private prelude variable filled in."""
    return PRELUDE_VARIABLE.sub(lambda match: run_just("--evaluate", match[1]), run_just("--show", name))


def test_justfile_has_scaleway_up_and_down() -> None:
    """The recipe list holds scaleway-up and scaleway-down."""
    assert {"scaleway-up", "scaleway-down"} <= set(run_just("--summary").split())


def test_scaleway_up_sets_flux_branch() -> None:
    """Flux reads the branch that scaleway-up runs from."""
    script = recipe_script("scaleway-up")
    assert "TF_VAR_git_branch" in script
    assert "git branch --show-current" in script


def test_scaleway_up_waits_for_eso_first() -> None:
    """The ExternalSecrets are Ready before local_secrets.py makes the missing Secrets."""
    script = recipe_script("scaleway-up")
    assert ESO_READY_WAIT in script
    assert script.index(ESO_READY_WAIT) < script.index("local_secrets.py kind")


@pytest.mark.parametrize("recipe", ["scaleway-up", "scaleway-down"])
def test_scaleway_recipe_has_no_ip_literal(recipe: str) -> None:
    """The recipe text, with its preludes filled in, holds no IPv4 address."""
    assert not IPV4.search(recipe_script(recipe))


def test_operator_acl_rule_is_optional() -> None:
    """operator_cidr may be null, and then the ACL has no operator rule."""
    variables = (SCALEWAY_DIR / "variables.tf").read_text()
    operator = re.search(r'^variable "operator_cidr" \{.*?^\}', variables, re.DOTALL | re.MULTILINE)
    assert operator
    assert re.search(r"^\s*default\s*=\s*null$", operator[0], re.MULTILINE)
    assert "var.operator_cidr == null ||" in operator[0]
    acl = resource_block((SCALEWAY_DIR / "cluster.tf").read_text(), "scaleway_k8s_acl")
    assert len(acl) == 1
    assert re.search(r'dynamic "acl_rules" \{\s*for_each\s*=\s*var\.operator_cidr == null \? \[\] :', acl[0])


def test_scaleway_down_checks_leftovers() -> None:
    """After the last tofu destroy, the recipe asks the Scaleway API per kind, with the token on stdin."""
    script = recipe_script("scaleway-down")
    assert "tofu destroy" in script
    check = script[script.rindex("tofu destroy") :]
    assert "X-Auth-Token" in check
    assert "--config -" in check
    for path in LEFTOVER_PATHS:
        assert path in check, path


def scaleway_sandbox(tmp_path: Path) -> dict[str, str]:
    """Copy the Justfile into tmp_path with a synthetic secrets file and a uv stub, and return the env of a run."""
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    secrets = tmp_path / ".config" / "srdp-hhs" / "scaleway.secrets"
    secrets.parent.mkdir(parents=True)
    secrets.write_text(SYNTHETIC_SCALEWAY_SECRETS)
    secrets.chmod(0o600)
    write_stub(tmp_path / "uv", "exit 0")
    return {**os.environ, "HOME": str(tmp_path), "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}


def run_recipe(tmp_path: Path, recipe: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run one recipe of the copied Justfile in tmp_path, without stdin."""
    return subprocess.run(  # noqa: S603
        ["just", recipe],  # noqa: S607
        cwd=tmp_path,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )


def down_sandbox(tmp_path: Path, api_count: int, *, ipify: bool = True) -> dict[str, str]:
    """Prepare scaleway-down with stubs: the cluster is gone, and every Scaleway API list counts api_count."""
    ipify_answer = "printf 192.0.2.10" if ipify else "exit 6"
    env = scaleway_sandbox(tmp_path)
    write_stub(tmp_path / "git", "echo testbranch")
    write_stub(tmp_path / "kubectl", "exit 1")
    write_stub(tmp_path / "tofu", f'echo "$(basename "$PWD") $*" >> "{tmp_path}/tofu.log"; exit 1')
    write_stub(
        tmp_path / "curl",
        f"""case " $* " in *" --config - "*) cat > /dev/null;; esac
for arg; do url="$arg"; done
case "$url" in
  https://api.ipify.org) {ipify_answer};;
  https://api.scaleway.com/*) printf '{{"total_count": {api_count}}}';;
  https://s3.*) printf '<ListAllMyBucketsResult><Buckets></Buckets></ListAllMyBucketsResult>';;
  *) exit 7;;
esac""",
    )
    return env


@pytest.mark.skipif(shutil.which("just") is None, reason="needs just")
def test_scaleway_up_stops_without_billing_alert(tmp_path: Path) -> None:
    """A secrets file without SRDP_BILLING_ALERT=set stops the recipe before tofu, also with the variable in the env."""
    env = scaleway_sandbox(tmp_path)
    marker = tmp_path / "tofu-ran"
    write_stub(tmp_path / "tofu", f'touch "{marker}"')
    write_stub(tmp_path / "curl", "exit 1")
    result = run_recipe(tmp_path, "scaleway-up", {**env, "SRDP_BILLING_ALERT": "set"})
    assert result.returncode != 0
    assert "billing alert missing" in result.stderr
    assert not marker.exists()


@pytest.mark.skipif(not (shutil.which("just") and shutil.which("jq")), reason="needs just and jq")
@pytest.mark.parametrize(("api_count", "exit_code"), [(0, 0), (1, 1)], ids=["clean", "leftover"])
def test_scaleway_down_fails_on_leftover(tmp_path: Path, api_count: int, exit_code: int) -> None:
    """Without state, scaleway-down exits 1 when the API counts a resource and 0 when it counts none."""
    result = run_recipe(tmp_path, "scaleway-down", down_sandbox(tmp_path, api_count))
    assert result.returncode == exit_code, result.stderr
    assert f"k8s clusters: {api_count}" in result.stdout


@pytest.mark.skipif(not (shutil.which("just") and shutil.which("jq")), reason="needs just and jq")
def test_scaleway_down_fails_on_failed_destroy(tmp_path: Path) -> None:
    """A failed stack destroy exits 1, keeps the bootstrap and its state, and still runs the leftover check."""
    env = down_sandbox(tmp_path, 0)
    (tmp_path / "deploy" / "opentofu" / "scaleway" / "bootstrap").mkdir(parents=True)
    boot_state = tmp_path / ".config" / "srdp-hhs" / "scaleway-bootstrap.tfstate"
    boot_state.write_text("synthetic state")
    log = tmp_path / "tofu.log"
    write_stub(
        tmp_path / "tofu",
        f"""echo "$(basename "$PWD") $*" >> "{log}"
case "$*" in
  "output -raw state_bucket") printf synthetic-bucket;;
  "output -raw region") printf nl-ams;;
  "output -raw s3_endpoint") printf https://s3.nl-ams.scw.cloud;;
  "output -raw kubeconfig") exit 1;;
  destroy*) [ "$(basename "$PWD")" = bootstrap ] || exit 1;;
esac""",
    )
    result = run_recipe(tmp_path, "scaleway-down", env)
    calls = log.read_text().splitlines()
    assert result.returncode == 1, result.stderr
    assert STACK_DESTROY in calls
    assert not [call for call in calls if call.startswith("bootstrap destroy")]
    assert boot_state.exists()
    assert "k8s clusters: 0" in result.stdout


@pytest.mark.skipif(not (shutil.which("just") and shutil.which("jq")), reason="needs just and jq")
def test_scaleway_down_runs_without_operator_ip(tmp_path: Path) -> None:
    """Without the operator IP, scaleway-down warns, unsets TF_VAR_operator_cidr for tofu and still destroys."""
    env = down_sandbox(tmp_path, 0, ipify=False)
    (tmp_path / "deploy" / "opentofu" / "scaleway" / "bootstrap").mkdir(parents=True)
    (tmp_path / ".config" / "srdp-hhs" / "scaleway-bootstrap.tfstate").write_text("synthetic state")
    log = tmp_path / "tofu.log"
    write_stub(
        tmp_path / "tofu",
        f"""echo "$(basename "$PWD") $* cidr=${{TF_VAR_operator_cidr-unset}}" >> "{log}"
case "$*" in
  "output -raw state_bucket") printf synthetic-bucket;;
  "output -raw region") printf nl-ams;;
  "output -raw s3_endpoint") printf https://s3.nl-ams.scw.cloud;;
  "output -raw kubeconfig") exit 1;;
esac""",
    )
    result = run_recipe(tmp_path, "scaleway-down", {**env, "TF_VAR_operator_cidr": "192.0.2.20/32"})
    destroys = [call for call in log.read_text().splitlines() if " destroy " in call]
    assert result.returncode == 0, result.stderr
    assert "TF_VAR_operator_cidr stays unset" in result.stderr
    assert [call.split()[0] for call in destroys] == ["scaleway", "bootstrap"]
    assert all(call.endswith("cidr=unset") for call in destroys), destroys
    assert "k8s clusters: 0" in result.stdout
