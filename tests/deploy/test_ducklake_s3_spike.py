"""Tests for the OpenTofu root, Compose project and recipes of the DuckLake S3 spike (#368)."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "ducklake-s3-spike"
COMPOSE_FILE = REPO_ROOT / "spikes" / "ducklake-s3" / "compose.yml"
TOFU_MARKER = "tofu-was-called"
SPIKE_KEYS = [
    "DUCKLAKE_S3_SPIKE_S3_BUCKET",
    "DUCKLAKE_S3_SPIKE_S3_ENDPOINT",
    "DUCKLAKE_S3_SPIKE_S3_REGION",
    "DUCKLAKE_S3_SPIKE_ACCESS_KEY_ID",
    "DUCKLAKE_S3_SPIKE_SECRET_ACCESS_KEY",
    "DUCKLAKE_S3_SPIKE_PG_PASSWORD",
]


def read(name: str) -> str:
    """Return the text of a file in the spike root."""
    return (SPIKE_DIR / name).read_text()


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


def write_secrets(home: Path, name: str, **values: str) -> None:
    """Write a KEY=value file in the config directory of a temporary home."""
    cfg = home / ".config" / "platform"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / name).write_text("".join(f"{key}={value}\n" for key, value in values.items()))


def refuse_env(tmp_path: Path, *, demo: bool) -> dict[str, str]:
    """Return an environment with a temporary home, the dev project and a tofu stub that marks its call."""
    write_secrets(tmp_path, "ovhcloud-dev.secrets", TF_VAR_service_name="same-project", OVH_APPLY_CLIENT_ID="x")
    if demo:
        write_secrets(tmp_path, "ovhcloud.secrets", TF_VAR_service_name="same-project")
    bin_dir = tmp_path / "stub-bin"
    bin_dir.mkdir()
    stub = bin_dir / "tofu"
    stub.write_text(f'#!/bin/sh\ntouch "{tmp_path / TOFU_MARKER}"\nexit 99\n')
    stub.chmod(0o755)
    return {**os.environ, "HOME": str(tmp_path), "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}


def compose_file() -> dict[str, object]:
    """Return the parsed compose file of the spike."""
    return yaml.safe_load(COMPOSE_FILE.read_text())


def test_bucket_name_matches_cases_prefix() -> None:
    """The bucket name starts with the prefix that cases.py refuses to empty beyond."""
    assert '"srdp-hhs-ducklake-s3-spike-${random_id.suffix.hex}"' in read("main.tf")


def test_policy_allows_lifecycle_and_multipart() -> None:
    """The policy allows lifecycle and multipart actions on the own bucket only."""
    main = read("main.tf")
    for action in ("s3:PutLifecycleConfiguration", "s3:ListBucketMultipartUploads", "s3:AbortMultipartUpload"):
        assert action in main
    resources = set(re.findall(r'"arn:aws:s3:::[^"]*"', main))
    assert resources == {'"arn:aws:s3:::${local.bucket}"', '"arn:aws:s3:::${local.bucket}/*"'}


@pytest.mark.parametrize("recipe", ["spike-ducklake-bucket", "spike-ducklake-destroy"])
def test_recipes_use_own_state_and_secrets(recipe: str) -> None:
    """Each root recipe uses the shared prelude, its own secrets file, state and root."""
    text = shown(recipe)
    assert "_spike_access_prelude" in text
    assert "ducklake-s3-spike.secrets" in text
    assert "ovhcloud-ducklake-s3-spike.tfstate" in text
    assert "deploy/opentofu/ovhcloud/ducklake-s3-spike" in text
    assert "storage-access-spike.secrets" not in text


def test_bucket_refuses_demo_project(tmp_path: Path) -> None:
    """spike-ducklake-bucket exits 1 before any tofu call when the demo project equals the dev one."""
    result = run_just("spike-ducklake-bucket", env=refuse_env(tmp_path, demo=True))
    assert result.returncode == 1
    assert "refuse" in result.stderr
    assert not (tmp_path / TOFU_MARKER).exists()


def test_run_rejects_unknown_part(tmp_path: Path) -> None:
    """An unknown part exits 2."""
    env = {**os.environ, "HOME": str(tmp_path)}
    result = run_just("spike-ducklake-run", "nope", env=env)
    assert result.returncode == 2


def test_destroy_cleans_before_tofu_destroy() -> None:
    """The destroy recipe empties the bucket before tofu destroy."""
    text = shown("spike-ducklake-destroy")
    assert "spike-ducklake-run clean" in text
    assert text.index("spike-ducklake-run clean") < text.index("tofu destroy")


def test_destroy_keeps_postgres_password(tmp_path: Path) -> None:
    """Destroy removes the S3 lines and both key lines, keeps the password and leaves no copy of the file."""
    write_secrets(tmp_path, "ovhcloud-dev.secrets", TF_VAR_service_name="dev", OVH_APPLY_CLIENT_ID="a")
    with (tmp_path / ".config" / "platform" / "ovhcloud-dev.secrets").open("a") as dev:
        dev.write("OVH_APPLY_CLIENT_SECRET=b\n")
    write_secrets(tmp_path, "ovhcloud.secrets", TF_VAR_service_name="demo")
    # Without a bucket line the recipe skips the clean run, which needs Docker.
    keys = {key: "x" for key in SPIKE_KEYS if key != "DUCKLAKE_S3_SPIKE_S3_BUCKET"}
    write_secrets(tmp_path, "ducklake-s3-spike.secrets", **keys)
    stub_bin = tmp_path / "stub-bin"
    stub_bin.mkdir()
    (stub_bin / "tofu").write_text("#!/bin/sh\nexit 0\n")
    (stub_bin / "tofu").chmod(0o755)
    env = {**os.environ, "HOME": str(tmp_path), "PATH": f"{stub_bin}:{os.environ['PATH']}"}
    result = run_just("spike-ducklake-destroy", env=env)
    assert result.returncode == 0, result.stderr
    cfg = tmp_path / ".config" / "platform"
    assert (cfg / "ducklake-s3-spike.secrets").read_text() == "DUCKLAKE_S3_SPIKE_PG_PASSWORD=x\n"
    assert not list(cfg.glob("*.bak"))


def test_spike_runs_parts_in_order() -> None:
    """The spike recipe runs the five parts in order and not multipart-check or clean."""
    text = shown("spike-ducklake")
    parts = ["maintenance", "concurrency", "multipart", "restore", "clients"]
    positions = [text.index(f"spike-ducklake-run {part}") for part in parts]
    assert positions == sorted(positions)
    assert "multipart-check" not in text
    assert "run clean" not in text


def test_compose_pins_images_by_digest() -> None:
    """Every image has a digest, the runner drops capabilities and the project has its own name."""
    parsed = compose_file()
    assert parsed["name"] == "srdp-ducklake-s3-spike"
    services = parsed["services"]
    assert all("@sha256:" in service["image"] for service in services.values())
    assert services["runner"]["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in services["runner"]["security_opt"]


def test_compose_runner_uses_lock_duckdb() -> None:
    """The runner installs the DuckDB version of uv.lock."""
    assert "--with=duckdb==2.0.0" in compose_file()["services"]["runner"]["entrypoint"]


def test_compose_has_no_lakekeeper() -> None:
    """The spike has no Lakekeeper service."""
    assert not [name for name in compose_file()["services"] if "lakekeeper" in name]


def test_compose_forwards_spike_variables() -> None:
    """The runner passes each spike variable on from the env file of the Compose call."""
    environment = compose_file()["services"]["runner"]["environment"]
    for key in SPIKE_KEYS:
        assert environment[key] == "${" + key + ":-}"
    assert environment["AWS_REQUEST_CHECKSUM_CALCULATION"] == "when_required"
    assert environment["AWS_RESPONSE_CHECKSUM_VALIDATION"] == "when_required"
