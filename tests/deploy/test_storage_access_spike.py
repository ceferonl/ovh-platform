"""Tests for the OpenTofu root of the storage access spike (#164)."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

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
    assert re.search(r'bucket\s*=\s*"platform-storage-access-spike-', read("main.tf"))


ACCESS_RECIPES = ["spike-access-bucket", "spike-access-rotate", "spike-access-destroy"]
ROTATE_REVOKE_SECONDS = "120"
TOFU_MARKER = "tofu-was-called"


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
    cfg = home / ".config" / "platform"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / name).write_text("".join(f"{key}={value}\n" for key, value in values.items()))


@pytest.mark.parametrize("recipe", ACCESS_RECIPES)
def test_access_recipes_use_prelude(recipe: str) -> None:
    """Each access recipe uses the shared prelude, the spike root and the spike state."""
    text = shown(recipe)
    assert "_spike_access_prelude" in text
    assert "deploy/opentofu/ovhcloud/storage-access-spike" in text
    assert "ovhcloud-storage-access-spike.tfstate" in text
    assert "lakehouse/envs" not in text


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


def test_bucket_refuses_demo_project(tmp_path: Path) -> None:
    """spike-access-bucket exits 1 before any tofu call when the demo project ID equals the dev one."""
    result = run_just("spike-access-bucket", env=refuse_env(tmp_path, demo=True))
    assert result.returncode == 1
    assert "refuse" in result.stderr
    assert not (tmp_path / TOFU_MARKER).exists()


def test_bucket_refuses_missing_demo_project(tmp_path: Path) -> None:
    """spike-access-bucket exits 1 before any tofu call when ovhcloud.secrets is missing."""
    result = run_just("spike-access-bucket", env=refuse_env(tmp_path, demo=False))
    assert result.returncode == 1
    assert "refuse" in result.stderr
    assert not (tmp_path / TOFU_MARKER).exists()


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


def test_rotate_marks_revocation_time() -> None:
    """Rotate exports the revocation time after the revoking apply and before the revoked run."""
    lines = shown("spike-access-rotate").splitlines()
    revoking_apply = next(
        i for i, line in enumerate(lines) if re.search(r'tofu apply .*key_generations=\[\\"\$next\\"\]', line)
    )
    marked = next(
        i for i, line in enumerate(lines) if re.search(r"export STORAGE_ACCESS_SPIKE_REVOKED_AT=\$\(date \+%s\)", line)
    )
    revoked_run = next(i for i, line in enumerate(lines) if re.search(r"just spike-access-run revoked$", line))
    assert revoking_apply < marked < revoked_run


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
        for line in (tmp_path / ".config" / "platform" / "storage-access-spike.secrets").read_text().splitlines()
    )
    assert left == kept
    assert not list((tmp_path / ".config" / "platform").glob("*.bak"))


@pytest.mark.parametrize("recipe", ACCESS_RECIPES)
def test_tofu_apply_masks_access_key_ids(recipe: str) -> None:
    """Every tofu apply and destroy line pipes its output through the key mask."""
    lines = [line for line in shown(recipe).splitlines() if re.match(r"\s+tofu (apply|destroy)\b", line)]
    assert lines
    assert all("sed -E 's/[0-9a-f]{32}/<key>/g'" in line for line in lines)


COMPOSE_FILE = REPO_ROOT / "spikes" / "storage-access" / "compose.yml"
OWN_SECRET_KEYS = ["STORAGE_ACCESS_SPIKE_PG_PASSWORD", "STORAGE_ACCESS_SPIKE_LAKEKEEPER_ENCRYPTION_KEY"]
ICEBERG_PARTS = ["sts", "signing", "clean"]
STATE_PARTS = ["sts", "signing"]
OWN_ONLY_PARTS = ["prefix", "ducklake", "revoked-check", "revoked"]
FAKE_PROJECT_ID = "fake-project"
FAKE_USER_ID = "4242"
SECRET_FILE_MODE = 0o600


def compose_file() -> dict[str, object]:
    """Return the parsed compose file of the access spike."""
    return yaml.safe_load(COMPOSE_FILE.read_text())


def test_access_compose_is_isolated() -> None:
    """The compose file has its own project name, no external network or volume and no path into deploy/docker."""
    parsed = compose_file()
    assert parsed["name"] == "srdp-storage-access-spike"
    for section in ("networks", "volumes"):
        entries = parsed.get(section) or {}
        assert isinstance(entries, dict)
        assert not any(isinstance(entry, dict) and entry.get("external") for entry in entries.values())
    assert "deploy/docker" not in COMPOSE_FILE.read_text()


def test_access_compose_forwards_spike_variables() -> None:
    """The runner gets every variable spike.py reads, each with a :- default."""
    services = compose_file()["services"]
    assert isinstance(services, dict)
    environment = services["runner"]["environment"]
    needed = [
        "ICEBERG_SPIKE_S3_BUCKET",
        "ICEBERG_SPIKE_S3_ENDPOINT",
        "ICEBERG_SPIKE_S3_REGION",
        "ICEBERG_SPIKE_S3_ACCESS_KEY_ID",
        "ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY",
        "STORAGE_ACCESS_SPIKE_S3_BUCKET",
        "STORAGE_ACCESS_SPIKE_S3_ENDPOINT",
        "STORAGE_ACCESS_SPIKE_S3_REGION",
        "STORAGE_ACCESS_SPIKE_SEED_ACCESS_KEY_ID",
        "STORAGE_ACCESS_SPIKE_SEED_SECRET_ACCESS_KEY",
        *(
            f"STORAGE_ACCESS_SPIKE_{layer}_{kind}"
            for layer in ("BRONZE", "SILVER", "GOLD")
            for kind in ("ACCESS_KEY_ID", "SECRET_ACCESS_KEY")
        ),
        "STORAGE_ACCESS_SPIKE_REVOKED_ACCESS_KEY_ID",
        "STORAGE_ACCESS_SPIKE_REVOKED_SECRET_ACCESS_KEY",
        "STORAGE_ACCESS_SPIKE_REVOKE_TIMEOUT",
        "STORAGE_ACCESS_SPIKE_REVOKED_AT",
        "STORAGE_ACCESS_SPIKE_ICEBERG_PROJECT_ID",
        "STORAGE_ACCESS_SPIKE_ICEBERG_USER_ID",
    ]
    for name in needed:
        assert environment.get(name) == f"${{{name}:-}}", name


def test_access_compose_reads_own_secrets() -> None:
    """The database and Lakekeeper take their password and key from the spike secrets."""
    text = COMPOSE_FILE.read_text()
    assert "${STORAGE_ACCESS_SPIKE_PG_PASSWORD:?" in text
    assert "${STORAGE_ACCESS_SPIKE_LAKEKEEPER_ENCRYPTION_KEY:?" in text
    services = compose_file()["services"]
    assert isinstance(services, dict)
    assert "silo" not in services


def run_env(tmp_path: Path, own: dict[str, str] | None = None) -> tuple[dict[str, str], Path]:
    """Return an environment with a temporary home, the spike files and a stub docker that logs its calls."""
    write_secrets(tmp_path, "storage-access-spike.secrets", **(own or dict.fromkeys(OWN_SECRET_KEYS, "x")))
    write_secrets(tmp_path, "iceberg-spike.secrets", ICEBERG_SPIKE_S3_BUCKET="b")
    state = {
        "resources": [
            {
                "type": "ovh_cloud_project_user",
                "name": "iceberg",
                "instances": [{"attributes": {"service_name": FAKE_PROJECT_ID, "id": FAKE_USER_ID}}],
            }
        ]
    }
    (tmp_path / ".config" / "platform" / "ovhcloud-iceberg-spike.tfstate").write_text(json.dumps(state))
    stub_bin = tmp_path / "stub-bin"
    stub_bin.mkdir()
    log = tmp_path / "docker.log"
    (stub_bin / "docker").write_text(
        "#!/bin/sh\nprintf '%s | project=%s user=%s\\n' \"$*\" "
        '"${STORAGE_ACCESS_SPIKE_ICEBERG_PROJECT_ID:-}" "${STORAGE_ACCESS_SPIKE_ICEBERG_USER_ID:-}" >> "$DOCKER_LOG"\n'
    )
    (stub_bin / "docker").chmod(0o755)
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "PATH": f"{stub_bin}:{os.environ['PATH']}",
        "DOCKER_LOG": str(log),
        "DOCKER_HOST": "unix:///nonexistent",
    }
    return env, log


def docker_calls(tmp_path: Path, part: str) -> list[str]:
    """Run spike-access-run with a stub docker and return the logged docker calls."""
    env, log = run_env(tmp_path)
    result = run_just("spike-access-run", part, env=env)
    assert result.returncode == 0, result.stderr
    return log.read_text().splitlines()


def test_run_recipe_starts_fresh(tmp_path: Path) -> None:
    """spike-access-run first runs down -v --remove-orphans, then up --wait, then the runner part."""
    assert re.search(r"down -v --remove-orphans.*\n(.*\n)*.*\bup -d --wait", shown("spike-access-run"))
    calls = docker_calls(tmp_path, "prefix")
    down = next(i for i, call in enumerate(calls) if "down -v --remove-orphans" in call)
    up = next(i for i, call in enumerate(calls) if "up -d --wait" in call)
    run = next(i for i, call in enumerate(calls) if "run --rm -T runner prefix" in call)
    assert down < up < run


def test_run_recipe_reads_iceberg_keys_only() -> None:
    """The iceberg-spike.secrets file is only an --env-file, in the case branch of sts, signing and clean."""
    evaluated = run_just("--evaluate", "spike_access_iceberg_secrets")
    assert evaluated.returncode == 0, evaluated.stderr
    assert evaluated.stdout.endswith("/.config/platform/iceberg-spike.secrets")
    lines = [line for line in shown("spike-access-run").splitlines() if "spike_access_iceberg_secrets" in line]
    assert lines
    for line in lines:
        assert re.search(r"--env-file \{\{\s*quote\(spike_access_iceberg_secrets\)\s*\}\}", line)
        assert "sed" not in line
        assert ">" not in line
    branch = next(line for line in lines if "--env-file" in line)
    assert all(re.search(rf"\b{part}\b", branch) for part in ICEBERG_PARTS)


@pytest.mark.parametrize("part", ICEBERG_PARTS)
def test_run_recipe_passes_iceberg_file(tmp_path: Path, part: str) -> None:
    """For sts, signing and clean the compose calls carry the iceberg secrets file and leave it unchanged."""
    iceberg = tmp_path / ".config" / "platform" / "iceberg-spike.secrets"
    calls = docker_calls(tmp_path, part)
    assert all(f"--env-file {iceberg}" in call for call in calls if "compose" in call)
    own = tmp_path / ".config" / "platform" / "storage-access-spike.secrets"
    assert all(f"--env-file {own}" in call for call in calls if "compose" in call)
    assert iceberg.read_text() == "ICEBERG_SPIKE_S3_BUCKET=b\n"


@pytest.mark.parametrize("part", OWN_ONLY_PARTS)
def test_run_recipe_own_file_only(tmp_path: Path, part: str) -> None:
    """The layer parts use only the spike secrets file and get no iceberg ids."""
    calls = docker_calls(tmp_path, part)
    assert calls
    assert not any("iceberg-spike.secrets" in call for call in calls)
    assert all("storage-access-spike.secrets" in call for call in calls if "compose" in call)
    assert all(call.endswith("| project= user=") for call in calls)


@pytest.mark.parametrize("part", STATE_PARTS)
def test_run_recipe_reads_iceberg_ids(tmp_path: Path, part: str) -> None:
    """For sts and signing the runner gets the project and user id from the state of #94."""
    calls = docker_calls(tmp_path, part)
    runs = [call for call in calls if f"runner {part}" in call]
    assert runs
    assert all(call.endswith(f"| project={FAKE_PROJECT_ID} user={FAKE_USER_ID}") for call in runs)
    assert "tofu" not in shown("spike-access-run")


def test_run_recipe_rejects_unknown_part(tmp_path: Path) -> None:
    """An unknown part stops the recipe before any docker call."""
    env, log = run_env(tmp_path)
    result = run_just("spike-access-run", "everything", env=env)
    assert result.returncode != 0
    assert not log.exists()


def test_secret_recipe_adds_missing_keys() -> None:
    """_spike-access-secret checks each Lakekeeper key on its own with grep -q, not only the file."""
    text = shown("_spike-access-secret")
    for key in OWN_SECRET_KEYS:
        assert f"grep -q '^{key}=' " in text, key
    assert "umask 077" in text
    assert "chmod 600" in text
    assert "openssl rand" in text


def test_secret_recipe_keeps_existing_lines(tmp_path: Path) -> None:
    """An existing file with one key keeps its lines, gains the other key and has mode 600."""
    write_secrets(tmp_path, "storage-access-spike.secrets", **{OWN_SECRET_KEYS[0]: "keep", "OTHER": "o"})
    secrets = tmp_path / ".config" / "platform" / "storage-access-spike.secrets"
    secrets.chmod(0o644)
    result = run_just("_spike-access-secret", env={**os.environ, "HOME": str(tmp_path)})
    assert result.returncode == 0, result.stderr
    values = dict(line.split("=", 1) for line in secrets.read_text().splitlines())
    assert values[OWN_SECRET_KEYS[0]] == "keep"
    assert values["OTHER"] == "o"
    assert len(values[OWN_SECRET_KEYS[1]]) >= 32
    assert secrets.stat().st_mode & 0o777 == SECRET_FILE_MODE
    assert values[OWN_SECRET_KEYS[1]] not in result.stdout + result.stderr


def test_down_recipe_removes_volumes() -> None:
    """spike-access-down stops the project and removes its volumes."""
    text = shown("spike-access-down")
    assert "spikes/storage-access" in text
    assert "down -v --remove-orphans" in text
