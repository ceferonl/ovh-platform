"""Check the OVHcloud reference deployment files offline, without credentials."""

import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from tests.deploy.hcl import SENSITIVE_OUTPUT_NAME, policy_actions, sensitive_outputs

STUB_RUN_TIMEOUT_SECONDS = 60
REPO_ROOT = Path(__file__).resolve().parents[2]
OVHCLOUD_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud"
GITOPS_CLUSTERS = REPO_ROOT / "deploy" / "gitops" / "clusters"
FLUX_LEAF = GITOPS_CLUSTERS / "ovhcloud" / "demo"


def test_flux_leaf_holds_only_platform_base() -> None:
    """The OVHcloud leaf reconciles the shared platform base and nothing else."""
    kustomization = yaml.safe_load((FLUX_LEAF / "kustomization.yaml").read_text())
    assert kustomization["resources"] == ["../../../platform/base"]


def test_clusters_hold_ovhcloud_and_scaleway() -> None:
    """The GitOps clusters are the OVHcloud and the Scaleway leaves."""
    assert sorted(path.name for path in GITOPS_CLUSTERS.iterdir() if path.is_dir()) == ["ovhcloud", "scaleway"]


PLACEHOLDER = re.compile(r"CHANGE_ME_[A-Z0-9_]+")
SECRETS_EXAMPLE = OVHCLOUD_DIR / "secrets.sh.example"
BACKEND_EXAMPLE = OVHCLOUD_DIR / "backend.hcl.example"
PROVIDER_VARIABLES = {
    "OVH_ENDPOINT",
    "OVH_CLIENT_ID",
    "OVH_CLIENT_SECRET",
    "TF_VAR_service_name",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
}


def test_secrets_example_has_only_placeholders() -> None:
    """Every variable the providers and the backend need is there, with a CHANGE_ME_ value."""
    exports = dict(re.findall(r'^export (\w+)="([^"]*)"$', SECRETS_EXAMPLE.read_text(), re.MULTILINE))
    assert set(exports) == PROVIDER_VARIABLES
    assert all(PLACEHOLDER.fullmatch(value) for value in exports.values()), exports


def test_backend_example_has_only_placeholders() -> None:
    """Bucket, region and endpoint come from the bootstrap outputs, never from git."""
    text = BACKEND_EXAMPLE.read_text()
    assert {"bucket", "region", "endpoints"} <= set(re.findall(r"^(\w+)\s*=", text, re.MULTILINE))
    values = re.findall(r'"([^"]*)"', text)
    assert values
    assert all(PLACEHOLDER.fullmatch(value) for value in values), values


def test_flux_reconciles_an_existing_leaf() -> None:
    """The path in flux.tf is a leaf that exists in this repo."""
    flux_path = re.search(r'flux_path\s*=\s*"([^"]+)"', (OVHCLOUD_DIR / "flux.tf").read_text())
    assert flux_path
    assert (REPO_ROOT / flux_path[1] / "kustomization.yaml").is_file()


@pytest.mark.parametrize(
    "local_file",
    ["backend.hcl", "secrets.sh", "kubeconfig.yaml", "terraform.tfstate", "bootstrap/terraform.tfstate"],
)
def test_local_stack_files_are_ignored(local_file: str) -> None:
    """Files with keys, endpoints or state never reach git."""
    git = shutil.which("git")
    assert git
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [git, "check-ignore", "--quiet", str(OVHCLOUD_DIR / local_file)], cwd=REPO_ROOT, check=False
    )
    assert result.returncode == 0, local_file


READER_ACTIONS = {"s3:GetObject", "s3:ListBucket", "s3:GetBucketLocation"}


def test_policy_actions_reads_all_statements() -> None:
    """A write action in a second statement counts, as a list and as a string."""
    policy = """
      Statement = [
        { Action = ["s3:GetObject"] },
        { Action = ["s3:PutObject"] },
        { Action = "s3:DeleteObject" },
      ]
    """
    assert policy_actions(policy) == {"s3:GetObject", "s3:PutObject", "s3:DeleteObject"}


def test_ducklake_reader_policy_is_read_only() -> None:
    """The reader S3 policy allows only the three read actions."""
    storage = (OVHCLOUD_DIR / "storage.tf").read_text()
    reader = re.search(r'"ovh_cloud_project_user_s3_policy" "ducklake_reader" \{.*?\n\}', storage, re.DOTALL)
    assert reader
    assert "NotAction" not in reader[0]
    assert policy_actions(reader[0]) == READER_ACTIONS


@pytest.mark.parametrize(
    "stack",
    [
        OVHCLOUD_DIR,
        OVHCLOUD_DIR / "bootstrap",
        OVHCLOUD_DIR / "iceberg-spike",
        OVHCLOUD_DIR / "storage-access-spike",
        OVHCLOUD_DIR / "lakehouse" / "hub",
        *(OVHCLOUD_DIR / "lakehouse" / "envs" / env for env in ("dev", "stage", "prod")),
        OVHCLOUD_DIR / "lakehouse" / "access",
    ],
    ids=[
        "main",
        "bootstrap",
        "iceberg-spike",
        "storage-access-spike",
        "padc-hub",
        "lakehouse-dev",
        "lakehouse-stage",
        "lakehouse-prod",
        "lakehouse-access",
    ],
)
def test_secret_outputs_are_sensitive(stack: Path) -> None:
    """Every output with key, secret or kubeconfig in its name has sensitive = true."""
    outputs = sensitive_outputs((stack / "outputs.tf").read_text())
    secret_outputs = {name: sensitive for name, sensitive in outputs.items() if SENSITIVE_OUTPUT_NAME.search(name)}
    assert secret_outputs
    exposed = [name for name, sensitive in secret_outputs.items() if not sensitive]
    assert not exposed, exposed


ICEBERG_SPIKE_DIR = OVHCLOUD_DIR / "iceberg-spike"


def test_iceberg_spike_policy_is_bucket_only() -> None:
    """The S3 policy of the Iceberg spike user names only the spike bucket and its objects."""
    main = (ICEBERG_SPIKE_DIR / "main.tf").read_text()
    resources = re.search(r"Resource\s*=\s*\[([^\]]*)\]", main)
    assert resources
    assert re.findall(r'"([^"]+)"', resources[1]) == [
        "arn:aws:s3:::${local.iceberg_bucket}",
        "arn:aws:s3:::${local.iceberg_bucket}/*",
    ]


@pytest.mark.parametrize("recipe", ["iceberg-spike-bucket", "iceberg-spike-destroy"])
def test_iceberg_spike_state_is_private(recipe: str) -> None:
    """The spike recipes keep the state in ~/.config/platform and write it with umask 077."""
    shown = run_just("--show", recipe)
    assert "deploy/opentofu/ovhcloud/iceberg-spike" in shown
    assert "$HOME/.config/platform/ovhcloud-iceberg-spike.tfstate" in shown
    assert "umask 077 && cd deploy/opentofu/ovhcloud/iceberg-spike" in shown


def test_iceberg_spike_keys_go_to_secrets_file() -> None:
    """The spike recipe writes the S3 keys to iceberg-spike.secrets with mode 600, not to stdout."""
    recipe = run_just("--show", "iceberg-spike-bucket")
    assert "$HOME/.config/platform/iceberg-spike.secrets" in recipe
    assert "chmod 600" in recipe


PROD_STACK_RECIPES = ["prod-bootstrap", "prod-apply", "prod-destroy", "prod-use-kubeconfig", "prod-backup-bucket"]
OVH_S3_HOST = re.compile(r"s3\.([a-z0-9-]+)\.io\.cloud\.ovh\.net")


def run_just(*args: str) -> str:
    """Return the stdout of a just command in the repo root."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [just, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout


def test_backup_bucket_has_own_state() -> None:
    """The backup root keeps its state apart from the cluster, so `prod-destroy` leaves the bucket."""
    state = (OVHCLOUD_DIR / "backup" / "versions.tf").read_text()
    assert re.findall(r'^\s*key\s*=\s*"([^"]+)"', state, re.MULTILINE) == ["platform/backup.tfstate"]


def test_backup_root_shares_only_the_project() -> None:
    """The roots of the cluster and of the backup read one secrets.sh, and only the project ID is for both."""
    names = [
        {
            name
            for path in root.glob("*.tf")
            for name in re.findall(r'^variable "(\w+)"', path.read_text(), re.MULTILINE)
        }
        for root in (OVHCLOUD_DIR, OVHCLOUD_DIR / "backup")
    ]
    assert names[0] & names[1] == {"service_name"}


def test_kubeconfig_is_in_the_ovhcloud_stack() -> None:
    """The prod recipes write and read the kubeconfig next to the OVHcloud stack."""
    assert run_just("--evaluate", "kubeconfig").strip().endswith("/deploy/opentofu/ovhcloud/kubeconfig.yaml")


@pytest.mark.parametrize("recipe", PROD_STACK_RECIPES)
def test_prod_recipe_runs_in_ovhcloud_stack(recipe: str) -> None:
    """Each recipe that runs tofu works in the OVHcloud stack."""
    assert "deploy/opentofu/ovhcloud" in run_just("--show", recipe)


def test_prod_full_platform_loads_the_layers_in_order() -> None:
    """The platform deploy loads the four value files in order, at the given version."""
    recipe = run_just("--show", "prod-full-platform")
    layers = ("values-prod.yaml", "values-platform.yaml", "values-hr.yaml", "values-ovhcloud-hr.yaml")
    positions = [recipe.index(f"/{layer}") for layer in layers]
    assert positions == sorted(positions)
    assert re.search(r"--version \{\{\s*version\s*\}\}", recipe)


def test_prod_full_platform_installs_pulled_chart() -> None:
    """The platform deploy installs the chart it pulled, so chart and values match."""
    recipe = run_just("--show", "prod-full-platform")
    assert 'helm upgrade srdp "$tmp/srdp-chart"' in recipe
    assert recipe.count("oci://") == 1


def test_prod_demo_accounts_keeps_kind_secrets_apart() -> None:
    """The demo secrets default to the ovhcloud folder and need no kind or mkcert."""
    recipe = run_just("--show", "prod-demo-accounts")
    assert "~/.config/platform/ovhcloud" in recipe
    assert "mkcert" not in recipe
    assert "kind-srdp" not in recipe


def test_prod_hr_chain_launches_chain_job() -> None:
    """The chain recipe starts the chain job in the HR code location."""
    recipe = run_just("--show", "prod-hr-chain")
    assert "from etl.cli import main" in recipe
    assert "srdp-dagster-user-deployments-hr" in recipe


def test_prod_hr_chain_needs_no_shell_tools() -> None:
    """The hardened hr image has no env or sh, so the recipe must not exec them."""
    recipe = run_just("--show", "prod-hr-chain")
    assert "-- env " not in recipe
    assert "-- sh " not in recipe
    for needle in ("main(['chain'])", "CHECK_GRAPHQL_URL", "srdp-dagster-webserver."):
        assert needle in recipe


@pytest.mark.skipif(shutil.which("just") is None, reason="needs just")
def test_prod_hr_chain_shows_info_logs(tmp_path: Path) -> None:
    """The chain recipe configures logging, so the INFO lines of the run reach the terminal."""
    package = tmp_path / "etl"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "cli.py").write_text(
        "import logging\n\n\n"
        "def main(argv: list[str]) -> int:\n"
        '    logging.getLogger("etl.cli").info("synthetic chain step %s", argv[0])\n'
        "    return 0\n"
    )
    kubeconfig = tmp_path / "kubeconfig.yaml"
    kubeconfig.touch()
    write_stub(tmp_path / "kubectl", 'while [ $# -gt 0 ] && [ "$1" != "--" ]; do shift; done\nshift\nexec "$@"')
    write_stub(tmp_path / "python", f'exec "{sys.executable}" "$@"')
    result = subprocess.run(  # noqa: S603
        ["just", f"kubeconfig={kubeconfig}", "prod-hr-chain"],  # noqa: S607
        cwd=REPO_ROOT,
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
        timeout=STUB_RUN_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, result.stderr
    assert "synthetic chain step chain" in result.stderr


def test_oeapi_check_prints_only_codes() -> None:
    """The OEAPI check prints status codes and keeps tokens off the command line."""
    recipe = run_just("--show", "prod-oeapi-check")
    for needle in ("%{http_code}", "401", "403", "200"):
        assert needle in recipe
    for banned in ("set -x", "curl -v", "--verbose", "--trace", '-u "$', '-H "Authorization'):
        assert banned not in recipe
    for line in recipe.splitlines():
        if re.search(r"\b(echo|printf)\b.*\$\{?\w*(token|secret)", line, re.IGNORECASE):
            assert "--config <(" in line


def write_stub(path: Path, body: str) -> None:
    """Write an executable shell script that stands in for a cloud tool."""
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


OEAPI_ACCOUNTS = """CLIENT_ID_NO_ROLE=synthetic-id-no-role
CLIENT_SECRET_NO_ROLE=synthetic-secret-no-role
CLIENT_ID_WITH_ROLE=synthetic-id-with-role
CLIENT_SECRET_WITH_ROLE=synthetic-secret-with-role
"""
OEAPI_SENSITIVE = (
    "synthetic-token",
    "synthetic-token-no-role",
    "synthetic-token-with-role",
    "synthetic-secret-no-role",
    "synthetic-secret-with-role",
    "synthetic-id-no-role",
    "synthetic-id-with-role",
)


OEAPI_HAPPY_BODY = (
    'case "$all" in\n'
    "*oauth/v2/token*)\n"
    '  case "$cfg" in *synthetic-id-no-role*) echo \'{"access_token":"synthetic-token-no-role"}\';;'
    ' *) echo \'{"access_token":"synthetic-token-with-role"}\';; esac;;\n'
    "*)\n"
    '  case "$cfg" in *synthetic-token-no-role*) printf 403;; *synthetic-token-with-role*) printf 200;;'
    " *) printf 401;; esac;;\n"
    "esac"
)


def build_curl_body(account: str, failure: str) -> str:
    """Return a curl stub body whose token fetch fails for one account."""
    marker = "synthetic-id-" + account.lower().replace("_", "-")
    fail = {"invalid_client": 'echo \'{"error":"invalid_client"}\'', "curl_exit": "exit 28"}[failure]
    return (
        'case "$all" in\n'
        "*oauth/v2/token*)\n"
        f'  case "$cfg" in *{marker}*) {fail};; *) echo \'{{"access_token":"synthetic-token"}}\';; esac;;\n'
        "*) printf 401;;\n"
        "esac"
    )


def run_oeapi_check(tmp_path: Path, curl_body: str) -> subprocess.CompletedProcess[str]:
    """Run the OEAPI check recipe with stubbed helm, kubectl and curl."""
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "zitadel-service-accounts-kind.secrets").write_text(OEAPI_ACCOUNTS)
    kubeconfig = tmp_path / "kubeconfig.yaml"
    kubeconfig.touch()
    write_stub(tmp_path / "helm", 'echo \'{"global":{"domain":"example.test"}}\'')
    write_stub(tmp_path / "kubectl", "echo synthetic-project-id")
    write_stub(
        tmp_path / "curl",
        f'echo "curl $*" >> "{tmp_path / "calls"}"\n'
        'all="$*"\n'
        'cfg=""\n'
        "while [ $# -gt 0 ]; do\n"
        '  if [ "$1" = "--config" ]; then cfg="$(cat "$2")"; fi\n'
        "  shift\n"
        "done\n" + curl_body,
    )
    return subprocess.run(  # noqa: S603
        ["just", f"kubeconfig={kubeconfig}", "prod-oeapi-check", str(secrets)],  # noqa: S607
        cwd=REPO_ROOT,
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
        timeout=STUB_RUN_TIMEOUT_SECONDS,
    )


def test_oeapi_check_curls_have_max_time() -> None:
    """Every curl in the OEAPI check has a timeout, so a silent host cannot hang it."""
    recipe = run_just("--show", "prod-oeapi-check")
    curls = [line for line in recipe.splitlines() if re.search(r"\bcurl\b", line)]
    assert curls
    assert all("--max-time" in line for line in curls), curls


@pytest.mark.skipif(shutil.which("just") is None, reason="needs just")
@pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq")
def test_oeapi_check_prints_three_codes(tmp_path: Path) -> None:
    """With both tokens the check prints 401, 403 and 200 and shows no secret."""
    result = run_oeapi_check(tmp_path, OEAPI_HAPPY_BODY)
    output = result.stdout + result.stderr
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "no-token=401 no-role=403 with-role=200"
    for sensitive in OEAPI_SENSITIVE:
        assert sensitive not in output


@pytest.mark.skipif(shutil.which("just") is None, reason="needs just")
@pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq")
def test_oeapi_check_reports_failed_api_call(tmp_path: Path) -> None:
    """A time-out of the API call stops the check with a message and shows no secret."""
    body = 'case "$all" in\n*oauth/v2/token*) echo \'{"access_token":"synthetic-token"}\';;\n*) exit 28;;\nesac'
    result = run_oeapi_check(tmp_path, body)
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "API call to /persons failed with exit 28" in result.stderr
    for sensitive in OEAPI_SENSITIVE:
        assert sensitive not in output


@pytest.mark.skipif(shutil.which("just") is None, reason="needs just")
@pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq")
@pytest.mark.parametrize("account", ["NO_ROLE", "WITH_ROLE"])
@pytest.mark.parametrize("failure", ["invalid_client", "curl_exit"])
def test_oeapi_check_names_failed_account(tmp_path: Path, account: str, failure: str) -> None:
    """A failed token fetch stops the check with the account name and shows no secret."""
    result = run_oeapi_check(tmp_path, build_curl_body(account, failure))
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert f"token fetch failed for account {account}" in result.stderr
    for sensitive in OEAPI_SENSITIVE:
        assert sensitive not in output
    calls = (tmp_path / "calls").read_text().splitlines()
    assert calls
    assert all("--max-time" in call for call in calls), calls


@pytest.mark.skipif(shutil.which("just") is None, reason="needs just")
@pytest.mark.parametrize(
    ("get", "wait_code", "waits", "exit_code"),
    [("echo pv/a", 0, 1, 0), ("echo pv/a", 1, 1, 1), ("true", 0, 0, 0), ("exit 1", 0, 0, 1)],
)
def test_uninstall_waits_for_volumes(tmp_path: Path, get: str, wait_code: int, waits: int, exit_code: int) -> None:
    """A volume that outlives the cluster keeps costing money, so a timeout fails the recipe."""
    calls = tmp_path / "calls"
    kubeconfig = tmp_path / "kubeconfig.yaml"
    kubeconfig.touch()
    write_stub(tmp_path / "helm", "exit 0")
    write_stub(tmp_path / "sleep", f'echo "sleep $*" >> "{calls}"')
    write_stub(
        tmp_path / "kubectl",
        f'echo "kubectl $*" >> "{calls}"\ncase "$1" in get) {get};; wait) exit {wait_code};; esac',
    )
    result = subprocess.run(  # noqa: S603
        ["just", f"kubeconfig={kubeconfig}", "prod-uninstall"],  # noqa: S607
        cwd=REPO_ROOT,
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )
    log = calls.read_text().splitlines()
    assert result.returncode == exit_code, result.stderr
    assert "sleep 90" in log
    assert sum(call.startswith("kubectl wait --for=delete pv --all") for call in log) == waits


@pytest.mark.skipif(shutil.which("just") is None, reason="needs just")
def test_bootstrap_state_is_private(tmp_path: Path) -> None:
    """The bootstrap state holds S3 keys, so only the operator can read it."""
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    stack = tmp_path / "deploy" / "opentofu" / "ovhcloud"
    (stack / "bootstrap").mkdir(parents=True)
    (stack / "secrets.sh").touch()
    write_stub(tmp_path / "tofu", f'echo state > "{tmp_path}/state"')
    write_stub(tmp_path / "uv", "exit 0")
    subprocess.run(
        ["just", "prod-bootstrap"],  # noqa: S607
        cwd=tmp_path,
        env={**os.environ, "HOME": str(tmp_path), "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
        check=True,
    )
    assert stat.S_IMODE((tmp_path / "state").stat().st_mode) == 0o600


def test_justfile_has_no_scaleway_recipe() -> None:
    """No bare scaleway recipe; the testrun recipes carry a suffix."""
    assert "scaleway" not in run_just("--summary").split()


def test_pre_commit_paths_exist() -> None:
    """Every hook scope and config file in .pre-commit-config.yaml points at a path in the repo."""
    config = (REPO_ROOT / ".pre-commit-config.yaml").read_text()
    scopes = re.findall(r"^\s+files: \^(deploy/[\w/-]+)$", config, re.MULTILINE)
    configs = re.findall(r"__GIT_WORKING_DIR__/(\S+)", config) + re.findall(r"\[-c, ([^\]]+)\]", config)
    assert scopes
    assert configs
    missing = [path for path in scopes + configs if not (REPO_ROOT / path).exists()]
    assert not missing, missing


def test_values_prod_example_uses_ovhcloud_s3() -> None:
    """The example points DuckLake at OVHcloud Object Storage, with a region that matches the endpoint."""
    values_path = REPO_ROOT / "deploy" / "kubernetes" / "srdp-chart" / "values-prod.example.yaml"
    s3 = yaml.safe_load(values_path.read_text())["ducklakeStorage"]["s3"]
    host = OVH_S3_HOST.fullmatch(s3["endpoint"])
    assert host, s3["endpoint"]
    assert s3["region"] == host[1]


# Files and directories that may still name Scaleway (spec §4.5 and §6, plan P4).
SCALEWAY_ALLOWED_FILES = {
    ".gitignore",
    ".pre-commit-config.yaml",
    "CHANGELOG.md",
    "DEMO-CHANGES.md",
    "Justfile",
    "docs/adr/0019-scaleway-reference-deployment.md",
    "docs/adr/0020-ovhcloud-reference-deployment.md",
    "docs/demo/testrun-scaleway.md",
    "src/srdp/io/storage.py",
    "tests/deploy/test_integration_in_cluster.py",
    "tests/deploy/test_kafka_profile_azure.py",
    "tests/deploy/test_ovhcloud.py",
    "tests/deploy/test_scaleway.py",
    "tests/setup/test_bootstrap.py",
}
SCALEWAY_ALLOWED_DIRS = (
    "deploy/gitops/clusters/scaleway/",
    "deploy/gitops/srdp/scaleway/",
    "deploy/opentofu/scaleway/",
    "docs/research/",
    "docs/specs/",
)
# A link to ADR-0019 and its title keep the history readable.
ADR_0019_REFERENCES = re.compile(r"0019-scaleway-reference-deployment|Scaleway reference deployment")


def is_scaleway_allowed(path: str) -> bool:
    """Return whether a repo path is an allowed file or lies in an allowed directory."""
    return path in SCALEWAY_ALLOWED_FILES or path.startswith(SCALEWAY_ALLOWED_DIRS)


def test_scaleway_only_in_allowed_files() -> None:
    """Outside the allowed files, Scaleway only appears as the name or title of ADR-0019."""
    git = shutil.which("git")
    assert git
    # Fixed argv, no shell: every argument comes from this test module.
    lines = subprocess.run(  # noqa: S603
        [git, "grep", "--ignore-case", "--line-number", "scaleway"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.splitlines()
    offenders = [
        line
        for line in lines
        if not is_scaleway_allowed(line.split(":", 1)[0]) and "scaleway" in ADR_0019_REFERENCES.sub("", line).lower()
    ]
    assert not offenders, offenders
