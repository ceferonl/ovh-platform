"""Tests for the recipes padc-up, padc-down and padc-s3-key-check, with a stub for just, uv and kubectl."""

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
STUBS = {
    "just": 'echo "just $*" >> "$LOG"\n[ "$1" = "$FAIL_RECIPE" ] && exit 1\n'
    '[ -n "$FAIL_OUTPUT" ] && [ "$6" = "$FAIL_OUTPUT" ] && exit 1\n'
    '[ "$1" = padc-hub-plan ] && echo "$HUB_PLAN"\n'
    '[ "$1" = _padc-tofu ] && [ "$4" = output ] && echo "value-of-$6"\n'
    "exit 0\n",
    "uv": 'echo "uv $* kubeconfig=$KUBECONFIG lake_secret=${PADC_LAKE_SECRET_ACCESS_KEY:+set}" >> "$LOG"\n'
    'case "$*" in *srdp.setup.padc_s3_keys*) env | grep ^PADC_LAKE_ > "$LOG.lake";; esac\n'
    'case "$*" in *srdp.setup.padc_lake_switch*) env | grep -E "^PADC_(OLD_)?LAKE_" > "$LOG.lake";; esac\n'
    'case "$*" in *"padc_destroy_pr open"*) echo https://github.com/example/demo/pull/7;; esac\n'
    '[ -n "$FAIL_MODULE" ] && [ "${FAIL_BUCKET:-$PADC_LAKE_BUCKET}" = "$PADC_LAKE_BUCKET" ] && '
    'case "$*" in *"$FAIL_MODULE"*) exit 1;; esac\n'
    "exit 0\n",
    "git": 'echo "git $*" >> "$LOG"\n'
    'case "$1" in\nremote) echo https://github.com/example/demo.git;;\n'
    'fetch) [ -n "$FAIL_FETCH" ] && { echo "fatal: unable to access origin" >&2; exit 128; };;\n'
    'cat-file) [ -n "$DESTROY_ON_MAIN" ] && exit 0\n'
    "echo \"fatal: path 'DESTROY' does not exist in 'origin/main'\" >&2; exit 128;;\nesac\nexit 0\n",
    "kubectl": 'printf "%s" "$OPENMETADATA"\n',
}


@dataclass(frozen=True)
class Rollout:
    """A copy of the Justfile with a tmp HOME, where a nested just only logs its arguments."""

    root: Path
    just: str

    def run(self, recipe: str, env: str = "stage", *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        """Run a recipe with the real just and the stubs on PATH."""
        # Fixed argv, no shell: every argument comes from this test module.
        return subprocess.run(  # noqa: S603
            [self.just, recipe, env, *args],
            cwd=self.root,
            env={
                **os.environ,
                "HOME": str(self.root),
                "PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}",
                "LOG": str(self.root / "log"),
                **extra,
            },
            capture_output=True,
            text=True,
            check=False,
        )

    @property
    def calls(self) -> list[str]:
        """Return the recipes and the module commands that ran, in order."""
        path = self.root / "log"
        lines = path.read_text().splitlines() if path.exists() else []
        # just itself runs uv to read srdp.toml, before any recipe.
        modules = (
            "srdp.setup.padc_env",
            "srdp.setup.padc_lake",
            "srdp.setup.padc_destroy_pr",
            "srdp.setup.padc_s3_keys",
        )
        lines = [line for line in lines if not line.startswith(("git ", "uv ")) or any(m in line for m in modules)]
        lines = [
            re.sub(r"^uv .*srdp\.setup\.(padc_lake|padc_destroy_pr|padc_s3_keys) ([\w-]+) .*$", r"module \1 \2", line)
            for line in lines
        ]
        return [re.sub(r"^uv .*srdp\.setup\.padc_env (\w+) .*$", r"module \1", line) for line in lines]

    @property
    def git_calls(self) -> list[str]:
        """Return the git calls, in order."""
        path = self.root / "log"
        lines = path.read_text().splitlines() if path.exists() else []
        return [line for line in lines if line.startswith("git ")]


@pytest.fixture
def rollout(tmp_path: Path) -> Rollout:
    """Build the sandbox for stage without a mesh router."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    cfg = tmp_path / ".config" / "platform"
    cfg.mkdir(parents=True)
    (cfg / "ovhcloud-stage.secrets").write_text("TF_VAR_mesh_router=false\n")
    (tmp_path / "bin").mkdir()
    for name, body in STUBS.items():
        stub = tmp_path / "bin" / name
        stub.write_text(f"#!/bin/sh\n{body}")
        stub.chmod(0o755)
    return Rollout(tmp_path, just)


def with_mesh(rollout: Rollout) -> None:
    """Turn the mesh router of stage on."""
    (rollout.root / ".config" / "platform" / "ovhcloud-stage.secrets").write_text("TF_VAR_mesh_router=true\n")


def test_up_order(rollout: Rollout) -> None:
    """The secrets follow the apply, and the OIDC client comes after Flux."""
    result = rollout.run("padc-up")
    assert result.returncode == 0, result.stderr
    assert rollout.calls == [
        "just padc-apply stage",
        "just padc-use-kubeconfig stage",
        "just padc-secrets stage",
        "module sync",
        "just padc-oidc stage",
    ]


def test_up_stops_on_failed_apply(rollout: Rollout) -> None:
    """A failed apply writes no secret."""
    assert rollout.run("padc-up", FAIL_RECIPE="padc-apply").returncode != 0
    assert rollout.calls == ["just padc-apply stage"]


def test_up_sets_up_openmetadata(rollout: Rollout) -> None:
    """The OpenMetadata setup runs last when its HelmRelease exists."""
    result = rollout.run("padc-up", OPENMETADATA="helmrelease/openmetadata")
    assert result.returncode == 0, result.stderr
    assert rollout.calls[-2:] == ["just padc-oidc stage", "just padc-openmetadata-setup stage"]


def test_up_goes_on_with_clean_hub(rollout: Rollout) -> None:
    """With a mesh router the hub plan runs after the secrets, and no change lets the recipe go on."""
    with_mesh(rollout)
    result = rollout.run("padc-up", HUB_PLAN="No changes. Your infrastructure matches the configuration.")
    assert result.returncode == 0, result.stderr
    assert rollout.calls[2:5] == ["just padc-secrets stage", "just padc-hub-plan", "module sync"]


def test_up_stops_on_hub_change(rollout: Rollout) -> None:
    """A hub plan with changes is shown for review and never applied by the recipe."""
    with_mesh(rollout)
    result = rollout.run("padc-up", HUB_PLAN="Plan: 1 to add, 0 to change, 0 to destroy.")
    assert result.returncode != 0
    assert "Plan: 1 to add" in result.stdout
    assert "just padc-hub-apply" in result.stderr
    assert "just padc-up stage" in result.stderr
    assert rollout.calls[-1] == "just padc-hub-plan"


def test_down_order(rollout: Rollout) -> None:
    """The pad D state is read first, and the cluster is drained before the destroy."""
    result = rollout.run("padc-down")
    assert result.returncode == 0, result.stderr
    assert rollout.calls == [
        "just _ovhcloud-tofu integration stage PLAN state list",
        "just padc-use-kubeconfig stage",
        "module drain",
        "just _padc-destroy stage",
    ]


def test_down_uses_the_env_cluster_and_zone(rollout: Rollout) -> None:
    """The drain gets the kubeconfig, the zone and the DNS file of its own environment."""
    rollout.run("padc-down")
    (line,) = [line for line in (rollout.root / "log").read_text().splitlines() if "srdp.setup.padc_env" in line]
    cfg = rollout.root / ".config" / "platform"
    assert f"kubeconfig={cfg}/kubeconfig-padc-stage.yaml" in line
    assert f"srdp.setup.padc_env drain stage stage.hhs.demo-platform.eu {cfg}/ovhcloud-padc-dns.secrets" in line


def tofu_output(env: str, name: str) -> str:
    """Return the call that reads one raw output of an env with the plan account."""
    return f"just _padc-tofu {env} PLAN output -raw {name}"


def bucket_steps(env: str, bucket: str, key: str) -> list[str]:
    """Return the calls that copy and empty one bucket."""
    names = (bucket, f"{key}_access_key_id", f"{key}_secret_access_key")
    return [*(tofu_output(env, name) for name in names), "module padc_lake copy", "module padc_lake empty"]


DESTROY_STEPS = [
    "module padc_destroy_pr check",
    tofu_output("stage", "s3_host"),
    tofu_output("stage", "s3_region"),
    *bucket_steps("stage", "lake_bucket", "lake_owner"),
    "module padc_destroy_pr open",
]
MARKER = "deploy/opentofu/ovhcloud/lakehouse/envs/stage/DESTROY"


def test_destroy_runs_through_atlantis(rollout: Rollout) -> None:
    """The destroy copies, empties and opens the PR, then prints the apply command, without #337 stop."""
    result = rollout.run("_padc-destroy")
    assert result.returncode == 0, result.stderr
    assert rollout.calls == DESTROY_STEPS
    assert rollout.git_calls[:2] == ["git fetch --quiet origin main", f"git cat-file -e origin/main:{MARKER}"]
    assert "https://github.com/example/demo/pull/7" in result.stdout
    assert "atlantis plan -d deploy/opentofu/ovhcloud/lakehouse/envs/stage" in result.stdout
    assert "atlantis apply -d deploy/opentofu/ovhcloud/lakehouse/envs/stage" in result.stdout


def test_destroy_copies_to_dated_dir(rollout: Rollout) -> None:
    """The copy goes to ~/.local/share/platform/lake-stage-<UTC>/."""
    rollout.run("_padc-destroy")
    (line,) = [line for line in (rollout.root / "log").read_text().splitlines() if "padc_lake copy" in line]
    assert re.search(rf"{re.escape(str(rollout.root))}/\.local/share/platform/lake-stage-\d{{8}}T\d{{6}}Z\b", line)


def test_destroy_dev_copies_both_buckets(rollout: Rollout) -> None:
    """On dev the old bucket follows the lake bucket, and the PR opens after both are empty."""
    (rollout.root / ".config" / "platform" / "ovhcloud-dev.secrets").write_text("TF_VAR_mesh_router=false\n")
    result = rollout.run("_padc-destroy", "dev")
    assert result.returncode == 0, result.stderr
    assert rollout.calls == [
        "module padc_destroy_pr check",
        tofu_output("dev", "s3_host"),
        tofu_output("dev", "s3_region"),
        *bucket_steps("dev", "lake_bucket", "lake_owner"),
        *bucket_steps("dev", "ducklake_bucket", "ducklake_writer"),
        "module padc_destroy_pr open",
    ]
    log = (rollout.root / "log").read_text().splitlines()
    copies = [line.split("padc_lake copy ")[-1] for line in log if "padc_lake copy " in line]
    first, second = (copy.split()[0] for copy in copies)
    assert first.endswith("/value-of-lake_bucket")
    assert second.endswith("/value-of-ducklake_bucket")
    assert Path(first).parent == Path(second).parent


@pytest.mark.parametrize("module", ["padc_lake copy", "padc_lake empty"])
def test_destroy_dev_names_copy_on_2nd(rollout: Rollout, module: str) -> None:
    """A failure on the old bucket of dev still says where the copies are."""
    (rollout.root / ".config" / "platform" / "ovhcloud-dev.secrets").write_text("TF_VAR_mesh_router=false\n")
    result = rollout.run("_padc-destroy", "dev", FAIL_MODULE=module, FAIL_BUCKET="value-of-ducklake_bucket")
    assert result.returncode != 0
    (hint,) = re.findall(r"complete copy of: (.*), in ", result.stderr)
    copied = ["value-of-lake_bucket"]
    if module == "padc_lake empty":
        copied.append("value-of-ducklake_bucket")
    assert hint.split() == copied
    assert "module padc_destroy_pr open" not in rollout.calls


def test_destroy_hides_lake_key(rollout: Rollout) -> None:
    """The owner secret never shows in argv or output, and reaches the module as env."""
    result = rollout.run("_padc-destroy")
    log = (rollout.root / "log").read_text()
    secret = "value-of-lake_owner_secret_access_key"  # noqa: S105  # synthetic test value
    assert secret not in result.stdout + result.stderr
    assert not [line for line in log.splitlines() if line.startswith("uv ") and secret in line]
    assert "lake_secret=set" in log


KEY_CHECK_OUTPUTS = [
    tofu_output("stage", "s3_host"),
    tofu_output("stage", "s3_region"),
    tofu_output("stage", "lake_bucket"),
    tofu_output("stage", "lake_prefix"),
    "just _padc-tofu stage PLAN output -json lake_services",
    "just _padc-tofu stage PLAN output -json lake_service_secrets",
    tofu_output("stage", "lake_owner_access_key_id"),
    tofu_output("stage", "lake_owner_secret_access_key"),
]


def test_key_check_gives_outputs_as_env(rollout: Rollout) -> None:
    """The module gets the eight outputs in its environment."""
    result = rollout.run("padc-s3-key-check")
    assert result.returncode == 0, result.stderr
    assert rollout.calls == [*KEY_CHECK_OUTPUTS, "module padc_s3_keys check"]
    assert set((rollout.root / "log.lake").read_text().splitlines()) == {
        "PADC_LAKE_ENDPOINT=https://value-of-s3_host",
        "PADC_LAKE_REGION=value-of-s3_region",
        "PADC_LAKE_BUCKET=value-of-lake_bucket",
        "PADC_LAKE_PREFIX=value-of-lake_prefix",
        "PADC_LAKE_SERVICES=value-of-lake_services",
        "PADC_LAKE_SERVICE_SECRETS=value-of-lake_service_secrets",
        "PADC_LAKE_ACCESS_KEY_ID=value-of-lake_owner_access_key_id",
        "PADC_LAKE_SECRET_ACCESS_KEY=value-of-lake_owner_secret_access_key",
    }


def test_key_check_hides_keys(rollout: Rollout) -> None:
    """No value of a sensitive output shows in argv or in the output of the recipe."""
    key_file = rollout.root / "old key.json"
    key_file.write_text("old-key-content")
    results = [rollout.run("padc-s3-key-check"), rollout.run("padc-s3-key-check", "stage", str(key_file))]
    assert [result.returncode for result in results] == [0, 0]
    seen = (rollout.root / "log").read_text() + "".join(result.stdout + result.stderr for result in results)
    assert "srdp.setup.padc_s3_keys check" in seen
    assert f"srdp.setup.padc_s3_keys old-key {key_file} " in seen
    for name in ("lake_service_secrets", "lake_owner_access_key_id", "lake_owner_secret_access_key"):
        assert f"value-of-{name}" not in seen
    assert "old-key-content" not in seen


def test_key_check_needs_the_old_key_file(rollout: Rollout) -> None:
    """A path without a file stops before the first output, and names the path."""
    result = rollout.run("padc-s3-key-check", "stage", "/no/such/key.json")
    assert result.returncode != 0
    assert "/no/such/key.json" in result.stderr
    assert rollout.calls == []


def test_key_check_stops_without_output(rollout: Rollout) -> None:
    """A failed read of an output runs no check."""
    result = rollout.run("padc-s3-key-check", FAIL_OUTPUT="lake_service_secrets")
    assert result.returncode != 0
    assert rollout.calls == KEY_CHECK_OUTPUTS[:6]


def test_destroy_stops_on_marker_on_main(rollout: Rollout) -> None:
    """A DESTROY on origin/main stops before any step."""
    result = rollout.run("_padc-destroy", DESTROY_ON_MAIN="1")
    assert result.returncode != 0
    assert "not finished" in result.stderr
    assert rollout.calls == []


@pytest.mark.parametrize(
    ("module", "done", "step", "hint"),
    [
        ("padc_destroy_pr check", 1, "step 1 (check)", False),
        ("padc_lake copy", 7, "step 2 (copy)", False),
        ("padc_lake empty", 8, "step 3 (empty)", True),
        ("padc_destroy_pr open", 9, "step 4 (open)", True),
    ],
)
def test_destroy_stops_at_failed_step(rollout: Rollout, module: str, done: int, step: str, hint: bool) -> None:  # noqa: FBT001  # parametrized flag
    """A failed step stops the recipe, names the step, and runs nothing after it."""
    result = rollout.run("_padc-destroy", FAIL_MODULE=module)
    assert result.returncode != 0
    assert f"_padc-destroy: {step}" in result.stderr
    assert ("complete copy of:" in result.stderr) is hint
    assert rollout.calls == DESTROY_STEPS[:done]


def test_destroy_stops_on_failed_fetch(rollout: Rollout) -> None:
    """A failed git fetch gives the step 1 message and runs no step."""
    result = rollout.run("_padc-destroy", FAIL_FETCH="1")
    assert result.returncode != 0
    assert "_padc-destroy: step 1 (check) of stage failed" in result.stderr
    assert rollout.calls == []


def test_up_stops_on_failed_fetch(rollout: Rollout) -> None:
    """A failed git fetch stops padc-up with its own message."""
    result = rollout.run("padc-up", FAIL_FETCH="1")
    assert result.returncode != 0
    assert "cannot fetch origin/main" in result.stderr
    assert rollout.calls == []


@pytest.mark.parametrize("recipe", ["padc-up", "_padc-destroy"])
def test_absent_marker_prints_no_git_error(rollout: Rollout, recipe: str) -> None:
    """The check for the marker hides the git fatal line when the marker is absent."""
    result = rollout.run(recipe)
    assert "fatal:" not in result.stderr


def test_destroy_prod_names_atlantis_prod(rollout: Rollout) -> None:
    """On prod, the next steps are atlantis-prod plan -d and atlantis-prod apply -d."""
    (rollout.root / ".config" / "platform" / "ovhcloud-prod.secrets").write_text("TF_VAR_mesh_router=false\n")
    result = rollout.run("_padc-destroy", "prod")
    assert result.returncode == 0, result.stderr
    assert "atlantis-prod plan -d deploy/opentofu/ovhcloud/lakehouse/envs/prod" in result.stdout
    assert "atlantis-prod apply -d deploy/opentofu/ovhcloud/lakehouse/envs/prod" in result.stdout


def test_up_stops_on_marker_on_main(rollout: Rollout) -> None:
    """padc-up stops while origin/main has DESTROY of the env."""
    result = rollout.run("padc-up", DESTROY_ON_MAIN="1")
    assert result.returncode != 0
    assert "DESTROY" in result.stderr
    assert rollout.calls == []


GUARDED = "just _ovhcloud-guarded-apply lakehouse stage"


def test_apply_builds_cluster_first(rollout: Rollout) -> None:
    """Both rounds go through the guarded apply, the cluster round first."""
    result = rollout.run("padc-apply")
    assert result.returncode == 0, result.stderr
    assert rollout.calls == [f"{GUARDED} -target=module.cluster", GUARDED]


def test_apply_stops_after_cluster(rollout: Rollout) -> None:
    """A failed cluster round runs no second round."""
    assert rollout.run("padc-apply", FAIL_RECIPE="_ovhcloud-guarded-apply").returncode != 0
    assert rollout.calls == [f"{GUARDED} -target=module.cluster"]


OIDC_STUBS = {
    "curl": "exit 0\n",
    "sleep": 'echo "sleep $*" >> "$LOG"\n',
    "uv": 'case "$*" in *srdp.setup.padc_oidc*) echo "uv $*" >> "$LOG"; echo "a log line"; echo new-client;; esac\n',
    # The Secret carries the old client on the first read and the new client after that.
    "kubectl": 'echo "kubectl $*" >> "$LOG"\ncase "$*" in *"get secret"*)\n'
    'if [ -f "$HOME/read" ]; then printf new-client | base64; else touch "$HOME/read"; printf old-client | base64; fi;;\n'
    "esac\n",
}


def test_oidc_restarts_proxy_after_new_client(rollout: Rollout) -> None:
    """The module gets namespace, domain and env, and the proxy restarts once the Secret holds the new client."""
    names = ("OKMS_ID", "OKMS_REST_ENDPOINT", "OVH_APPLY_CLIENT_ID", "OVH_APPLY_CLIENT_SECRET")
    secrets = "".join(f"{name}=example\n" for name in names)
    (rollout.root / ".config" / "platform" / "ovhcloud-stage.secrets").write_text(secrets)
    for name, body in OIDC_STUBS.items():
        stub = rollout.root / "bin" / name
        stub.write_text(f"#!/bin/sh\n{body}")
        stub.chmod(0o755)
    result = rollout.run("padc-oidc")
    assert result.returncode == 0, result.stderr
    read = "kubectl -n srdp get secret srdp-oauth2-proxy -o jsonpath={.data.client-id}"
    log = re.sub(r"force-sync=\d+", "force-sync=<now>", (rollout.root / "log").read_text()).splitlines()
    assert log == [
        "uv run --no-project python -m srdp.setup.padc_oidc srdp stage.hhs.demo-platform.eu stage",
        "kubectl -n srdp annotate externalsecret srdp-oauth2-proxy force-sync=<now> --overwrite",
        read,
        "sleep 5",
        read,
        "kubectl -n srdp rollout restart deployment/srdp-oauth2-proxy",
    ]


SWITCH_OUTPUTS = [
    tofu_output("dev", name)
    for name in (
        "s3_host",
        "s3_region",
        "ducklake_bucket",
        "ducklake_reader_access_key_id",
        "ducklake_reader_secret_access_key",
        "lake_bucket",
        "lake_owner_access_key_id",
        "lake_owner_secret_access_key",
    )
]


def test_switch_copy_reads_old_with_reader(rollout: Rollout) -> None:
    """The old bucket is read with the reader key, the new bucket is written with the owner key."""
    result = rollout.run("padc-lake-switch-copy", "dev")
    assert result.returncode == 0, result.stderr
    assert [line for line in rollout.calls if line.startswith("just ")] == SWITCH_OUTPUTS
    assert set((rollout.root / "log.lake").read_text().splitlines()) == {
        "PADC_OLD_LAKE_ENDPOINT=https://value-of-s3_host",
        "PADC_OLD_LAKE_REGION=value-of-s3_region",
        "PADC_OLD_LAKE_BUCKET=value-of-ducklake_bucket",
        "PADC_OLD_LAKE_ACCESS_KEY_ID=value-of-ducklake_reader_access_key_id",
        "PADC_OLD_LAKE_SECRET_ACCESS_KEY=value-of-ducklake_reader_secret_access_key",
        "PADC_LAKE_ENDPOINT=https://value-of-s3_host",
        "PADC_LAKE_REGION=value-of-s3_region",
        "PADC_LAKE_BUCKET=value-of-lake_bucket",
        "PADC_LAKE_ACCESS_KEY_ID=value-of-lake_owner_access_key_id",
        "PADC_LAKE_SECRET_ACCESS_KEY=value-of-lake_owner_secret_access_key",
    }


def test_switch_copy_hides_keys(rollout: Rollout) -> None:
    """No key shows in argv or in the output of the recipe."""
    result = rollout.run("padc-lake-switch-copy", "dev")
    assert result.returncode == 0, result.stderr
    seen = (rollout.root / "log").read_text() + result.stdout + result.stderr
    assert "srdp.setup.padc_lake_switch" in seen
    for name in ("ducklake_reader", "lake_owner"):
        for key in ("access_key_id", "secret_access_key"):
            assert f"value-of-{name}_{key}" not in seen


@pytest.mark.parametrize("env", ["stage", "prod", "test"])
def test_switch_copy_refuses_other_env(rollout: Rollout, env: str) -> None:
    """Only dev has an old bucket."""
    result = rollout.run("padc-lake-switch-copy", env)
    assert result.returncode != 0
    assert env in result.stderr
    assert rollout.calls == []


@pytest.mark.parametrize("recipe", ["padc-up", "padc-down", "_padc-destroy", "padc-s3-key-check"])
def test_unknown_env_runs_nothing(rollout: Rollout, recipe: str) -> None:
    """An env outside dev, stage and prod stops before the first step."""
    result = rollout.run(recipe, "test")
    assert result.returncode != 0
    assert "unknown env" in result.stderr
    assert rollout.calls == []


OPENMETADATA_RECIPES = [("padc-openmetadata-setup", "setup"), ("padc-check-openmetadata", "check")]


@pytest.mark.parametrize(("recipe", "verb"), OPENMETADATA_RECIPES)
def test_openmetadata_recipe_runs_module(rollout: Rollout, recipe: str, verb: str) -> None:
    """The recipe runs its command with the kubeconfig of the environment."""
    kubeconfig = rollout.root / ".config" / "platform" / "kubeconfig-padc-stage.yaml"
    kubeconfig.touch()
    result = rollout.run(recipe)
    assert result.returncode == 0, result.stderr
    (line,) = [line for line in (rollout.root / "log").read_text().splitlines() if "padc_openmetadata" in line]
    assert f"srdp.setup.padc_openmetadata {verb} kubeconfig={kubeconfig} " in line


@pytest.mark.parametrize(("recipe", "verb"), OPENMETADATA_RECIPES)
def test_openmetadata_recipe_needs_kubeconfig(rollout: Rollout, recipe: str, verb: str) -> None:
    """Without a kubeconfig the recipe names the recipe that writes it and runs no command."""
    result = rollout.run(recipe)
    assert result.returncode != 0
    assert "just padc-use-kubeconfig stage" in result.stderr
    log = rollout.root / "log"
    assert not log.exists() or f"padc_openmetadata {verb}" not in log.read_text()


def test_nested_recipes_exist() -> None:
    """Every recipe that padc-up and padc-down call exists."""
    text = (REPO_ROOT / "Justfile").read_text()
    recipes = set(re.findall(r"^([a-z_][a-z0-9_-]*)(?: [^:=\n]*)?:(?!=)", text, re.MULTILINE))
    bodies = re.findall(r"^padc-(?:up|down) env:\n((?:\t.*\n|\n)+)", text, re.MULTILINE)
    assert len(bodies) == 2
    called = set(re.findall(r"^\s*(?:\w+=\$\()?just ([a-z_-]+)", "\n".join(bodies), re.MULTILINE))
    assert {"padc-apply", "_padc-destroy"} <= called
    assert called <= recipes
