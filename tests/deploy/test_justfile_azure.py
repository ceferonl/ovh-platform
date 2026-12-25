# SPDX-License-Identifier: MPL-2.0
"""Check the Azure test-run recipes with stub tools, offline."""

import os
import re
import shutil
import stat
import subprocess
import tomllib
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
JUSTFILE = REPO_ROOT / "Justfile"
JUST = shutil.which("just")
REAL_UV = shutil.which("uv")
OUTPUTS_TF = REPO_ROOT / "deploy" / "opentofu" / "azure" / "outputs.tf"
REGISTRY = tomllib.loads((REPO_ROOT / "srdp.toml").read_text())["deploy"]["registry"]
ESO_HELMRELEASE = REPO_ROOT / "deploy" / "gitops" / "platform" / "base" / "helmrelease.yaml"
RECIPE_TIMEOUT_SECONDS = 180
# A common login umask, so that a file the recipe does not protect ends up world-readable.
RECIPE_UMASK = 0o022
OPEN_MODE = 0o644

SETTINGS = {
    "ARM_SUBSCRIPTION_ID": "subscription-example",
    "TF_VAR_resource_group_name": "rg-example",
    "TF_VAR_budget_amount": "budget-example",
    "TF_VAR_budget_contact_email": "ops@example.test",
    "TF_VAR_api_authorized_cidrs": "cidr-example",
    "TF_VAR_dns_zone": "example.test",
    "TF_VAR_dns_subdomain": "lake",
    "TF_VAR_kube_version": "1.99",
}
DNS_SETTINGS = {"OVH_ENDPOINT": "ovh-eu", "OVH_CLIENT_ID": "client-example", "OVH_CLIENT_SECRET": "secret-example"}
DOMAIN = "lake.example.test"
OUTPUTS = {
    "kubeconfig": "apiVersion: v1\nkind: Config\n",
    "domain": DOMAIN,
    "postgres_host": "pg.example.internal",
    "postgres_port": "5432",
    "key_vault_url": "https://kv.example.test/",
    "eso_client_id": "eso-client-example",
    "ingress_ip_name": "pip-example",
    "node_resource_group": "rg-example-nodes",
    "key_vault_name": "kv-example",
}
AZURE_LAYERS = [
    "values.yaml",
    "values-prod.example.yaml",
    "values-platform.yaml",
    "values-hr.yaml",
    "values-padc.yaml",
    "values-azure.yaml",
]
CHART = "deploy/kubernetes/srdp-chart"
BUDGET_TARGET = "-target=azurerm_consumption_budget_resource_group.test"
EXTERNALSECRETS_APPLY = "kubectl apply -f deploy/kubernetes/azure/externalsecrets.yaml"
NODE_GROUP_MAX_CHECKS = 10
OUTPUT_READ = r"output -(?:raw|json)"
AZURE_RECIPES = ("_azure-tofu", "azure-up", "azure-integration-up", "azure-down", "azure-testset")
AMBIENT_PREFIXES = ("ARM_", "TF_VAR_", "OVH_", "AZURE_")
AMBIENT_NAMES = ("KUBECONFIG", "SSL_CERT_FILE", "SRDP_PROJECT_ID", "DEMO_CLIENTS_FILE")

pytestmark = pytest.mark.skipif(JUST is None, reason="just is not installed")


class Stubs(NamedTuple):
    """The environment, the files and the folders of one stub run."""

    env: dict[str, str]
    log: Path
    home: Path
    outputs: Path
    helm_srdp_args: Path


def write_stub(path: Path, body: str) -> None:
    """Write an executable shell stub."""
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def write_settings(path: Path, settings: dict[str, str]) -> None:
    """Write a KEY=value settings file."""
    path.write_text("".join(f"{key}={value}\n" for key, value in settings.items()))


def write_stubs(stub_dir: Path) -> None:
    """Write stubs for tofu, az, helm, kubectl, uv, curl and sleep that log their calls."""
    write_stub(
        stub_dir / "tofu",
        'echo "tofu $*" >> "$STUB_LOG"\n'
        'echo "tofu-env OVH_CLIENT_ID=${OVH_CLIENT_ID-unset}" >> "$STUB_LOG"\n'
        'case "$1" in -chdir=*) shift ;; esac\n'
        'echo "tofu-switch $1 TF_VAR_integration_enabled=${TF_VAR_integration_enabled-unset}" >> "$STUB_LOG"\n'
        'case "$1" in\n'
        '  init) echo "Initializing the backend..." ;;\n'
        # Like OpenTofu 1.13: -raw on a state without outputs prints a warning on stdout and exits 0, -json exits 1.
        '  output) if [ "$2" = -raw ] && [ -z "$(ls "$STUB_OUTPUTS")" ]; then echo "Warning: No outputs found"; exit 0; fi\n'
        '    if [ ! -f "$STUB_OUTPUTS/$3" ]; then echo "Output \\"$3\\" not found" >&2; exit 1; fi\n'
        '    if [ "$2" = -json ]; then jq -Rs . "$STUB_OUTPUTS/$3"; else cat "$STUB_OUTPUTS/$3"; fi ;;\n'
        '  state) if [ -f "$STUB_STATE" ]; then cat "$STUB_STATE"; fi ;;\n'
        "esac\n"
        "exit 0\n",
    )
    write_stub(
        stub_dir / "az",
        'echo "az $*" >> "$STUB_LOG"\n'
        'case "$1 $2" in\n'
        '  "resource list") if [ -f "$STUB_AZ_RESOURCES" ]; then cat "$STUB_AZ_RESOURCES"; fi ;;\n'
        '  "group exists") echo "${STUB_AZ_GROUP_EXISTS:-false}" ;;\n'
        "esac\n"
        "exit 0\n",
    )
    write_stub(
        stub_dir / "helm",
        'echo "helm $*" >> "$STUB_LOG"\n'
        'case "$1 $2 $3" in "upgrade --install srdp") printf \'%s\\n\' "$@" > "$STUB_HELM_SRDP" ;; esac\n'
        'if [ "$1" = package ]; then find -L "$2/files" -name "*.json" | sed "s|^$2/|packaged |" >> "$STUB_LOG"; fi\n'
        'case "$1 $2" in "get values") printf \'{"global":{"domain":"%s"}}\\n\' "$STUB_DOMAIN" ;; esac\n'
        "exit 0\n",
    )
    write_stub(
        stub_dir / "kubectl",
        'echo "kubectl $*" >> "$STUB_LOG"\n'
        "for arg; do\n"
        '  case "$arg" in --from-file=*) spec="${arg#--from-file=}"; '
        'echo "from-file ${spec%%=*}=$(cat "${spec#*=}")" >> "$STUB_LOG" ;; esac\n'
        "done\n"
        'case "$*" in\n'
        '  *"get secret srdp-oauth2-proxy"*) if [ -z "$STUB_OAUTH2_EXISTS" ]; then echo NotFound >&2; exit 1; fi ;;\n'
        "  *\"create namespace\"*) printf 'apiVersion: v1\\nkind: Namespace\\nmetadata:\\n  name: srdp\\n' ;;\n"
        '  *"apply -f -"*) echo "stdin: ---" >> "$STUB_LOG"; sed "s/^/stdin: /" >> "$STUB_LOG" ;;\n'
        "  *\"get configmap srdp-oeapi\"*) printf 'project-example' ;;\n"
        "esac\n"
        "exit 0\n",
    )
    write_stub(
        stub_dir / "uv",
        'case "$*" in\n'
        '  *local_secrets.py*) echo "uv $* KUBECONFIG=${KUBECONFIG-unset}" >> "$STUB_LOG"; exit 0 ;;\n'
        "  *test_cloudrun.py*)\n"
        '    echo "testset SRDP_DOMAIN=$SRDP_DOMAIN SRDP_TESTSET_TARGET=$SRDP_TESTSET_TARGET" >> "$STUB_LOG"\n'
        '    echo "testset SRDP_PROJECT_ID=${SRDP_PROJECT_ID-unset} KUBECONFIG=${KUBECONFIG-unset}" >> "$STUB_LOG"\n'
        '    echo "testset DEMO_CLIENTS_FILE=${DEMO_CLIENTS_FILE-unset}" >> "$STUB_LOG"\n'
        "    exit 0 ;;\n"
        '  *platform_release.py*) echo "uv $*" >> "$STUB_LOG" ;;\n'
        "esac\n"
        f'HOME="$REAL_HOME" exec {REAL_UV} "$@"\n',
    )
    write_stub(stub_dir / "curl", 'echo "curl $*" >> "$STUB_LOG"\nexit "${STUB_CURL_EXIT:-0}"\n')
    write_stub(stub_dir / "sleep", 'echo "sleep $*" >> "$STUB_LOG"\n')


@pytest.fixture
def stubs(tmp_path: Path) -> Stubs:
    """Create stub tools on PATH, a home with synthetic settings, and the tofu outputs."""
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    write_stubs(stub_dir)
    home = tmp_path / "home"
    config = home / ".config" / "platform"
    config.mkdir(parents=True)
    write_settings(config / "azure.secrets", SETTINGS)
    write_settings(config / "azure-dns.secrets", DNS_SETTINGS)
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    for name, value in OUTPUTS.items():
        (outputs / name).write_text(value)
    log = tmp_path / "log.txt"
    helm_srdp_args = tmp_path / "helm-srdp-args"
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(AMBIENT_PREFIXES) and key not in AMBIENT_NAMES
    }
    env.update(
        PATH=f"{stub_dir}{os.pathsep}{os.environ['PATH']}",
        HOME=str(home),
        REAL_HOME=os.environ["HOME"],
        STUB_LOG=str(log),
        STUB_OUTPUTS=str(outputs),
        STUB_STATE=str(tmp_path / "state.txt"),
        STUB_AZ_RESOURCES=str(tmp_path / "resources.txt"),
        STUB_HELM_SRDP=str(helm_srdp_args),
        STUB_DOMAIN=DOMAIN,
    )
    return Stubs(env, log, home, outputs, helm_srdp_args)


def clear_outputs(stubs: Stubs) -> None:
    """Leave no output in the state, like after a destroy."""
    for path in stubs.outputs.iterdir():
        path.unlink()


def config_dir(stubs: Stubs) -> Path:
    """Return the folder of the Azure settings, state and kubeconfig."""
    return stubs.home / ".config" / "platform"


def kubeconfig_path(stubs: Stubs) -> Path:
    """Return the path where azure-up writes the kubeconfig."""
    return config_dir(stubs) / "kubeconfig-azure.yaml"


def run_recipe(env: dict[str, str], recipe: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a Justfile recipe with the stub environment."""
    assert JUST is not None
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), "--working-directory", str(REPO_ROOT), recipe, *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=RECIPE_TIMEOUT_SECONDS,
        umask=RECIPE_UMASK,
    )


def run_ok(stubs: Stubs, recipe: str) -> list[str]:
    """Run a recipe, check that it exits 0 and return the log lines."""
    result = run_recipe(stubs.env, recipe)
    assert result.returncode == 0, result.stderr
    return read_log(stubs.log)


def read_log(log: Path) -> list[str]:
    """Return the log lines, or an empty list when the log does not exist."""
    return log.read_text().splitlines() if log.exists() else []


def first_index(lines: list[str], needle: str) -> int:
    """Return the index of the first log line that contains the needle."""
    return next(i for i, line in enumerate(lines) if needle in line)


def helm_srdp_argv(stubs: Stubs) -> list[str]:
    """Return the argv of the helm call that installs the srdp release."""
    return stubs.helm_srdp_args.read_text().splitlines()


def values_after(argv: list[str], flag: str) -> list[str]:
    """Return every value that follows the flag in an argv."""
    return [argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == flag]


def test_azure_up_applies_budget_first(stubs: Stubs) -> None:
    """The first tofu apply targets only the budget, the full apply comes after it."""
    applies = [line for line in run_ok(stubs, "azure-up") if line.startswith("tofu ") and " apply " in f"{line} "]
    assert BUDGET_TARGET in applies[0]
    full = [i for i, line in enumerate(applies) if "-target=" not in line]
    assert full
    assert full[0] > 0


def test_azure_tofu_keeps_state_in_config(stubs: Stubs) -> None:
    """Tofu init uses the state file in ~/.config/platform and never asks for input."""
    inits = [line for line in run_ok(stubs, "azure-up") if line.startswith("tofu ") and " init " in line]
    assert inits
    state = config_dir(stubs) / "azure-lakehouse.tfstate"
    assert all(f"-backend-config=path={state}" in line and "-input=false" in line for line in inits)


@pytest.mark.parametrize(
    ("file_name", "key"),
    [("azure.secrets", key) for key in SETTINGS] + [("azure-dns.secrets", key) for key in DNS_SETTINGS],
)
def test_azure_up_stops_on_missing_setting(stubs: Stubs, file_name: str, key: str) -> None:
    """A settings file without one required key stops azure-up with code 2 before tofu."""
    settings = SETTINGS if file_name == "azure.secrets" else DNS_SETTINGS
    write_settings(config_dir(stubs) / file_name, {k: v for k, v in settings.items() if k != key})
    result = run_recipe(stubs.env, "azure-up")
    assert result.returncode == 2, result.stderr
    assert key in result.stderr
    assert not any(line.startswith("tofu ") for line in read_log(stubs.log))


@pytest.mark.parametrize("recipe", ["azure-up", "azure-down"])
def test_azure_tofu_sees_ovh_credentials(stubs: Stubs, recipe: str) -> None:
    """Every tofu call gets OVH_CLIENT_ID from azure-dns.secrets."""
    env_lines = [line for line in run_ok(stubs, recipe) if line.startswith("tofu-env ")]
    assert env_lines
    assert set(env_lines) == {f"tofu-env OVH_CLIENT_ID={DNS_SETTINGS['OVH_CLIENT_ID']}"}


def test_azure_up_applies_crds_first(stubs: Stubs) -> None:
    """The CRDs come from the packaged chart that helm installs, and are applied before the release."""
    lines = run_ok(stubs, "azure-up")
    show = first_index(lines, "helm show crds ")
    apply = first_index(lines, "kubectl apply --server-side --force-conflicts -f -")
    assert lines[show].removeprefix("helm show crds ") == helm_srdp_argv(stubs)[3]
    assert max(show, apply) < first_index(lines, "helm upgrade --install srdp ")


def test_azure_up_prepares_namespace_first(stubs: Stubs) -> None:
    """Namespace srdp and Secret srdp-oauth2-proxy exist before the ExternalSecrets are applied."""
    lines = run_ok(stubs, "azure-up")
    externalsecrets = first_index(lines, EXTERNALSECRETS_APPLY)
    assert first_index(lines, "kubectl create namespace srdp --dry-run=client -o yaml") < externalsecrets
    assert first_index(lines, "stdin: kind: Namespace") < externalsecrets
    assert first_index(lines, "create secret generic srdp-oauth2-proxy") < externalsecrets


def test_azure_up_keeps_oauth2_proxy_secret(stubs: Stubs) -> None:
    """An existing srdp-oauth2-proxy is not created again."""
    lines = run_ok(stubs._replace(env={**stubs.env, "STUB_OAUTH2_EXISTS": "1"}), "azure-up")
    assert any("get secret srdp-oauth2-proxy" in line for line in lines)
    assert not any("create secret generic srdp-oauth2-proxy" in line for line in lines)


def test_azure_up_reads_cookie_secret_from_file(stubs: Stubs) -> None:
    """The cookie secret reaches kubectl as a file with 32 letters and digits, never on the command line."""
    lines = run_ok(stubs, "azure-up")
    create = lines[first_index(lines, "create secret generic srdp-oauth2-proxy")]
    assert "--from-literal=cookie-secret" not in create
    cookie = lines[first_index(lines, "from-file cookie-secret=")].removeprefix("from-file cookie-secret=")
    assert re.fullmatch(r"[A-Za-z0-9]{32}", cookie)
    assert cookie not in create
    assert "--from-literal=client-id=CHANGE_ME_azure" in create
    assert "--from-literal=client-secret=CHANGE_ME_azure" in create


def test_azure_up_installs_eso_with_identity(stubs: Stubs) -> None:
    """ESO runs at the pinned version with the workload identity of eso_client_id."""
    lines = run_ok(stubs, "azure-up")
    eso = lines[first_index(lines, "helm upgrade --install external-secrets")]
    version = yaml.safe_load(ESO_HELMRELEASE.read_text())["spec"]["chart"]["spec"]["version"]
    assert f"--version {version}" in eso
    assert "--namespace external-secrets" in eso
    assert "--wait" in eso
    assert f"serviceAccount.annotations.azure\\.workload\\.identity/client-id={OUTPUTS['eso_client_id']}" in eso
    assert "podLabels.azure\\.workload\\.identity/use=true" in eso


def test_azure_up_applies_store_after_eso(stubs: Stubs) -> None:
    """ClusterSecretStore azure-key-vault reads the vault URL output, after ESO and before the ExternalSecrets."""
    lines = run_ok(stubs, "azure-up")
    store = first_index(lines, "stdin: kind: ClusterSecretStore")
    assert (
        first_index(lines, "helm upgrade --install external-secrets")
        < store
        < first_index(lines, EXTERNALSECRETS_APPLY)
    )
    stdin = "\n".join(line.removeprefix("stdin: ") for line in lines if line.startswith("stdin: "))
    manifests = [doc for doc in yaml.safe_load_all(stdin) if doc and doc["kind"] == "ClusterSecretStore"]
    assert len(manifests) == 1
    assert manifests[0]["metadata"]["name"] == "azure-key-vault"
    provider = manifests[0]["spec"]["provider"]["azurekv"]
    assert provider == {"authType": "WorkloadIdentity", "vaultUrl": OUTPUTS["key_vault_url"]}


def test_azure_up_waits_for_externalsecrets(stubs: Stubs) -> None:
    """Every ExternalSecret is Ready before the chart is installed."""
    lines = run_ok(stubs, "azure-up")
    wait = first_index(lines, "kubectl wait --for=condition=Ready externalsecret --all --namespace srdp")
    assert first_index(lines, EXTERNALSECRETS_APPLY) < wait < first_index(lines, "helm upgrade --install srdp")


def test_azure_up_installs_chart_with_azure_layers(stubs: Stubs) -> None:
    """The srdp release loads the Azure layers of the pinned chart copy in order, with the registry from srdp.toml."""
    run_ok(stubs, "azure-up")
    argv = helm_srdp_argv(stubs)
    layers = [Path(value) for value in values_after(argv, "-f")]
    assert [layer.name for layer in layers] == list(AZURE_LAYERS)
    assert {layer.parent for layer in layers} == {Path(argv[3]).parent / "srdp-chart"}
    assert values_after(argv, "--namespace") == ["srdp"]
    strings = values_after(argv, "--set-string")
    assert f"global.srdpRegistry={REGISTRY}" in strings
    assert f"dagster.dagster-user-deployments.deployments[0].image.repository={REGISTRY}/cbs-example" in strings
    assert values_after(argv, "--timeout") == ["15m"]


def test_azure_up_pins_released_images(stubs: Stubs) -> None:
    """The chart is packaged like a platform release, so every project image has a published tag."""
    lines = run_ok(stubs, "azure-up")
    package = first_index(lines, "helm package")
    version = lines[package].split("--version ")[1].split()[0]
    assert re.fullmatch(r"\d+\.\d+\.\d+(-rc\.\d+)?", version)
    pins = [line for line in lines[:package] if "platform_release.py pin-chart" in line]
    assert [Path(line.split()[-2]).name for line in pins] == ["values-hr.yaml", "values-padc.yaml"]
    assert all(line.endswith(f" {version}") for line in pins)
    assert not any(f"pin-chart {CHART}" in line for line in pins)
    assert Path(helm_srdp_argv(stubs)[3]).name == f"srdp-chart-{version}.tgz"


def test_azure_up_packages_dashboards(stubs: Stubs) -> None:
    """The chart copy that helm package reads holds every dashboard as a readable file."""
    lines = run_ok(stubs, "azure-up")
    packaged = {line.removeprefix("packaged ") for line in lines if line.startswith("packaged ")}
    files = REPO_ROOT / CHART / "files"
    expected = {f"files/dashboards/{p.name}" for p in (REPO_ROOT / "config/grafana/dashboards").glob("*.json")}
    expected |= {f"files/dashboards-kubernetes/{p.name}" for p in (files / "dashboards-kubernetes").glob("*.json")}
    assert packaged == expected


def test_azure_up_sets_domain_paths(stubs: Stubs) -> None:
    """The srdp release gets the Zitadel and oauth2-proxy domain paths from the domain output."""
    run_ok(stubs, "azure-up")
    strings = values_after(helm_srdp_argv(stubs), "--set-string")
    assert f"zitadel.zitadel.configmapConfig.ExternalDomain=auth.{DOMAIN}" in strings
    assert f"oauth2-proxy.extraArgs.oidc-issuer-url=https://auth.{DOMAIN}" in strings
    assert f"oauth2-proxy.extraArgs.extra-jwt-issuers=https://auth.{DOMAIN}=$(OAUTH2_PROXY_CLIENT_ID)" in strings


def test_azure_up_sets_postgres_and_ip(stubs: Stubs) -> None:
    """The srdp release gets the PostgreSQL outputs and the public IP annotations."""
    run_ok(stubs, "azure-up")
    argv = helm_srdp_argv(stubs)
    assert f"global.postgresqlHost={OUTPUTS['postgres_host']}" in values_after(argv, "--set")
    assert f"dagster.postgresql.service.port={OUTPUTS['postgres_port']}" in values_after(argv, "--set")
    strings = values_after(argv, "--set-string")
    prefix = "traefik.service.annotations.service\\.beta\\.kubernetes\\.io/"
    assert f"{prefix}azure-pip-name={OUTPUTS['ingress_ip_name']}" in strings
    group = SETTINGS["TF_VAR_resource_group_name"]
    assert f"{prefix}azure-load-balancer-resource-group={group}" in strings


def test_azure_up_stops_on_bad_domain(stubs: Stubs) -> None:
    """A domain output that _azure-domain-args refuses stops azure-up before the srdp release."""
    (stubs.outputs / "domain").write_text("Lake.Example.Test")
    result = run_recipe(stubs.env, "azure-up")
    assert result.returncode != 0
    assert not any("helm upgrade --install srdp" in line for line in read_log(stubs.log))


def test_azure_up_writes_private_kubeconfig(stubs: Stubs) -> None:
    """The kubeconfig output lands in a new kubeconfig-azure.yaml with mode 600."""
    run_ok(stubs, "azure-up")
    kubeconfig = kubeconfig_path(stubs)
    assert kubeconfig.read_text() == OUTPUTS["kubeconfig"]
    assert stat.S_IMODE(kubeconfig.stat().st_mode) == 0o600


def test_azure_up_closes_old_kubeconfig(stubs: Stubs) -> None:
    """An old kubeconfig-azure.yaml with mode 644 gets the new content and mode 600."""
    kubeconfig = kubeconfig_path(stubs)
    kubeconfig.write_text("old")
    kubeconfig.chmod(OPEN_MODE)
    run_ok(stubs, "azure-up")
    assert kubeconfig.read_text() == OUTPUTS["kubeconfig"]
    assert stat.S_IMODE(kubeconfig.stat().st_mode) == 0o600


def test_azure_up_ends_with_oidc_and_demo_accounts(stubs: Stubs) -> None:
    """After the chart, oidc-kind and prod-demo-accounts run against the Azure kubeconfig."""
    lines = run_ok(stubs, "azure-up")
    kubeconfig = kubeconfig_path(stubs)
    oidc = first_index(lines, f"local_secrets.py oidc-kind srdp {DOMAIN} {config_dir(stubs)} KUBECONFIG={kubeconfig}")
    accounts = first_index(
        lines,
        f"local_secrets.py demo-accounts-kind srdp {DOMAIN} {config_dir(stubs) / 'azure'} KUBECONFIG={kubeconfig}",
    )
    assert first_index(lines, "helm upgrade --install srdp") < oidc < accounts


def test_azure_up_keeps_entra_values_out_of_argv(stubs: Stubs) -> None:
    """With entra.secrets present, no value from it reaches the output or the arguments."""
    (config_dir(stubs) / "entra.secrets").write_text("ENTRA_CLIENT_SECRET_ZITADEL=entra-secret-example\n")
    result = run_recipe(stubs.env, "azure-up")
    assert result.returncode == 0, result.stderr
    assert "entra-secret-example" not in result.stdout + result.stderr + stubs.log.read_text()


def test_azure_up_waits_for_trusted_zitadel(stubs: Stubs) -> None:
    """oidc-kind starts only after Zitadel answers over a trusted certificate."""
    lines = run_ok(stubs, "azure-up")
    curl = first_index(lines, f"https://auth.{DOMAIN}/.well-known/openid-configuration")
    assert "--insecure" not in lines[curl]
    assert " -k " not in f"{lines[curl]} "
    assert first_index(lines, "helm upgrade --install srdp") < curl < first_index(lines, "oidc-kind")


def test_azure_up_stops_when_zitadel_stays_away(stubs: Stubs) -> None:
    """When Zitadel never answers, azure-up fails before oidc-kind."""
    result = run_recipe({**stubs.env, "STUB_CURL_EXIT": "60"}, "azure-up")
    assert result.returncode != 0
    assert f"https://auth.{DOMAIN} does not answer with a trusted certificate" in result.stderr
    assert not any("oidc-kind" in line for line in read_log(stubs.log))


def test_azure_down_runs_without_kubeconfig(stubs: Stubs) -> None:
    """Without a kubeconfig azure-down skips the uninstall and still destroys the stack."""
    lines = run_ok(stubs, "azure-down")
    assert any(line.startswith("tofu ") and "destroy -auto-approve" in line for line in lines)
    assert not any(line.startswith("helm uninstall") for line in lines)


def test_azure_down_runs_without_node_group(stubs: Stubs) -> None:
    """A state without node_resource_group, from a failed azure-up, still gets destroyed."""
    (stubs.outputs / "node_resource_group").unlink()
    lines = run_ok(stubs, "azure-down")
    assert any(line.startswith("tofu ") and "destroy -auto-approve" in line for line in lines)
    assert not any(line.startswith("az group exists") for line in lines)


def test_azure_down_runs_on_empty_state(stubs: Stubs) -> None:
    """A second azure-down checks no node group and names no Key Vault, because the state has no outputs."""
    clear_outputs(stubs)
    result = run_recipe(stubs.env, "azure-down")
    assert result.returncode == 0, result.stderr
    assert "Key Vault" not in result.stderr
    lines = read_log(stubs.log)
    assert any("destroy -auto-approve" in line for line in lines)
    assert not any(line.startswith("az group exists") for line in lines)


def test_azure_down_uninstalls_release_first(stubs: Stubs) -> None:
    """With a kubeconfig, the srdp release goes before tofu destroy."""
    kubeconfig_path(stubs).write_text(OUTPUTS["kubeconfig"])
    lines = run_ok(stubs, "azure-down")
    assert first_index(lines, "helm uninstall srdp") < first_index(lines, "destroy -auto-approve")


def test_azure_down_checks_node_group(stubs: Stubs) -> None:
    """After the destroy, azure-down checks the node resource group from the state."""
    lines = run_ok(stubs, "azure-down")
    check = first_index(lines, f"az group exists --name {OUTPUTS['node_resource_group']}")
    assert first_index(lines, "destroy -auto-approve") < check


@pytest.mark.parametrize(
    ("file_env", "content"),
    [
        ("STUB_AZ_RESOURCES", "Name  ResourceGroup\nkv-example  rg-example\n"),
        ("STUB_STATE", "azurerm_key_vault.main\n"),
    ],
)
def test_azure_down_fails_on_leftovers(stubs: Stubs, file_env: str, content: str) -> None:
    """A resource left in the resource group or in the state makes azure-down fail."""
    Path(stubs.env[file_env]).write_text(content)
    result = run_recipe(stubs.env, "azure-down")
    assert result.returncode != 0
    assert any("destroy -auto-approve" in line for line in read_log(stubs.log))


def test_azure_down_fails_on_node_group(stubs: Stubs) -> None:
    """A node resource group that still exists makes azure-down fail, after a bounded retry."""
    result = run_recipe({**stubs.env, "STUB_AZ_GROUP_EXISTS": "true"}, "azure-down")
    assert result.returncode != 0
    assert OUTPUTS["node_resource_group"] in result.stderr
    lines = read_log(stubs.log)
    checks = [line for line in lines if line.startswith("az group exists")]
    assert 1 < len(checks) <= NODE_GROUP_MAX_CHECKS
    assert "sleep 30" in lines


def test_azure_down_waits_for_node_group(stubs: Stubs) -> None:
    """A node resource group that disappears during the retry lets azure-down pass."""
    state = stubs.home / "exists-count"
    state.write_text("2")
    az = Path(stubs.env["PATH"].split(os.pathsep)[0]) / "az"
    write_stub(
        az,
        'echo "az $*" >> "$STUB_LOG"\n'
        'case "$1 $2" in\n'
        '  "resource list") ;;\n'
        f'  "group exists") n=$(cat "{state}"); if [ "$n" -gt 0 ]; then echo $((n - 1)) > "{state}"; echo true; else echo false; fi ;;\n'
        "esac\n"
        "exit 0\n",
    )
    lines = run_ok(stubs, "azure-down")
    assert len([line for line in lines if line.startswith("az group exists")]) == 3


def test_azure_down_prints_key_vault_name(stubs: Stubs) -> None:
    """azure-down prints the Key Vault name from the state, so the operator can purge it later."""
    result = run_recipe(stubs.env, "azure-down")
    assert result.returncode == 0, result.stderr
    assert OUTPUTS["key_vault_name"] in result.stdout + result.stderr


def test_azure_down_leftover_test_uses_ids(stubs: Stubs) -> None:
    """The leftover check asks for resource IDs, so table headers cannot count as a resource."""
    lines = run_ok(stubs, "azure-down")
    listing = next(line for line in lines if line.startswith("az resource list"))
    assert "--query [].id" in listing
    assert "-o tsv" in listing


def test_azure_testset_passes_cluster_env(stubs: Stubs) -> None:
    """azure-testset runs testset on kubernetes with the Azure kubeconfig, project ID and clients file."""
    kubeconfig_path(stubs).write_text(OUTPUTS["kubeconfig"])
    lines = run_ok(stubs, "azure-testset")
    assert f"testset SRDP_DOMAIN={DOMAIN} SRDP_TESTSET_TARGET=kubernetes" in lines
    assert f"testset SRDP_PROJECT_ID=project-example KUBECONFIG={kubeconfig_path(stubs)}" in lines
    clients = config_dir(stubs) / "azure" / "zitadel-service-accounts-kind.secrets"
    assert f"testset DEMO_CLIENTS_FILE={clients}" in lines


def show_recipe(recipe: str) -> str:
    """Return the text of a recipe."""
    assert JUST is not None
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), "--show", recipe], capture_output=True, text=True, check=True
    ).stdout


def sensitive_outputs() -> set[str]:
    """Return the names of the outputs with sensitive = true."""
    outputs = re.findall(r'^output "(\w+)" \{(.*?)^\}', OUTPUTS_TF.read_text(), re.DOTALL | re.MULTILINE)
    return {name for name, body in outputs if re.search(r"^\s*sensitive\s*=\s*true$", body, re.MULTILINE)}


def test_azure_recipes_echo_no_secret() -> None:
    """A tofu output goes to a file, a pipe or a variable, and a sensitive output only to a file."""
    lines = [
        line for recipe in AZURE_RECIPES for line in show_recipe(recipe).splitlines() if re.search(OUTPUT_READ, line)
    ]
    assert lines
    sensitive = sensitive_outputs()
    assert sensitive
    for line in lines:
        match = re.search(rf"{OUTPUT_READ} (\w+)", line)
        assert match, line
        name = match.group(1)
        to_file = re.search(rf'{OUTPUT_READ} {name} > "\$\w+"', line)
        captured = re.search(rf'^\s*\w+="\$\([^)]*{OUTPUT_READ} {name}[^)]*\)"', line)
        piped = re.search(rf"{OUTPUT_READ} {name}[^|]*\|", line)
        if name in sensitive:
            assert to_file, line
        else:
            assert to_file or captured or piped, line


def test_azure_recipes_are_listed() -> None:
    """Just --summary lists the public Azure recipes and hides _azure-tofu."""
    assert JUST is not None
    # Fixed argv, no shell: every argument comes from this test module.
    summary = subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), "--summary"], capture_output=True, text=True, check=True
    ).stdout.split()
    assert {"azure-up", "azure-integration-up", "azure-down", "azure-testset"} <= set(summary)
    assert "_azure-tofu" not in summary
