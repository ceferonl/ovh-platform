"""Tests for the recipes padc-up and padc-down, with a stub for just, uv and kubectl."""

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
# Recipes that another issue adds: padc-openmetadata-setup in #117.
PENDING_RECIPES = {"padc-openmetadata-setup"}
STUBS = {
    "just": 'echo "just $*" >> "$LOG"\n[ "$1" = "$FAIL_RECIPE" ] && exit 1\n'
    '[ "$1" = padc-hub-plan ] && echo "$HUB_PLAN"\n'
    '[ "$1" = _padc-tofu ] && [ "$4" = show ] && printf "%s" "$PLAN_JSON"\n'
    'if [ "$1 $4" = "_padc-tofu state" ]; then printf "%s\\n" "$STATE_LIST"; exit "${STATE_EXIT:-0}"; fi\nexit 0\n',
    "uv": 'echo "uv $* kubeconfig=$KUBECONFIG" >> "$LOG"\n',
    "kubectl": 'printf "%s" "$OPENMETADATA"\n',
}


@dataclass(frozen=True)
class Rollout:
    """A copy of the Justfile with a tmp HOME, where a nested just only logs its arguments."""

    root: Path
    just: str

    def run(self, recipe: str, env: str = "stage", **extra: str) -> subprocess.CompletedProcess[str]:
        """Run a recipe with the real just and the stubs on PATH."""
        # Fixed argv, no shell: every argument comes from this test module.
        return subprocess.run(  # noqa: S603
            [self.just, recipe, env],
            cwd=self.root,
            env={
                **os.environ,
                "HOME": str(self.root),
                "PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}",
                "LOG": str(self.root / "log"),
                "PLAN_JSON": json.dumps({"resource_changes": []}),
                "STATE_LIST": "module.cluster.ovh_cloud_project_kube.this",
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
        lines = [line for line in lines if not line.startswith("uv ") or "srdp.setup.padc_env" in line]
        return [re.sub(r"^uv .*srdp\.setup\.padc_env (\w+) .*$", r"module \1", line) for line in lines]


@pytest.fixture
def rollout(tmp_path: Path) -> Rollout:
    """Build the sandbox for stage without a mesh router."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    cfg = tmp_path / ".config" / "srdp-hhs"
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
    (rollout.root / ".config" / "srdp-hhs" / "ovhcloud-stage.secrets").write_text("TF_VAR_mesh_router=true\n")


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
        "just _ovhcloud-tofu pad-d stage PLAN state list",
        "just padc-use-kubeconfig stage",
        "module drain",
        "just _padc-destroy stage",
    ]


def test_down_uses_the_env_cluster_and_zone(rollout: Rollout) -> None:
    """The drain gets the kubeconfig, the zone and the DNS file of its own environment."""
    rollout.run("padc-down")
    (line,) = [line for line in (rollout.root / "log").read_text().splitlines() if "srdp.setup.padc_env" in line]
    cfg = rollout.root / ".config" / "srdp-hhs"
    assert f"kubeconfig={cfg}/kubeconfig-padc-stage.yaml" in line
    assert f"srdp.setup.padc_env drain stage stage.hhs.demo-platform.eu {cfg}/ovhcloud-padc-dns.secrets" in line


def test_destroy_fails_until_atlantis(rollout: Rollout) -> None:
    """The open step fails and says that the environment, with its public load balancer, still costs money."""
    result = rollout.run("_padc-destroy")
    assert result.returncode != 0
    assert "#237" in result.stderr
    assert "cost" in result.stderr
    assert "public load balancer" in result.stderr


TOFU = "just _padc-tofu stage APPLY"
PLAN_FILE = re.compile(r"/\S+\.tfplan")


def plan_calls(rollout: Rollout) -> list[str]:
    """Return the calls with the path of the saved plan replaced by <plan>."""
    return [PLAN_FILE.sub("<plan>", call) for call in rollout.calls]


def plan_with(*changes: tuple[str, list[str]]) -> str:
    """Return the JSON of a saved plan with these resource addresses and actions."""
    return json.dumps({"resource_changes": [{"address": a, "change": {"actions": acts}} for a, acts in changes]})


def test_apply_builds_cluster_first(rollout: Rollout) -> None:
    """The first pass builds the cluster, and the second pass applies the saved plan that it checked."""
    result = rollout.run("padc-apply")
    assert result.returncode == 0, result.stderr
    assert plan_calls(rollout) == [
        f"{TOFU} apply -input=false -auto-approve -target=module.cluster",
        f"{TOFU} state list",
        f"{TOFU} plan -input=false -out=<plan>",
        f"{TOFU} show -json <plan>",
        f"{TOFU} apply -input=false <plan>",
    ]


def test_apply_stops_on_failed_cluster(rollout: Rollout) -> None:
    """A failed first pass runs no full plan."""
    assert rollout.run("padc-apply", FAIL_RECIPE="_padc-tofu").returncode != 0
    assert plan_calls(rollout) == [f"{TOFU} apply -input=false -auto-approve -target=module.cluster"]


BUCKET = "module.storage.ovh_cloud_storage_object_bucket.ducklake"


@pytest.mark.parametrize("actions", [["create"], ["delete"], ["delete", "create"], ["create", "delete"]])
def test_apply_stops_on_storage_loss(rollout: Rollout, actions: list[str]) -> None:
    """A plan that makes, deletes or replaces storage from the state is never applied, and the error names #261."""
    state = f"module.cluster.ovh_cloud_project_kube.this\n{BUCKET}"
    result = rollout.run("padc-apply", PLAN_JSON=plan_with((BUCKET, actions)), STATE_LIST=state)
    assert result.returncode != 0
    assert plan_calls(rollout)[-1] == f"{TOFU} show -json <plan>"
    assert BUCKET in result.stderr
    assert "#261" in result.stderr


def test_apply_explains_tainted_storage(rollout: Rollout) -> None:
    """A half-made storage object stops the apply, and the error gives the recovery instead of a rerun."""
    change = {
        "address": BUCKET,
        "action_reason": "replace_because_tainted",
        "change": {"actions": ["delete", "create"]},
    }
    result = rollout.run("padc-apply", PLAN_JSON=json.dumps({"resource_changes": [change]}), STATE_LIST=BUCKET)
    assert result.returncode != 0
    assert plan_calls(rollout)[-1] == f"{TOFU} show -json <plan>"
    assert f"{BUCKET} (delete/create, tainted)" in result.stderr
    assert "docs/06-deployment.md" in result.stderr
    assert "Run just padc-apply stage again" not in result.stderr


def test_apply_creates_first_storage(rollout: Rollout) -> None:
    """A new environment has no storage in its state, so the plan that creates it is applied."""
    result = rollout.run("padc-apply", PLAN_JSON=plan_with((BUCKET, ["create"])))
    assert result.returncode == 0, result.stderr
    assert plan_calls(rollout)[-1] == f"{TOFU} apply -input=false <plan>"


def test_apply_matches_whole_address(rollout: Rollout) -> None:
    """A storage address that only starts with the address in the plan does not stop the first create."""
    result = rollout.run("padc-apply", PLAN_JSON=plan_with((BUCKET, ["create"])), STATE_LIST=f"{BUCKET}_old")
    assert result.returncode == 0, result.stderr
    assert plan_calls(rollout)[-1] == f"{TOFU} apply -input=false <plan>"


def test_apply_stops_on_unread_state(rollout: Rollout) -> None:
    """Without the state the recipe cannot tell a first create from a false one, so it makes no plan."""
    result = rollout.run("padc-apply", PLAN_JSON=plan_with((BUCKET, ["create"])), STATE_EXIT="1")
    assert result.returncode != 0
    assert plan_calls(rollout)[-1] == f"{TOFU} state list"


def test_apply_goes_on_without_storage_change(rollout: Rollout) -> None:
    """A storage resource without a change lets the plan apply, also when other resources change."""
    plan = plan_with(
        (BUCKET, ["no-op"]),
        ("module.public_lb.ovh_cloud_loadbalancer_pool_member.this", ["create"]),
    )
    result = rollout.run("padc-apply", PLAN_JSON=plan, STATE_LIST=BUCKET)
    assert result.returncode == 0, result.stderr
    assert plan_calls(rollout)[-1] == f"{TOFU} apply -input=false <plan>"


def test_apply_removes_saved_plan(rollout: Rollout) -> None:
    """The saved plan holds secret values, so the recipe removes it after the run."""
    rollout.run("padc-apply")
    (path,) = {m[0] for call in rollout.calls for m in [PLAN_FILE.search(call)] if m}
    assert not Path(path).exists()
    assert not Path(path).parent.exists()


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
    (rollout.root / ".config" / "srdp-hhs" / "ovhcloud-stage.secrets").write_text(secrets)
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


@pytest.mark.parametrize("recipe", ["padc-up", "padc-down", "_padc-destroy"])
def test_unknown_env_runs_nothing(rollout: Rollout, recipe: str) -> None:
    """An env outside dev, stage and prod stops before the first step."""
    result = rollout.run(recipe, "test")
    assert result.returncode != 0
    assert "unknown env" in result.stderr
    assert rollout.calls == []


def test_nested_recipes_exist() -> None:
    """Every recipe that padc-up and padc-down call exists, or belongs to a named issue."""
    text = (REPO_ROOT / "Justfile").read_text()
    recipes = set(re.findall(r"^([a-z_][a-z0-9_-]*)(?: [^:=\n]*)?:(?!=)", text, re.MULTILINE))
    bodies = re.findall(r"^padc-(?:up|down) env:\n((?:\t.*\n|\n)+)", text, re.MULTILINE)
    assert len(bodies) == 2
    called = set(re.findall(r"^\s*(?:\w+=\$\()?just ([a-z_-]+)", "\n".join(bodies), re.MULTILINE))
    assert {"padc-apply", "_padc-destroy"} <= called
    assert called - recipes <= PENDING_RECIPES
