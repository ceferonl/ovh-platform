"""Check the Azure test-run OpenTofu root offline, without credentials."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from srdp.setup.local_secrets import load_secrets

REPO_ROOT = Path(__file__).resolve().parents[2]
AZURE_DIR = REPO_ROOT / "deploy" / "opentofu" / "azure"
EXTERNALSECRETS = REPO_ROOT / "deploy" / "kubernetes" / "azure" / "externalsecrets.yaml"
RESOURCE_SECRETS = {"srdp-postgres", "srdp-chart-values", "postgres-ca"}
TOFU = shutil.which("tofu")
TOFU_TIMEOUT_SECONDS = 300
SENSITIVE_OUTPUT_NAME = re.compile(r"^(?!key_vault_).*(kubeconfig|password|secret|token|key)")

needs_tofu = pytest.mark.skipif(TOFU is None, reason="tofu is not installed")
tofu_group = pytest.mark.xdist_group("tofu")


def run_tofu(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run tofu with fixed arguments and return the finished process."""
    assert TOFU
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [TOFU, *args], cwd=cwd, check=False, capture_output=True, text=True, timeout=TOFU_TIMEOUT_SECONDS
    )


@needs_tofu
@tofu_group
def test_azure_root_is_formatted() -> None:
    """Every file in the Azure root passes tofu fmt."""
    result = run_tofu("fmt", "-check", "-recursive", str(AZURE_DIR), cwd=REPO_ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


@needs_tofu
@tofu_group
def test_azure_root_validates(tmp_path: Path) -> None:
    """The Azure root initialises without backend and validates, in a copy."""
    root = tmp_path / "azure"
    shutil.copytree(AZURE_DIR, root, ignore=shutil.ignore_patterns(".terraform", "*.tfstate"))
    init = run_tofu("init", "-backend=false", "-input=false", cwd=root)
    assert init.returncode == 0, init.stdout + init.stderr
    validate = run_tofu("validate", cwd=root)
    assert validate.returncode == 0, validate.stdout + validate.stderr


def test_azure_sensitive_outputs_are_marked() -> None:
    """Every output named kubeconfig, password, secret, token or key (not key_vault_*) has sensitive = true."""
    outputs = re.findall(
        r'^output "(\w+)" \{(.*?)^\}', (AZURE_DIR / "outputs.tf").read_text(), re.DOTALL | re.MULTILINE
    )
    secret_outputs = [(name, body) for name, body in outputs if SENSITIVE_OUTPUT_NAME.search(name)]
    assert secret_outputs
    exposed = [name for name, body in secret_outputs if not re.search(r"^\s*sensitive\s*=\s*true$", body, re.MULTILINE)]
    assert not exposed, exposed


@pytest.mark.parametrize("local_file", ["terraform.tfstate", "x.tfvars", ".terraform/x"])
def test_azure_state_stays_out_of_git(local_file: str) -> None:
    """State, variable files and the provider cache never reach git."""
    git = shutil.which("git")
    assert git
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [git, "check-ignore", "--quiet", str(AZURE_DIR / local_file)], cwd=REPO_ROOT, check=False
    )
    assert result.returncode == 0, local_file


def test_azure_root_pins_region_and_tier() -> None:
    """The region and sizes default to what the live run used, and AKS uses the Free tier with Cilium."""
    variables = (AZURE_DIR / "variables.tf").read_text()
    defaults = dict(re.findall(r'variable "(\w+)" \{[^}]*?default\s*=\s*"([^"]+)"', variables))
    assert defaults["location"] == "swedencentral"
    assert defaults["node_vm_size"] == "Standard_D4s_v6"
    assert defaults["postgres_sku_name"] == "GP_Standard_D2ads_v5"
    aks = (AZURE_DIR / "aks.tf").read_text()
    assert re.search(r'^\s*sku_tier\s*=\s*"Free"$', aks, re.MULTILINE)
    assert re.search(r'^\s*network_data_plane\s*=\s*"cilium"$', aks, re.MULTILINE)


def test_postgres_size_is_a_variable() -> None:
    """The size of the Flexible Server is a variable, because a region can run out of capacity for one size."""
    postgres = (AZURE_DIR / "postgres.tf").read_text()
    assert re.search(r"^  sku_name\s*= var\.postgres_sku_name$", postgres, re.MULTILINE)


def test_second_apply_keeps_azure_defaults() -> None:
    """Values that Azure fills in stay as they are, because a second apply that resets the zone fails."""
    server = (AZURE_DIR / "postgres.tf").read_text()
    subnet = (AZURE_DIR / "network.tf").read_text().split('resource "azurerm_subnet" "postgres"')[1]
    pool = (AZURE_DIR / "aks.tf").read_text().split("default_node_pool {")[1]
    assert re.search(r"^\s*ignore_changes\s*= \[zone\]$", server, re.MULTILINE)
    assert re.search(r'^\s*service_endpoints\s*= \["Microsoft\.Storage"\]$', subnet, re.MULTILINE)
    assert re.search(r'upgrade_settings \{\s*max_surge\s*= "10%"', pool)


def test_azurerm_stays_inside_resource_group() -> None:
    """The provider neither registers resource providers nor purges a soft-deleted vault."""
    versions = (AZURE_DIR / "versions.tf").read_text()
    assert 'resource_provider_registrations = "none"' in versions
    assert "purge_soft_delete_on_destroy = false" in versions


def test_cloud_names_are_generic() -> None:
    """No Azure resource name holds srdp or hhs. Vault secrets keep the names of their cluster Secrets."""
    blocks = [
        block
        for path in sorted(AZURE_DIR.glob("*.tf"))
        for block in re.findall(r'^resource "(\w+)" "\w+" \{(.*?)^\}', path.read_text(), re.DOTALL | re.MULTILINE)
    ]
    names = [
        name
        for kind, body in blocks
        if kind != "azurerm_key_vault_secret"
        for name in re.findall(r'^  (?:name|administrator_login)\s+= "(.*)"$', body, re.MULTILINE)
    ]
    assert names
    assert [name for name in names if re.search("srdp|hhs", name)] == []


def test_keyvault_secrets_match_secrets_toml() -> None:
    """Every Secret and key in keyvault-secrets.json is in deploy/secrets.toml with the same format."""
    declared = json.loads((AZURE_DIR / "keyvault-secrets.json").read_text())
    assert declared
    toml_formats = {(item.secret, item.key): item.format for item in load_secrets()}
    for secret, keys in declared.items():
        for key, fmt in keys.items():
            assert toml_formats.get((secret, key)) == fmt, (secret, key, fmt)


def test_keyvault_secrets_skip_placeholders() -> None:
    """Nobody generates a placeholder, so keyvault-secrets.json holds none."""
    declared = json.loads((AZURE_DIR / "keyvault-secrets.json").read_text())
    formats = {fmt for keys in declared.values() for fmt in keys.values()}
    assert "placeholder" not in formats


def test_generated_secrets_have_no_keepers() -> None:
    """A second apply keeps every generated secret, because no random resource has keepers."""
    files = sorted(AZURE_DIR.glob("*.tf"))
    assert files
    with_keepers = [path.name for path in files if "keepers" in path.read_text()]
    assert not with_keepers, with_keepers


def test_random_id_feeds_only_garage_key_id() -> None:
    """Only the Garage key ID uses random_id, because its hex output is not sensitive."""
    text = (AZURE_DIR / "secrets.tf").read_text()
    assert len(re.findall(r'^resource "random_id" ', text, re.MULTILINE)) == 1
    assert re.search(r'^resource "random_id" "garage" \{', text, re.MULTILINE)
    assert "random_id.hex" not in text
    assert re.search(r'^resource "random_bytes" "hex" \{', text, re.MULTILINE)


def test_ingress_ip_goes_after_aks_on_destroy() -> None:
    """The public IP depends on the cluster, so destroy removes AKS and its load balancer first."""
    ingress = (AZURE_DIR / "ingress.tf").read_text()
    ip = re.search(r'^resource "azurerm_public_ip" "\w+" \{(.*?)^\}', ingress, re.DOTALL | re.MULTILINE)
    assert ip
    depends = re.search(r"depends_on\s*=\s*\[(.*?)\]", ip[1], re.DOTALL)
    assert depends
    assert "azurerm_kubernetes_cluster.main" in depends[1]
    assert "azurerm_consumption_budget_resource_group.test" in depends[1]
    assert "var.location" in ip[1]
    assert re.search(r"ignore_changes\s*=\s*\[tags\]", ip[1])


def test_fresh_identities_declare_principal_type() -> None:
    """Role assignments for new identities set principal_type, the own account does not."""
    text = "".join(path.read_text() for path in AZURE_DIR.glob("*.tf"))
    for name in ("aks_ingress_ip", "eso_reader"):
        body = re.search(rf'^resource "azurerm_role_assignment" "{name}" \{{(.*?)^\}}', text, re.DOTALL | re.MULTILINE)
        assert body, name
        assert re.search(r'^\s*principal_type\s*=\s*"ServicePrincipal"$', body[1], re.MULTILINE), name
    officer = re.search(
        r'^resource "azurerm_role_assignment" "vault_officer" \{(.*?)^\}', text, re.DOTALL | re.MULTILINE
    )
    assert officer
    assert "principal_type" not in officer[1]


@pytest.mark.parametrize("name", ["budget_amount", "budget_contact_email"])
def test_budget_variables_are_sensitive(name: str) -> None:
    """The budget amount and the contact address stay out of plan output."""
    text = (AZURE_DIR / "variables.tf").read_text()
    body = re.search(rf'^variable "{name}" \{{(.*?)^\}}', text, re.DOTALL | re.MULTILINE)
    assert body
    assert re.search(r"^\s*sensitive\s*=\s*true$", body[1], re.MULTILINE)


def test_keyvault_secrets_json_skips_resource_secrets() -> None:
    """Secrets.tf writes three Secrets from resources, so keyvault-secrets.json must not list them."""
    declared = json.loads((AZURE_DIR / "keyvault-secrets.json").read_text())
    assert not RESOURCE_SECRETS & declared.keys()


def test_keyvault_secrets_skip_oauth2_proxy() -> None:
    """Azure-up creates srdp-oauth2-proxy in the cluster, so Key Vault does not hold it."""
    declared = json.loads((AZURE_DIR / "keyvault-secrets.json").read_text())
    assert "srdp-oauth2-proxy" not in declared


def test_postgres_ca_holds_public_certificates_only() -> None:
    """The CA bundle holds at least two certificates and no private key."""
    pem = (AZURE_DIR / "postgres-ca.pem").read_text()
    assert pem.count("BEGIN CERTIFICATE") >= 2
    assert "PRIVATE KEY" not in pem


def test_postgres_has_no_public_access() -> None:
    """The PostgreSQL server accepts private traffic only."""
    postgres = (AZURE_DIR / "postgres.tf").read_text()
    assert re.search(r"^\s*public_network_access_enabled\s*=\s*false$", postgres, re.MULTILINE)


def test_dns_records_use_variables_only() -> None:
    """Ingress.tf has no IPv4 address and no literal zone name, and both records read var.dns_zone."""
    ingress = (AZURE_DIR / "ingress.tf").read_text()
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", ingress)
    assert not re.search(r'"[a-z0-9-]+(\.[a-z0-9-]+)*\.(nl|com|eu|org|net|io)"', ingress)
    records = re.findall(r'^resource "ovh_domain_zone_record" "\w+" \{(.*?)^\}', ingress, re.DOTALL | re.MULTILINE)
    assert len(records) == 2
    assert all(re.search(r"^\s*zone\s*=\s*var\.dns_zone$", body, re.MULTILINE) for body in records)
    assert all(re.search(r'^\s*fieldtype\s*=\s*"A"$', body, re.MULTILINE) for body in records)
    assert all(re.search(r"^\s*ttl\s*=\s*60$", body, re.MULTILINE) for body in records)


def test_ingress_ip_lives_in_own_resource_group() -> None:
    """The public IP sits in the maintainer resource group, and AKS gets Network Contributor on it."""
    ingress = (AZURE_DIR / "ingress.tf").read_text()
    ip = re.search(r'^resource "azurerm_public_ip" "\w+" \{(.*?)^\}', ingress, re.DOTALL | re.MULTILINE)
    assert ip
    assert "data.azurerm_resource_group.test.name" in ip[1]
    assert re.search(r'^\s*sku\s*=\s*"Standard"$', ip[1], re.MULTILINE)
    assert re.search(r'^\s*allocation_method\s*=\s*"Static"$', ip[1], re.MULTILINE)
    assert '"Network Contributor"' in ingress
    assert "azurerm_kubernetes_cluster.main.identity[0].principal_id" in ingress


def test_ovh_provider_reads_credentials_from_env() -> None:
    """The ovh provider block is empty, so credentials come from OVH_* environment variables."""
    versions = (AZURE_DIR / "versions.tf").read_text()
    assert re.search(r'^provider "ovh" \{\}$', versions, re.MULTILINE)


def test_dns_variables_have_no_default() -> None:
    """The DNS zone and subdomain have no default, and the outputs expose the IP and the domain."""
    variables = (AZURE_DIR / "variables.tf").read_text()
    for name in ("dns_zone", "dns_subdomain"):
        body = re.search(rf'variable "{name}" \{{(.*?)^\}}', variables, re.DOTALL | re.MULTILINE)
        assert body, name
        assert "default" not in body[1], name
    outputs = (AZURE_DIR / "outputs.tf").read_text()
    assert 'output "ingress_ip"' in outputs
    assert re.search(r'output "domain" \{.*?"\$\{var\.dns_subdomain\}\.\$\{var\.dns_zone\}"', outputs, re.DOTALL)


def resource_body(file_name: str, kind: str, name: str) -> str:
    """Return the body of one resource block of the Azure root."""
    text = (AZURE_DIR / file_name).read_text()
    match = re.search(rf'^resource "{kind}" "{name}" \{{(.*?)^\}}', text, re.DOTALL | re.MULTILINE)
    assert match, (kind, name)
    return match[1]


def test_kafka_pool_follows_the_switch() -> None:
    """The pool of the brokers has three nodes with label workload=kafka, only with integration_enabled."""
    pool = resource_body("aks.tf", "azurerm_kubernetes_cluster_node_pool", "kafka")
    assert re.search(r"^\s*count\s*=\s*var\.integration_enabled \? 1 : 0$", pool, re.MULTILINE)
    assert re.search(r'^\s*name\s*=\s*"kafka"$', pool, re.MULTILINE)
    assert re.search(r'^\s*mode\s*=\s*"User"$', pool, re.MULTILINE)
    assert re.search(r"^\s*node_count\s*=\s*3$", pool, re.MULTILINE)
    assert re.search(r"^\s*vm_size\s*=\s*var\.node_vm_size$", pool, re.MULTILINE)
    assert re.search(r"^\s*vnet_subnet_id\s*=\s*azurerm_subnet\.aks\.id$", pool, re.MULTILINE)
    assert re.search(r'upgrade_settings \{\s*max_surge\s*=\s*"10%"', pool)
    assert re.search(r'node_labels\s*=\s*\{\s*workload\s*=\s*"kafka"\s*\}', pool)
    assert "node_taints" not in pool


def test_logical_wal_follows_the_switch() -> None:
    """The server writes logical WAL for Debezium, only with integration_enabled."""
    wal = resource_body("postgres.tf", "azurerm_postgresql_flexible_server_configuration", "wal_level")
    assert re.search(r"^\s*count\s*=\s*var\.integration_enabled \? 1 : 0$", wal, re.MULTILINE)
    assert re.search(r"^\s*server_id\s*=\s*azurerm_postgresql_flexible_server\.main\.id$", wal, re.MULTILINE)
    assert re.search(r'^\s*name\s*=\s*"wal_level"$', wal, re.MULTILINE)
    assert re.search(r'^\s*value\s*=\s*"logical"$', wal, re.MULTILINE)


def test_integration_is_off_by_default() -> None:
    """The lakehouse run of azure-up gets no node pool for Kafka."""
    text = (AZURE_DIR / "variables.tf").read_text()
    body = re.search(r'^variable "integration_enabled" \{(.*?)^\}', text, re.DOTALL | re.MULTILINE)
    assert body
    assert re.search(r"^\s*type\s*=\s*bool$", body[1], re.MULTILINE)
    assert re.search(r"^\s*default\s*=\s*false$", body[1], re.MULTILINE)


def test_keyvault_holds_integration_keys() -> None:
    """Key Vault generates the CDC password and the four keys that Gravitee reads from integration-gravitee."""
    declared = json.loads((AZURE_DIR / "keyvault-secrets.json").read_text())
    assert "cdc-password" in declared["srdp-hr-source"]
    gravitee = declared["srdp-gravitee"]
    assert {"admin-password", "jwt-secret", "node-password", "properties-encryption-secret"} <= gravitee.keys()
    # Gravitee uses the value as an AES key of 32 bytes.
    assert gravitee["properties-encryption-secret"] == "alnum:32"


# The code locations of path C each name their own S3 Secret. Both read the one writer key of this cloud.
WRITER_ALIASES = {"srdp-ducklake-s3-cbs-example", "srdp-ducklake-s3-hr"}


def externalsecrets() -> list[dict[str, Any]]:
    """Return the ExternalSecrets of the Azure test run."""
    return [d for d in yaml.safe_load_all(EXTERNALSECRETS.read_text()) if d and d["kind"] == "ExternalSecret"]


def test_externalsecrets_match_keyvault_secrets() -> None:
    """One ExternalSecret exists per Secret in keyvault-secrets.json and per Secret that secrets.tf writes."""
    declared = json.loads((AZURE_DIR / "keyvault-secrets.json").read_text())
    names = [d["metadata"]["name"] for d in externalsecrets()]
    assert sorted(names) == sorted(declared.keys() | RESOURCE_SECRETS | WRITER_ALIASES)


def test_externalsecrets_read_azure_key_vault() -> None:
    """Each ExternalSecret reads the Key Vault secret of its own name into a Secret of that name."""
    docs = externalsecrets()
    assert docs
    for doc in docs:
        name = doc["metadata"]["name"]
        spec = doc["spec"]
        assert doc["apiVersion"] == "external-secrets.io/v1"
        assert doc["metadata"]["namespace"] == "srdp"
        assert spec["secretStoreRef"] == {"kind": "ClusterSecretStore", "name": "azure-key-vault"}
        assert spec["target"]["name"] == name
        if name in WRITER_ALIASES:
            assert spec["dataFrom"] == [{"extract": {"key": "srdp-ducklake-s3-writer"}}]
        elif name == "postgres-ca":
            assert spec["data"] == [{"secretKey": "ca.crt", "remoteRef": {"key": name, "property": "ca\\.crt"}}]
        else:
            assert spec["dataFrom"] == [{"extract": {"key": name}}]
