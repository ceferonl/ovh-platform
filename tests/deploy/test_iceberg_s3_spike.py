"""Tests for the OpenTofu root, Compose project and recipes of the Iceberg on S3 spike (#369)."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE_DIR = REPO_ROOT / "spikes" / "iceberg-s3"
TOFU_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "iceberg-s3-spike"
TOFU_MARKER = "tofu-was-called"
SECRETS_FILE = "iceberg-s3-spike.secrets"
RECIPES = (
    "spike-iceberg-s3-bucket",
    "_spike-iceberg-s3-secret",
    "spike-iceberg-s3-run",
    "spike-iceberg-s3-layout",
    "spike-iceberg-s3",
    "spike-iceberg-s3-destroy",
    "spike-iceberg-s3-down",
)
CHECKSUM_VARIABLES = ("AWS_REQUEST_CHECKSUM_CALCULATION", "AWS_RESPONSE_CHECKSUM_VALIDATION")
ENGINE_SERVICES = ("trino", "jobmanager", "taskmanager", "sql-gateway", "runner")


def read(name: str) -> str:
    """Return the text of a file of the spike."""
    return (SPIKE_DIR / name).read_text()


def compose() -> dict:
    """Return the parsed Compose file of the spike."""
    return yaml.safe_load(read("compose.yml"))


def test_compose_is_a_separate_project() -> None:
    """The project has its own name, publishes no port and joins no external network."""
    parsed = compose()
    assert parsed["name"] == "srdp-iceberg-s3-spike"
    assert not [name for name, service in parsed["services"].items() if "ports" in service]
    assert "networks" not in parsed


@pytest.mark.parametrize("service", ENGINE_SERVICES)
def test_checksum_variables_pass_through(service: str) -> None:
    """A null value passes the variable on only when it is set, so unset never becomes an empty string."""
    environment = compose()["services"][service]["environment"]
    for name in CHECKSUM_VARIABLES:
        assert name in environment
        assert environment[name] is None


def test_services_are_hardened() -> None:
    """Every service except the database forbids new privileges."""
    for name, service in compose()["services"].items():
        if name != "db":
            assert "no-new-privileges:true" in service.get("security_opt", []), name


def test_trino_uses_own_keys() -> None:
    """Trino takes no vended credentials and gets its checksum algorithm from the environment."""
    catalog = read("trino/catalog/iceberg.properties")
    assert "vended-credentials-enabled=false" in catalog
    assert "s3.checksum-algorithm=${ENV:ICEBERG_S3_SPIKE_TRINO_CHECKSUM}" in catalog


def test_trino_reads_no_cached_files() -> None:
    """Trino keeps no S3 object in memory, so a read proves that the object exists."""
    assert "iceberg.metadata-cache.enabled=false" in read("trino/catalog/iceberg.properties").splitlines()


def test_no_reference_to_first_spike() -> None:
    """No file of the stack reads a variable of the spike of #94."""
    trino_files = [path for path in (SPIKE_DIR / "trino").rglob("*") if path.is_file()]
    assert trino_files
    for path in [SPIKE_DIR / "compose.yml", *trino_files]:
        assert "ICEBERG_SPIKE_" not in path.read_text(), path.name


def test_flink_image_has_no_kafka() -> None:
    """The Flink image holds the Iceberg jars without the CDC and lineage jars of #247."""
    dockerfile = read("flink/Dockerfile")
    assert "iceberg-aws-bundle-1.12.0.jar" in dockerfile
    assert "kafka" not in dockerfile.lower()
    assert "openlineage" not in dockerfile.lower()


@pytest.mark.parametrize("service", ["jobmanager", "taskmanager", "sql-gateway"])
def test_flink_finds_the_jobmanager(service: str) -> None:
    """Without the address the Flink image dials its own container ID, so no TaskManager registers."""
    assert compose()["services"][service]["environment"]["JOB_MANAGER_RPC_ADDRESS"] == "jobmanager"


def root_file(name: str) -> str:
    """Return the text of a file in the OpenTofu root."""
    return (TOFU_DIR / name).read_text()


def resource(kind: str, name: str) -> str:
    """Return the block of a resource in main.tf."""
    block = re.search(rf'resource "{kind}" "{name}" \{{.*?\n\}}', root_file("main.tf"), re.DOTALL)
    assert block, f"{kind}.{name}"
    return block[0]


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


def stub(home: Path, name: str, script: str) -> None:
    """Write an executable shell stub that shadows a tool of the recipes."""
    bin_dir = home / "stub-bin"
    bin_dir.mkdir(exist_ok=True)
    path = bin_dir / name
    path.write_text(f"#!/bin/sh\n{script}\n")
    path.chmod(0o755)


def stub_env(home: Path) -> dict[str, str]:
    """Return an environment with a temporary home and the stubs first on the path."""
    return {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{home / 'stub-bin'}{os.pathsep}{os.environ['PATH']}",
        "DOCKER_HOST": "unix:///nonexistent",
    }


def project_env(home: Path, *, demo_project: str) -> dict[str, str]:
    """Return a stub environment with the secrets files of the dev and the demo project."""
    write_secrets(
        home,
        "ovhcloud-dev.secrets",
        TF_VAR_service_name="dev-project",
        OVH_APPLY_CLIENT_ID="x",
        OVH_APPLY_CLIENT_SECRET="y",  # noqa: S106
    )
    write_secrets(home, "ovhcloud.secrets", TF_VAR_service_name=demo_project)
    return stub_env(home)


def docker_stub(home: Path, *, policy: str = "", failing: str = "nothing-fails") -> None:
    """Stub docker: log each call with its checksum variables, print a POLICY line for the part tables."""
    stub(
        home,
        "docker",
        f"""echo "$* |request=${{AWS_REQUEST_CHECKSUM_CALCULATION-unset}}"""
        f""" response=${{AWS_RESPONSE_CHECKSUM_VALIDATION-unset}}"""
        f""" trino=${{ICEBERG_S3_SPIKE_TRINO_CHECKSUM-unset}}"""
        f""" mode=${{ICEBERG_S3_SPIKE_MODE-unset}}" >> "{home}/docker.log"
case "$*" in
  inspect*) echo '["PASSWORD=hunter2","AWS_REQUEST_CHECKSUM_CALCULATION=when_required"]' ;;
  *" ps -q "*) echo container ;;
  *"runner tables") echo 'POLICY {policy}' ;;
esac
case "$*" in *"{failing}") exit 1 ;; esac""",
    )


def calls(home: Path, name: str) -> str:
    """Return the logged calls of a stub."""
    log = home / name
    return log.read_text() if log.exists() else ""


POLICY = (
    '{"default": {"objects": ["a/*"], "list_prefixes": ["a/"]}, "hash": {"objects": ["b/*"], "list_prefixes": ["b/"]}}'
)


def test_bucket_name_matches_cases_prefix() -> None:
    """The bucket name starts with the prefix that cases.py refuses to empty beyond."""
    assert '"srdp-iceberg-s3-spike-${random_id.suffix.hex}"' in root_file("main.tf")


def test_bucket_goes_before_the_owner_rights() -> None:
    """The bucket depends on the key and the policy of its owner, so tofu deletes the bucket before them."""
    depends = re.search(r"depends_on\s*=\s*\[(.*?)\]", resource("ovh_cloud_storage_object_bucket", "spike"), re.DOTALL)
    assert depends
    assert {name.strip() for name in depends[1].split(",") if name.strip()} == {
        "ovh_cloud_project_user_s3_credential.owner",
        "ovh_cloud_project_user_s3_policy.owner",
    }


def test_owner_policy_is_bucket_only() -> None:
    """The owner policy names only the bucket and its objects, and no lifecycle action."""
    owner = resource("ovh_cloud_project_user_s3_policy", "owner")
    resources = set(re.findall(r'"arn:aws:s3:::[^"]*"', owner))
    assert resources == {'"arn:aws:s3:::${local.bucket}"', '"arn:aws:s3:::${local.bucket}/*"'}
    assert "Lifecycle" not in owner


def test_reader_policy_is_read_only() -> None:
    """The reader statements hold GetObject, ListBucket and GetBucketLocation, and no write action."""
    reader = resource("ovh_cloud_project_user_s3_policy", "reader")
    assert set(re.findall(r'"(s3:(?:[A-Z][A-Za-z]*|\*))"', reader)) == {
        "s3:GetObject",
        "s3:ListBucket",
        "s3:GetBucketLocation",
    }
    assert "NotAction" not in reader


def test_reader_list_has_prefix_condition() -> None:
    """The list statement of a reader is limited to its prefixes."""
    reader = resource("ovh_cloud_project_user_s3_policy", "reader")
    assert '"s3:prefix"' in reader
    assert "StringLike" in reader


def test_reader_default_reads_nothing() -> None:
    """Before the policy of the spike, each reader points at a prefix that holds no object."""
    variables = root_file("variables.tf")
    assert variables.count('"unset/*"') == 2
    assert variables.count('"unset/"') == 2


@pytest.mark.parametrize("output", ["owner_access_key_id", "owner_secret_access_key", "reader_keys"])
def test_secret_outputs_are_sensitive(output: str) -> None:
    """Every output with a key is sensitive."""
    block = re.search(rf'output "{output}" \{{.*?\n\}}', root_file("outputs.tf"), re.DOTALL)
    assert block
    assert re.search(r"sensitive\s+= true", block[0])


def test_bucket_refuses_demo_project(tmp_path: Path) -> None:
    """spike-iceberg-s3-bucket exits 1 before any tofu call when the demo project equals the dev one."""
    env = project_env(tmp_path, demo_project="dev-project")
    stub(tmp_path, "tofu", f'touch "{tmp_path / TOFU_MARKER}"; exit 99')
    result = run_just("spike-iceberg-s3-bucket", env=env)
    assert result.returncode == 1
    assert "refuse" in result.stderr
    assert not (tmp_path / TOFU_MARKER).exists()


@pytest.mark.parametrize(
    "args",
    [
        ("nope",),
        ("checksums", "nope"),
        *((part, mode) for part in ("maintenance", "race") for mode in ("default", "request", "crc32", "nope")),
    ],
    ids="-".join,
)
def test_run_rejects_argument(tmp_path: Path, args: tuple[str, ...]) -> None:
    """An unknown part or mode, or a mode other than both for maintenance and race, exits 2 before any docker call."""
    docker_stub(tmp_path)
    result = run_just("spike-iceberg-s3-run", *args, env=stub_env(tmp_path))
    assert result.returncode == 2
    assert not calls(tmp_path, "docker.log")


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("default", "request=unset response=unset trino=unset mode=default"),
        ("request", "request=when_required response=unset trino=unset mode=request"),
        ("both", "request=when_required response=when_required trino=unset mode=both"),
        ("crc32", "request=unset response=unset trino=CRC32 mode=crc32"),
    ],
)
def test_run_sets_variables_per_mode(tmp_path: Path, mode: str, expected: str) -> None:
    """A mode sets its variables and removes those of the caller."""
    docker_stub(tmp_path)
    env = {
        **stub_env(tmp_path),
        "AWS_REQUEST_CHECKSUM_CALCULATION": "",
        "AWS_RESPONSE_CHECKSUM_VALIDATION": "",
        "ICEBERG_S3_SPIKE_TRINO_CHECKSUM": "SHA256",
    }
    result = run_just("spike-iceberg-s3-run", "checksums", mode, env=env)
    assert result.returncode == 0, result.stderr
    runner = [line for line in calls(tmp_path, "docker.log").splitlines() if "runner checksums |" in line]
    assert [line.split("|")[1] for line in runner] == [expected]


def test_run_logs_only_checksum_variables(tmp_path: Path) -> None:
    """Each engine gets a CHECKSUM_ENV line without its other variables."""
    docker_stub(tmp_path)
    result = run_just("spike-iceberg-s3-run", "race", env=stub_env(tmp_path))
    assert result.returncode == 0, result.stderr
    for service in ("trino", "jobmanager", "taskmanager", "sql-gateway"):
        assert f'CHECKSUM_ENV {service} ["AWS_REQUEST_CHECKSUM_CALCULATION=when_required"]' in result.stdout
    assert "hunter2" not in result.stdout + result.stderr
    assert "{{json .Config.Env}}" in calls(tmp_path, "docker.log")


def test_run_fails_with_the_runner(tmp_path: Path) -> None:
    """A failing runner fails the recipe."""
    docker_stub(tmp_path, failing="runner race")
    assert run_just("spike-iceberg-s3-run", "race", env=stub_env(tmp_path)).returncode != 0


@pytest.mark.parametrize("mode", [(), ("crc32",), ("nope",)], ids=["no-mode", "mode", "unknown-mode"])
def test_run_clean_starts_only_the_runner(tmp_path: Path, mode: tuple[str, ...]) -> None:
    """The part clean starts no engine, keeps the volumes and ignores the mode."""
    docker_stub(tmp_path)
    result = run_just("spike-iceberg-s3-run", "clean", *mode, env=stub_env(tmp_path))
    assert result.returncode == 0, result.stderr
    log = calls(tmp_path, "docker.log")
    assert len(log.splitlines()) == 1
    assert "run --rm --no-deps -T runner clean" in log


def test_run_defaults_to_both() -> None:
    """Without a mode, PyArrow gets both variables."""
    assert "spike-iceberg-s3-run part mode='both'" in shown("spike-iceberg-s3-run")


STACK_SECRETS = {
    "ICEBERG_S3_SPIKE_PG_PASSWORD": "p",
    "ICEBERG_S3_SPIKE_LAKEKEEPER_ENCRYPTION_KEY": "k",
}
KEY_SECRETS = {
    "ICEBERG_S3_SPIKE_ENDPOINT": "e",
    "ICEBERG_S3_SPIKE_READER_HASH_SECRET_ACCESS_KEY": "s",
}
BUCKET_SECRET = {"ICEBERG_S3_SPIKE_BUCKET": "b"}


def destroy_run(
    home: Path, secrets: dict[str, str], *, failing: str = "nothing-fails", destroy: str = "exit 0"
) -> subprocess.CompletedProcess[str]:
    """Run the destroy recipe against stubs of docker and tofu, which log their calls in one file."""
    env = project_env(home, demo_project="demo-project")
    docker_stub(home, failing=failing)
    stub(home, "tofu", f'echo "tofu $*" >> "{home}/docker.log"; case "$1" in destroy) {destroy} ;; esac')
    write_secrets(home, SECRETS_FILE, **secrets)
    return run_just("spike-iceberg-s3-destroy", env=env)


def destroy_steps(home: Path) -> list[str]:
    """Return the order of the stops of the stack, the clean and the tofu destroy."""
    words = {" down ": "down", "runner clean": "clean", "tofu destroy": "destroy"}
    lines = calls(home, "docker.log").splitlines()
    return [step for line in lines for word, step in words.items() if word in line]


def test_destroy_stops_the_stack_around_clean(tmp_path: Path) -> None:
    """The stack stops before clean, so no job refills the bucket, and again after tofu destroy."""
    result = destroy_run(tmp_path, STACK_SECRETS | KEY_SECRETS | BUCKET_SECRET)
    assert result.returncode == 0, result.stderr
    assert "destroyed, state is empty" in result.stdout
    assert destroy_steps(tmp_path) == ["down", "clean", "destroy", "down"]


def test_destroy_keeps_only_stack_secrets(tmp_path: Path) -> None:
    """After a failed first apply, destroy skips clean and keeps only the two lines of the stack."""
    result = destroy_run(tmp_path, STACK_SECRETS | KEY_SECRETS)
    assert result.returncode == 0, result.stderr
    left = (tmp_path / ".config" / "platform" / SECRETS_FILE).read_text()
    assert left == "ICEBERG_S3_SPIKE_PG_PASSWORD=p\nICEBERG_S3_SPIKE_LAKEKEEPER_ENCRYPTION_KEY=k\n"
    assert not list((tmp_path / ".config" / "platform").glob("*.bak"))
    assert destroy_steps(tmp_path) == ["down", "destroy", "down"]


def test_destroy_stops_on_failed_clean(tmp_path: Path) -> None:
    """A failing clean stops the recipe before tofu destroy, and every secret stays."""
    secrets = STACK_SECRETS | KEY_SECRETS | BUCKET_SECRET
    result = destroy_run(tmp_path, secrets, failing="runner clean")
    assert result.returncode != 0
    assert destroy_steps(tmp_path) == ["down", "clean"]
    left = (tmp_path / ".config" / "platform" / SECRETS_FILE).read_text()
    assert left == "".join(f"{key}={value}\n" for key, value in secrets.items())


def test_destroy_fails_with_tofu(tmp_path: Path) -> None:
    """A failing tofu destroy fails the recipe behind the mask, and the key lines stay for a retry."""
    secrets = STACK_SECRETS | KEY_SECRETS | BUCKET_SECRET
    result = destroy_run(tmp_path, secrets, destroy=f'echo "id {"0123456789abcdef" * 2}" >&2; exit 1')
    assert result.returncode != 0
    assert "id <key>" in result.stdout
    assert "0123456789abcdef" not in result.stdout + result.stderr
    assert "destroyed" not in result.stdout
    left = (tmp_path / ".config" / "platform" / SECRETS_FILE).read_text()
    assert left == "".join(f"{key}={value}\n" for key, value in secrets.items())


def test_bucket_stops_on_failed_apply(tmp_path: Path) -> None:
    """A failing tofu apply stops the recipe behind the mask, and writes no key."""
    env = project_env(tmp_path, demo_project="demo-project")
    stub(tmp_path, "tofu", 'case "$1" in apply) echo "id 0123456789abcdef0123456789abcdef" >&2; exit 1 ;; esac')
    result = run_just("spike-iceberg-s3-bucket", env=env)
    assert result.returncode != 0
    assert "id <key>" in result.stdout
    assert "0123456789abcdef" not in result.stdout + result.stderr
    assert not (tmp_path / ".config" / "platform" / SECRETS_FILE).exists()


def layout_run(home: Path, *, policy: str, failing: str = "nothing-fails", apply_status: int = 0) -> int:
    """Run the layout recipe against stubs of docker and tofu and return its exit code."""
    env = project_env(home, demo_project="demo-project")
    stub(home, "tofu", f'echo "$*" >> "{home}/tofu.log"; case "$1" in apply) exit {apply_status} ;; esac')
    docker_stub(home, policy=policy, failing=failing)
    return run_just("spike-iceberg-s3-layout", env=env).returncode


def test_layout_passes_the_policy_to_tofu(tmp_path: Path) -> None:
    """The POLICY line of the part tables becomes reader_access, and layout runs in the same stack."""
    assert layout_run(tmp_path, policy=POLICY) == 0
    assert f"-var reader_access={POLICY}" in calls(tmp_path, "tofu.log")
    log = calls(tmp_path, "docker.log")
    assert "runner layout" in log
    assert log.count(" down ") == 1


@pytest.mark.parametrize(
    "policy",
    ["", '{"default": {}}', '{"default": {}, "hash": {}, "other": {}}', "not json"],
    ids=["empty", "one-key", "extra-key", "no-json"],
)
def test_layout_stops_on_bad_policy(tmp_path: Path, policy: str) -> None:
    """Without a policy for exactly both layouts, the recipe applies nothing."""
    assert layout_run(tmp_path, policy=policy) != 0
    assert "apply" not in calls(tmp_path, "tofu.log")
    assert "runner layout" not in calls(tmp_path, "docker.log")


def test_layout_stops_when_tables_fails(tmp_path: Path) -> None:
    """A failing part tables stops the recipe behind tee."""
    assert layout_run(tmp_path, policy=POLICY, failing="runner tables") != 0
    assert "apply" not in calls(tmp_path, "tofu.log")


def test_layout_stops_when_apply_fails(tmp_path: Path) -> None:
    """A failing tofu apply stops the recipe before the part layout."""
    assert layout_run(tmp_path, policy=POLICY, apply_status=1) != 0
    assert "runner layout" not in calls(tmp_path, "docker.log")


def test_layout_applies_policy_between_parts() -> None:
    """The policy goes on after the tables exist and before the reads."""
    text = shown("spike-iceberg-s3-layout")
    assert text.index("runner tables") < text.index("tofu apply") < text.index("runner layout")


def test_layout_sets_both_variables() -> None:
    """Both checksum variables are exported before the stack starts."""
    text = shown("spike-iceberg-s3-layout")
    for name in CHECKSUM_VARIABLES:
        assert text.index(f"{name}=when_required") < text.index("up -d")


def test_full_run_order() -> None:
    """The spike recipe runs every measurement in order, stops the stack last and neither cleans nor destroys."""
    text = shown("spike-iceberg-s3")
    steps = [
        "just spike-iceberg-s3-bucket",
        "just spike-iceberg-s3-layout",
        "run checksums default",
        "run checksums request",
        "run checksums both",
        "run checksums crc32",
        "run maintenance",
        "run race",
        "just spike-iceberg-s3-down",
    ]
    positions = [text.index(step) for step in steps]
    assert positions == sorted(positions)
    assert text.splitlines()[-1].strip() == "just spike-iceberg-s3-down"
    assert "run clean" not in text
    assert "destroy" not in text.split(":\n", 1)[1]


@pytest.mark.parametrize("recipe", RECIPES)
def test_recipes_leave_first_spike_alone(recipe: str) -> None:
    """No recipe reads the secrets file or the state of the spike of #94."""
    text = shown(recipe)
    assert "iceberg-spike.secrets" not in text
    assert "ovhcloud-iceberg-spike.tfstate" not in text


def test_stack_gets_the_own_secrets_file(tmp_path: Path) -> None:
    """Every docker call that needs a secret gets the secrets file of this spike, and none gets another file."""
    assert layout_run(tmp_path, policy=POLICY) == 0
    for part in ("checksums", "clean"):
        assert run_just("spike-iceberg-s3-run", part, env=stub_env(tmp_path)).returncode == 0
    own = str(tmp_path / ".config" / "platform" / SECRETS_FILE)
    log = calls(tmp_path, "docker.log")
    assert set(re.findall(r"--env-file (\S+)", log)) == {own}
    needy = [line for line in log.splitlines() if line.startswith("compose ")]
    assert needy
    assert all(line.startswith(f"compose --env-file {own} ") for line in needy)


@pytest.mark.parametrize("recipe", ["spike-iceberg-s3-bucket", "spike-iceberg-s3-layout", "spike-iceberg-s3-destroy"])
def test_tofu_output_is_masked(recipe: str) -> None:
    """Each tofu change runs through the mask for key ids."""
    assert "sed -E 's/[0-9a-f]{32}/<key>/g'" in shown(recipe)
