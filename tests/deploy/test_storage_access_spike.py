"""Tests for the OpenTofu root of the storage access spike (#164)."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "storage-access-spike"


def read(name: str) -> str:
    """Return the text of a file in the spike root."""
    return (SPIKE_DIR / name).read_text()


def layer_policy() -> str:
    """Return the text of the layer policy resource."""
    found = re.search(r'resource "ovh_cloud_project_user_s3_policy" "layer" \{.*?\n\}', read("main.tf"), re.DOTALL)
    assert found
    return found[0]


def list_statement() -> str:
    """Return the text of the s3:ListBucket statement, the merge(...) call."""
    found = re.search(r"merge\(.*?\n      \),", layer_policy(), re.DOTALL)
    assert found
    return found[0]


def test_layer_policy_names_only_its_prefix() -> None:
    """The layer policy limits objects to the layer prefix and the listing to the same prefix."""
    policy = layer_policy()
    assert 'Resource = ["arn:aws:s3:::${local.bucket}/${each.key}/*"]' in policy
    listing = list_statement()
    assert re.search(r'Action\s*=\s*\["s3:ListBucket"\]', listing)
    assert re.search(r'Resource\s*=\s*\["arn:aws:s3:::\$\{local\.bucket\}"\]', listing)
    assert re.search(r'StringLike\s*=\s*\{\s*"s3:prefix"\s*=\s*\["\$\{each\.key\}/",\s*"\$\{each\.key\}/\*"\]', listing)


def test_layer_users_are_not_bucket_owner() -> None:
    """The bucket owner is the seed user."""
    main = read("main.tf")
    assert re.search(r"owner_user_id\s*=\s*ovh_cloud_project_user\.seed\.id", main)


def test_credentials_per_layer_and_generation() -> None:
    """The credential resource builds a map over layer and generation pairs."""
    found = re.search(r'resource "ovh_cloud_project_user_s3_credential" "layer" \{.*?\n\}', read("main.tf"), re.DOTALL)
    assert found
    assert re.search(
        r"for_each\s*=\s*\{\s*for pair in setproduct\(var\.layers, var\.key_generations\) : \"\$\{pair\[0\]\}_\$\{pair\[1\]\}\"",
        found[0],
    )


def test_list_condition_can_be_dropped() -> None:
    """The list condition depends on var.list_prefix_condition, which defaults to true."""
    listing = list_statement()
    assert re.search(r"(?<!!)\bvar\.list_prefix_condition\s*\?\s*\{\s*Condition\s*=.*\}\s*:\s*\{\}", listing, re.DOTALL)
    found = re.search(r'variable "list_prefix_condition" \{.*?\n\}', read("variables.tf"), re.DOTALL)
    assert found
    assert re.search(r"default\s*=\s*true", found[0])


def test_spike_bucket_differs_from_ducklake() -> None:
    """The spike bucket name starts with its own prefix."""
    assert re.search(r'bucket\s*=\s*"srdp-hhs-storage-access-spike-', read("main.tf"))


ACCESS_RECIPES = ["spike-access-bucket", "spike-access-rotate", "spike-access-destroy"]
ROTATE_REVOKE_SECONDS = "120"


def run_just(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a just command in the repo root, or skip when just is not installed."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [just, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False, env=env
    )


def shown(recipe: str) -> str:
    """Return the text of a recipe from just --show."""
    result = run_just("--show", recipe)
    assert result.returncode == 0, result.stderr
    return result.stdout


def prelude() -> str:
    """Return the evaluated text of the shared prelude."""
    result = run_just("--evaluate", "_spike_access_prelude")
    assert result.returncode == 0, result.stderr
    return result.stdout


def write_secrets(home: Path, name: str, **values: str) -> None:
    """Write a KEY=value file in the config directory of a temporary home."""
    cfg = home / ".config" / "srdp-hhs"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / name).write_text("".join(f"{key}={value}\n" for key, value in values.items()))


@pytest.mark.parametrize("recipe", ACCESS_RECIPES)
def test_access_recipes_use_prelude(recipe: str) -> None:
    """Each access recipe uses the shared prelude, the spike root and the spike state."""
    text = shown(recipe)
    assert "_spike_access_prelude" in text
    assert "deploy/opentofu/ovhcloud/storage-access-spike" in text
    assert "ovhcloud-storage-access-spike.tfstate" in text
    assert "pad-c/envs" not in text


def test_access_prelude_uses_dev_apply_account() -> None:
    """The prelude loads the dev secrets, uses the apply client and drops the other accounts."""
    text = prelude()
    assert "umask 077" in text
    assert "ovhcloud-dev.secrets" in text
    assert "OVH_APPLY_CLIENT_ID" in text
    assert re.search(r"unset [^\n]*OVH_PLAN_CLIENT_ID", text)
    assert re.search(r"unset [^\n]*PADC_APPLY_S3_ACCESS_KEY_ID", text)


def test_access_prelude_reads_demo_project() -> None:
    """The prelude reads the demo project from ovhcloud.secrets, not from secrets.sh."""
    text = prelude()
    assert "ovhcloud.secrets" in text
    assert "refuse:" in text
    assert "secrets.sh" not in text


def refuse_env(tmp_path: Path, *, demo: bool) -> dict[str, str]:
    """Return an environment with a temporary home and the dev project, with or without a demo file."""
    write_secrets(tmp_path, "ovhcloud-dev.secrets", TF_VAR_service_name="same-project", OVH_APPLY_CLIENT_ID="x")
    if demo:
        write_secrets(tmp_path, "ovhcloud.secrets", TF_VAR_service_name="same-project")
    return {**os.environ, "HOME": str(tmp_path)}


def test_bucket_refuses_demo_project(tmp_path: Path) -> None:
    """spike-access-bucket exits 1 when the demo project ID equals the dev project ID."""
    result = run_just("spike-access-bucket", env=refuse_env(tmp_path, demo=True))
    assert result.returncode == 1
    assert "refuse" in result.stderr


def test_bucket_refuses_missing_demo_project(tmp_path: Path) -> None:
    """spike-access-bucket exits 1 when ovhcloud.secrets is missing."""
    result = run_just("spike-access-bucket", env=refuse_env(tmp_path, demo=False))
    assert result.returncode == 1
    assert "refuse" in result.stderr


def test_access_keys_go_to_secrets_file() -> None:
    """The bucket recipe writes keys to the spike secrets file and prints none of them."""
    text = shown("spike-access-bucket")
    assert "storage-access-spike.secrets" in prelude()
    assert "chmod 600" in prelude()
    outputs = [line for line in text.splitlines() if "tofu output" in line]
    assert outputs
    assert all("put " in line for line in outputs)


def test_rotate_recipe_retries_revoked_key() -> None:
    """The rotate recipe passes the old key to the runner and allows 120 seconds."""
    text = shown("spike-access-rotate")
    assert "revoked" in text
    assert ROTATE_REVOKE_SECONDS in text
    assert "STORAGE_ACCESS_SPIKE_REVOKED_ACCESS_KEY_ID" in text
    assert "STORAGE_ACCESS_SPIKE_REVOKED_SECRET_ACCESS_KEY" in text


def test_destroy_keeps_lakekeeper_secrets(tmp_path: Path) -> None:
    """Destroy with a stub tofu deletes the bucket lines and keeps the Lakekeeper and other lines."""
    write_secrets(
        tmp_path,
        "ovhcloud-dev.secrets",
        TF_VAR_service_name="dev",
        OVH_APPLY_CLIENT_ID="a",
        OVH_APPLY_CLIENT_SECRET="b",  # noqa: S106
    )
    write_secrets(tmp_path, "ovhcloud.secrets", TF_VAR_service_name="demo")
    kept = {
        "STORAGE_ACCESS_SPIKE_PG_PASSWORD": "p",
        "STORAGE_ACCESS_SPIKE_LAKEKEEPER_ENCRYPTION_KEY": "k",
        "UNRELATED_KEY": "u",
    }
    removed = {
        f"STORAGE_ACCESS_SPIKE_{name}": "x"
        for name in [
            "S3_BUCKET",
            "S3_ENDPOINT",
            "S3_REGION",
            "SEED_ACCESS_KEY_ID",
            "SEED_SECRET_ACCESS_KEY",
            "GENERATION",
            "LIST_CONDITION",
            "BRONZE_ACCESS_KEY_ID",
            "SILVER_SECRET_ACCESS_KEY",
            "GOLD_ACCESS_KEY_ID",
        ]
    }
    write_secrets(tmp_path, "storage-access-spike.secrets", **kept, **removed)
    stub_bin = tmp_path / "stub-bin"
    stub_bin.mkdir()
    (stub_bin / "tofu").write_text("#!/bin/sh\nexit 0\n")
    (stub_bin / "tofu").chmod(0o755)
    env = {**os.environ, "HOME": str(tmp_path), "PATH": f"{stub_bin}:{os.environ['PATH']}"}
    result = run_just("spike-access-destroy", env=env)
    assert result.returncode == 0, result.stderr
    left = dict(
        line.split("=", 1)
        for line in (tmp_path / ".config" / "srdp-hhs" / "storage-access-spike.secrets").read_text().splitlines()
    )
    assert left == kept


@pytest.mark.parametrize("recipe", ACCESS_RECIPES)
def test_tofu_apply_masks_access_key_ids(recipe: str) -> None:
    """Every tofu apply and destroy line pipes its output through the key mask."""
    lines = [line for line in shown(recipe).splitlines() if re.match(r"\s+tofu (apply|destroy)\b", line)]
    assert lines
    assert all("sed -E 's/[0-9a-f]{32}/<key>/g'" in line for line in lines)
