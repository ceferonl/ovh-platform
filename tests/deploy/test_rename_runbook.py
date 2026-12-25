"""Run the commands of the rename runbook in docs/06-deployment.md against a stub tofu (#356)."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from tests.deploy.test_pad_c import KEYED_SECRETS, REPO_ROOT, Sandbox

SECTION = "## Pad C: rename a cloud resource\n"
TARGET = "module.cluster.ovh_cloud_project_kube.this"
ROUTER = "module.mesh_router[0].ovh_cloud_instance.this"
CLOUD_INIT = "module.mesh_router[0].terraform_data.cloud_init"
REPLACE = ["delete", "create"]
# Every change of the router that its own check must refuse, next to a correct replace of the cloud_init.
BAD_ROUTER_CHANGES = [
    {ROUTER: ["delete"]},
    {ROUTER: ["create"]},
    {ROUTER: ["create", "delete"]},
    {ROUTER: REPLACE, TARGET: REPLACE},
    {ROUTER: REPLACE, TARGET: ["update"]},
    {"module.mesh_router[1].ovh_cloud_instance.this": REPLACE},
]


def section() -> str:
    """Return the text of the rename runbook."""
    text = (REPO_ROOT / "docs" / "06-deployment.md").read_text()
    return text.split(SECTION)[1].split("\n## ")[0]


def blocks(heading: str) -> tuple[str, str]:
    """Return the plan block and the apply block under a heading, with the placeholders filled in."""
    part = section().split(f"\n### {heading}\n")[1].split("\n### ")[0]
    plan, apply = re.findall(r"```bash\n(.*?)```", part, re.DOTALL)
    return tuple(b.replace("<env>", "dev").replace("<address>", TARGET) for b in (plan, apply))


def plan_json(changes: dict[str, list[str]]) -> str:
    """Return the JSON of a plan with these actions for each address."""
    return json.dumps({"resource_changes": [{"address": a, "change": {"actions": c}} for a, c in changes.items()]})


def run_block(sandbox: Sandbox, script: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run a block of the page in bash, with the real Justfile and the stub tofu."""
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS)
    path = f"{sandbox.root}{os.pathsep}{os.environ['PATH']}"
    full = {**os.environ, "HOME": str(sandbox.root), "PATH": path, "LOG": str(sandbox.root / "log"), **env}
    # Fixed argv: the script is a block of our own page.
    return subprocess.run(  # noqa: S603
        ["bash", "-c", script],  # noqa: S607
        cwd=sandbox.root,
        env=full,
        capture_output=True,
        text=True,
        check=False,
    )


def assert_refused(sandbox: Sandbox, heading: str, env: dict[str, str]) -> None:
    """Check that the plan block fails and drops its plan, and that the apply block alone applies nothing."""
    plan, apply = blocks(heading)
    result = run_block(sandbox, plan, env)
    assert result.returncode != 0, result.stdout
    (saved,) = {line.removeprefix("-out=") for line in sandbox.log if line.startswith("-out=")}
    assert not Path(saved).parent.exists()
    # The setup lines of the plan block without its check, as if the reader ignored the error.
    setup = plan.split('"${tf[@]}" plan')[0]
    run_block(sandbox, setup + apply, env)
    run_block(sandbox, plan + apply, env)
    assert not sandbox.calls("apply")


@pytest.mark.parametrize("heading", ["Each step", "Mesh router"])
def test_apply_block_repeats_the_check(heading: str) -> None:
    """The apply block holds the same jq program as the plan block."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    programs = [re.findall(r"jq -er '(.*?)'", block, re.DOTALL) for block in blocks(heading)]
    assert len(programs[0]) == 1
    assert programs[0] == programs[1]


def test_step_applies_an_update(padd_sandbox: Sandbox) -> None:
    """A plan with only an update passes the check, and the apply takes the saved plan."""
    env = {"PLAN_JSON": plan_json({TARGET: ["update"], "module.network.x.this": ["no-op"], "data.y.z": ["read"]})}
    plan, apply = blocks("Each step")
    checked = run_block(padd_sandbox, plan, env)
    assert checked.returncode == 0, checked.stderr
    assert f"{TARGET} update" in checked.stdout
    assert not padd_sandbox.calls("apply")
    result = run_block(padd_sandbox, plan + apply, env)
    assert result.returncode == 0, result.stderr
    assert len(padd_sandbox.calls("apply")) == 1
    assert f"-target={TARGET}" in padd_sandbox.log
    assert padd_sandbox.log[padd_sandbox.log.index("apply") + 2].endswith("/plan.tfplan")


@pytest.mark.parametrize("actions", [["delete"], REPLACE, ["create", "delete"], ["create"], ["forget"]])
def test_step_refuses_other_actions(padd_sandbox: Sandbox, actions: list[str]) -> None:
    """A delete, a replace, a create or a forget next to an update stops both blocks."""
    changes = {"module.network.x.this": ["update"], TARGET: actions}
    assert_refused(padd_sandbox, "Each step", {"PLAN_JSON": plan_json(changes)})


@pytest.mark.parametrize("heading", ["Each step", "Mesh router"])
@pytest.mark.parametrize("env", [{"TOFU_FAIL": "show"}, {"PLAN_JSON": "{}"}, {"PLAN_JSON": '{"resource_'}])
def test_unreadable_plan_is_refused(padd_sandbox: Sandbox, heading: str, env: dict[str, str]) -> None:
    """A plan that the check cannot read stops both blocks."""
    assert_refused(padd_sandbox, heading, env)


def test_router_step_applies_a_replace(padd_sandbox: Sandbox) -> None:
    """The router step passes a replace of the router and its cloud_init."""
    plan, apply = blocks("Mesh router")
    env = {"PLAN_JSON": plan_json({ROUTER: REPLACE, CLOUD_INIT: REPLACE, TARGET: ["no-op"]})}
    result = run_block(padd_sandbox, plan + apply, env)
    assert result.returncode == 0, result.stderr
    assert len(padd_sandbox.calls("apply")) == 1
    assert "-target=module.mesh_router" in padd_sandbox.log


@pytest.mark.parametrize("changes", BAD_ROUTER_CHANGES)
def test_router_step_refuses_the_rest(padd_sandbox: Sandbox, changes: dict[str, list[str]]) -> None:
    """The router step stops on every other action and every other address."""
    env = {"PLAN_JSON": plan_json({CLOUD_INIT: REPLACE, **changes})}
    assert_refused(padd_sandbox, "Mesh router", env)


def test_router_check_names_real_resources() -> None:
    """The two addresses of the router check are resources of the module, which has a count in the env roots."""
    ovhcloud = REPO_ROOT / "deploy/opentofu/ovhcloud/lakehouse"
    module = (ovhcloud / "modules/mesh-router/main.tf").read_text()
    for address in (ROUTER, CLOUD_INIT):
        kind, name = address.split(".")[2:]
        assert f'resource "{kind}" "{name}"' in module
    for env in ("dev", "stage", "prod"):
        text = (ovhcloud / "envs" / env / "mesh.tf").read_text()
        assert re.search(r'module "mesh_router" \{\n\s*count ', text), env


def test_runbook_names_existing_recipes() -> None:
    """Each recipe in the runbook exists, and the warning forbids each recipe that applies a full plan."""
    recipes = set(re.findall(r"^([\w-]+)(?: [^:=\n]*)?:(?!=)", (REPO_ROOT / "Justfile").read_text(), re.MULTILINE))
    assert set(re.findall(r"just ([\w-]+)", section())) <= recipes
    warning = section().split("\n### ")[0]
    for command in ("just padc-up", "just padc-apply", "just padd-apply", "just ops-lb-apply", "atlantis apply"):
        assert f"`{command}" in warning, command
