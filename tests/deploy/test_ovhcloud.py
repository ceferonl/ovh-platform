"""Check the OVHcloud reference deployment files offline, without credentials."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
OVHCLOUD_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud"
GITOPS_CLUSTERS = REPO_ROOT / "deploy" / "gitops" / "clusters"
FLUX_LEAF = GITOPS_CLUSTERS / "ovhcloud" / "prod"


def test_flux_leaf_holds_only_platform_base() -> None:
    """The OVHcloud leaf reconciles the shared platform base and nothing else."""
    kustomization = yaml.safe_load((FLUX_LEAF / "kustomization.yaml").read_text())
    assert kustomization["resources"] == ["../../../platform/base"]


def test_no_scaleway_gitops_leaf_is_left() -> None:
    """Only the OVHcloud leaves remain under clusters/."""
    assert sorted(path.name for path in GITOPS_CLUSTERS.iterdir() if path.is_dir()) == ["ovhcloud"]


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
SENSITIVE_OUTPUT_NAME = re.compile(r"key|secret|kubeconfig")


def test_ducklake_reader_policy_is_read_only() -> None:
    """The reader S3 policy allows only the three read actions."""
    storage = (OVHCLOUD_DIR / "storage.tf").read_text()
    reader = re.search(r'"ovh_cloud_project_user_s3_policy" "ducklake_reader" \{.*?\n\}', storage, re.DOTALL)
    assert reader
    actions = re.search(r"Action\s*=\s*\[([^\]]*)\]", reader[0])
    assert actions
    assert set(re.findall(r'"([^"]+)"', actions[1])) == READER_ACTIONS


@pytest.mark.parametrize(
    "stack",
    [OVHCLOUD_DIR, OVHCLOUD_DIR / "bootstrap", OVHCLOUD_DIR / "iceberg-spike"],
    ids=["main", "bootstrap", "iceberg-spike"],
)
def test_secret_outputs_are_sensitive(stack: Path) -> None:
    """Every output with key, secret or kubeconfig in its name has sensitive = true."""
    outputs = re.findall(r'^output "(\w+)" \{(.*?)^\}', (stack / "outputs.tf").read_text(), re.DOTALL | re.MULTILINE)
    secret_outputs = [(name, body) for name, body in outputs if SENSITIVE_OUTPUT_NAME.search(name)]
    assert secret_outputs
    exposed = [name for name, body in secret_outputs if not re.search(r"^\s*sensitive\s*=\s*true$", body, re.MULTILINE)]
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
    """The spike recipes keep the state in ~/.config/srdp-hhs and write it with umask 077."""
    shown = run_just("--show", recipe)
    assert "deploy/opentofu/ovhcloud/iceberg-spike" in shown
    assert "$HOME/.config/srdp-hhs/ovhcloud-iceberg-spike.tfstate" in shown
    assert "umask 077 && cd deploy/opentofu/ovhcloud/iceberg-spike" in shown


def test_iceberg_spike_keys_go_to_secrets_file() -> None:
    """The spike recipe writes the S3 keys to iceberg-spike.secrets with mode 600, not to stdout."""
    recipe = run_just("--show", "iceberg-spike-bucket")
    assert "$HOME/.config/srdp-hhs/iceberg-spike.secrets" in recipe
    assert "chmod 600" in recipe


PROD_STACK_RECIPES = ["prod-bootstrap", "prod-apply", "prod-destroy", "prod-use-kubeconfig"]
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


def test_kubeconfig_is_in_the_ovhcloud_stack() -> None:
    """The prod recipes write and read the kubeconfig next to the OVHcloud stack."""
    assert run_just("--evaluate", "kubeconfig").strip().endswith("/deploy/opentofu/ovhcloud/kubeconfig.yaml")


@pytest.mark.parametrize("recipe", PROD_STACK_RECIPES)
def test_prod_recipe_runs_in_ovhcloud_stack(recipe: str) -> None:
    """Each recipe that runs tofu works in the OVHcloud stack."""
    assert "deploy/opentofu/ovhcloud" in run_just("--show", recipe)


def test_justfile_has_no_scaleway_recipe() -> None:
    """The recipe that delegated to deploy/scaleway is gone."""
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
    "CHANGELOG.md",
    "DEMO-CHANGES.md",
    "docs/adr/0019-scaleway-reference-deployment.md",
    "docs/adr/0020-ovhcloud-reference-deployment.md",
    "src/srdp/io/ducklake.py",
    "tests/deploy/test_ovhcloud.py",
    "tests/setup/test_bootstrap.py",
}
SCALEWAY_ALLOWED_DIRS = ("docs/research/", "docs/specs/")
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
