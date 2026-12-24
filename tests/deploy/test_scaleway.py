"""Check the Scaleway lakehouse stack files offline, without credentials."""

import json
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


LEAF_APPS = REPO_ROOT / "deploy" / "gitops" / "clusters" / "scaleway" / "lakehouse" / "apps"
OVERLAY_DIR = REPO_ROOT / "deploy" / "gitops" / "srdp" / "scaleway"
STORE_NAME = "scaleway-secret-manager"
LB_IP_ANNOTATION = "service.beta.kubernetes.io/scw-loadbalancer-ip-ids"
IPV4 = re.compile(r"\b\d{1,3}(\.\d{1,3}){3}\b")
NODEPORT_VALUES_KEYS = {"traefik-ingress-endpoint", "subnet-cidr"}


def leaf_release() -> dict:
    """Return the HelmRelease srdp of the built Scaleway leaf."""
    built = yaml.safe_load_all(kustomize_build(LEAF_APPS))
    return next(d for d in built if d and d["kind"] == "HelmRelease" and d["metadata"]["name"] == "srdp")


def leaf_documents(kind: str) -> list[dict]:
    """Return every built document of one kind from the Scaleway leaf."""
    return [d for d in yaml.safe_load_all(kustomize_build(LEAF_APPS)) if d and d["kind"] == kind]


def test_leaf_traefik_is_a_load_balancer() -> None:
    """The HelmRelease asks for a load balancer with the IP from cluster-vars and the published service."""
    traefik = leaf_release()["spec"]["values"]["traefik"]
    assert traefik["service"]["type"] == "LoadBalancer"
    assert traefik["service"]["annotations"][LB_IP_ANNOTATION] == "${LB_IP_ID}"
    assert traefik["providers"]["kubernetesIngress"]["publishedService"]["enabled"] is True


def test_leaf_values_from_has_no_nodeport_keys() -> None:
    """ValuesFrom drops the NodePort keys and keeps the Postgres and bucket paths."""
    values_from = leaf_release()["spec"]["valuesFrom"]
    assert not {entry["valuesKey"] for entry in values_from} & NODEPORT_VALUES_KEYS
    paths = {entry["targetPath"] for entry in values_from}
    assert {"global.postgresqlHost", "ducklakeStorage.s3.bucket"} <= paths


def test_leaf_external_secrets_use_scaleway_store() -> None:
    """Each ExternalSecret reads the Scaleway store and the store is usable only in namespace srdp."""
    secrets = leaf_documents("ExternalSecret")
    assert {d["spec"]["target"]["name"] for d in secrets} == SECRET_MANAGER_NAMES
    for secret in secrets:
        assert secret["spec"]["secretStoreRef"] == {"kind": "ClusterSecretStore", "name": STORE_NAME}
        assert secret["spec"]["dataFrom"] == [{"extract": {"key": f"name:{secret['spec']['target']['name']}"}}]
    assert "template" not in next(d for d in secrets if d["metadata"]["name"] == "srdp-chart-values")["spec"]["target"]
    store = leaf_documents("ClusterSecretStore")[0]
    assert store["metadata"]["name"] == STORE_NAME
    assert store["spec"]["conditions"] == [{"namespaces": ["srdp"]}]
    assert "ducklake-s3-writer" not in json.dumps(store)


def test_leaf_has_no_ip_or_fixed_domain() -> None:
    """No file of the leaf or the overlay holds an IPv4 address or sslip.io, and the domain is a variable."""
    files = [f for root in (LEAF_APPS.parent, OVERLAY_DIR) for f in root.rglob("*") if f.is_file()]
    assert files
    for file in files:
        text = file.read_text()
        assert not IPV4.search(text), file
        assert "sslip.io" not in text, file
    assert "${SRDP_DOMAIN}" in (LEAF_APPS / "srdp-values.yaml").read_text()


def test_setup_admin_matches_postgres_stack() -> None:
    """setup.pgUser in the leaf patch equals the administrator user_name of the OpenTofu database."""
    user = re.search(r'^\s*user_name\s*=\s*"([^"]+)"', (SCALEWAY_DIR / "postgres.tf").read_text(), re.MULTILINE)
    assert user
    assert leaf_release()["spec"]["values"]["setup"]["pgUser"] == user[1]


def test_scaleway_leaf_render_has_unique_keys(tmp_path: Path) -> None:
    """The packaged chart renders with the leaf values without a duplicate key, and Traefik is a LoadBalancer."""
    if not shutil.which("helm"):
        pytest.skip("needs helm")
    values_file = tmp_path / "leaf-values.yaml"
    values_file.write_text(json.dumps(leaf_release()["spec"]["values"]))
    args = ["helm", "template", "srdp", str(chart_with_layers(tmp_path)), "--namespace", "srdp", "-f", str(values_file)]
    for scalar in PADC_SCALARS:
        args += ["--set", scalar]
    result = subprocess.run(args, capture_output=True, text=True, check=True)  # noqa: S603
    docs = [doc for doc in yaml.load_all(result.stdout, Loader=StrictLoader) if doc]
    assert find(docs, "Service", "srdp-traefik")["spec"]["type"] == "LoadBalancer"
