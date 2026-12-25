"""Check the network trial (#274) OpenTofu roots and recipes offline, without credentials."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

# `tofu init` writes .terraform into a directory of the repo, so the tofu tests share one
# pytest-xdist worker (`--dist loadgroup` in CI).
pytestmark = pytest.mark.xdist_group("tofu")

REPO_ROOT = Path(__file__).resolve().parents[2]
NETPROEF_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "netproef"
ACCESS_DIR = NETPROEF_DIR / "access"
STATE_DIR = "$HOME/.config/platform"

PLAN_KEYS = {
    "OVH_PLAN_CLIENT_ID": "x",
    "OVH_PLAN_CLIENT_SECRET": "x",
    "PADC_PLAN_S3_ACCESS_KEY_ID": "x",
    "PADC_PLAN_S3_SECRET_ACCESS_KEY": "x",
}
# Logs each call and the override of each plan, and answers `show` with a fixed plan.
FAKE_TOFU = """#!/usr/bin/env bash
root="${1#-chdir=}"
echo "$*" >> "$FAKE_LOG/argv"
case "$2" in
  plan) { echo "--"; cat "$root/../../modules/network/zz_netproef_override.tf" 2>/dev/null || true; } >> "$FAKE_LOG/overrides"; echo hidden-value ;;
  show) cat "$FAKE_LOG/show.json" ;;
esac
"""
FAILING_TOFU = """#!/usr/bin/env bash
[ "$2" != plan ] || { echo "Error: denied" >&2; exit 1; }
"""
CLIENT_KEYS = {"NETPROEF_CLIENT_ID": "x", "NETPROEF_CLIENT_SECRET": "y"}
# Answers the token call, gives FAKE_BODY for the path FAKE_BUSY, and an empty list for every other path.
FAKE_CURL = """#!/usr/bin/env bash
url="${@: -1}"
case "$url" in
  */oauth2/token) cat > /dev/null; echo '{"access_token":"t"}' ;;
  *"$FAKE_BUSY") [ "$FAKE_BODY" != error ] || exit 22; echo "$FAKE_BODY" ;;
  *) echo '[]' ;;
esac
"""


def policy_block(name: str) -> str:
    """Return the text of one ovh_iam_policy resource in the access root."""
    text = (ACCESS_DIR / "main.tf").read_text()
    block = re.search(rf'resource "ovh_iam_policy" "{name}" \{{.*?\n\}}', text, re.DOTALL)
    assert block, name
    return block[0]


def policy_actions(name: str) -> set[str]:
    """Return the allow list of one ovh_iam_policy resource."""
    allow = re.search(r"allow\s*=\s*\[([^\]]*)\]", policy_block(name), re.DOTALL)
    assert allow, name
    return set(re.findall(r'"([^"]+)"', allow[1]))


def run_tofu(stack: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run tofu in a stack directory, or skip when tofu is not installed."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [tofu, f"-chdir={stack}", *args], capture_output=True, text=True, check=False
    )


def run_just(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a just command in the repo root, or skip when just is not installed."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [just, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False, env=env
    )


def write_secrets(home: Path, name: str, **values: str) -> None:
    """Write a KEY=value file in the config directory of a temporary home."""
    cfg = home / ".config" / "platform"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / name).write_text("".join(f"{key}={value}\n" for key, value in values.items()))


def fake_command(home: Path, name: str, script: str) -> str:
    """Write an executable to a temporary bin directory and return the PATH that finds it first."""
    fake_bin = home / "bin"
    fake_bin.mkdir(exist_ok=True)
    (fake_bin / name).write_text(script)
    (fake_bin / name).chmod(0o755)
    return f"{fake_bin}:{os.environ['PATH']}"


def test_access_root_has_no_vrack_right() -> None:
    """The access root holds one policy and no vRack action or vRack URN."""
    text = "".join(path.read_text() for path in ACCESS_DIR.glob("*.tf"))
    assert text.count('resource "ovh_iam_policy"') == 1
    assert "vrack" not in text.lower()


def test_apply_refuses_dev_project(tmp_path: Path) -> None:
    """netproef-apply exits 1 when the demo project ID equals the dev project ID."""
    write_secrets(tmp_path, "ovhcloud-dev.secrets", TF_VAR_service_name="same-project")
    write_secrets(tmp_path, "ovhcloud-netproef.secrets", TF_VAR_service_name="same-project")
    result = run_just("netproef-apply", "0", env={**os.environ, "HOME": str(tmp_path)})
    assert result.returncode == 1
    assert "refuse" in result.stderr


def test_access_destroy_removes_only_client(tmp_path: Path) -> None:
    """netproef-access-destroy removes the client lines, keeps the other lines and leaves no copy of the file."""
    write_secrets(tmp_path, "ovhcloud-dev.secrets", TF_VAR_service_name="dev-project")
    write_secrets(tmp_path, "ovhcloud-admin.secrets", OVH_CLIENT_ID="x")
    write_secrets(tmp_path, "ovhcloud-netproef.secrets", TF_VAR_service_name="demo-project", **CLIENT_KEYS)
    path = fake_command(tmp_path, "tofu", "#!/bin/sh\nexit 0\n")
    result = run_just("netproef-access-destroy", env={**os.environ, "HOME": str(tmp_path), "PATH": path})
    assert result.returncode == 0, result.stderr
    cfg = tmp_path / ".config" / "platform"
    assert (cfg / "ovhcloud-netproef.secrets").read_text() == "TF_VAR_service_name=demo-project\n"
    assert not list(cfg.glob("*.bak"))


def test_demo_project_policy_is_demo_only() -> None:
    """The project policy names the demo project URN and project actions only."""
    block = policy_block("demo_project")
    assert re.search(r"resources\s*=\s*\[local\.demo_project_urn\]", block)
    assert policy_actions("demo_project") == {"publicCloudProject:apiovh:*"}


def test_policies_bind_only_netproef_client() -> None:
    """Every policy binds only the trial OAuth2 client."""
    text = (ACCESS_DIR / "main.tf").read_text()
    identities = re.findall(r"identities\s*=\s*\[([^\]]*)\]", text)
    assert len(identities) == 1
    assert set(identities) == {"ovh_me_api_oauth2_client.netproef.identity"}


def test_netproef_state_is_private() -> None:
    """Both roots keep their state under ~/.config/platform, with umask 077."""
    for recipe, state in (
        ("netproef-access", "ovhcloud-netproef-access.tfstate"),
        ("_netproef-tofu", "ovhcloud-netproef.tfstate"),
    ):
        shown = run_just("--show", recipe).stdout
        assert "umask 077" in shown, recipe
        assert f'-backend-config="path={STATE_DIR}/{state}"' in shown or f"path=$cfg/{state}" in shown, recipe


def test_netproef_has_no_public_address() -> None:
    """No floating IP, no public interface and no public IP on the trial resources."""
    text = (NETPROEF_DIR / "main.tf").read_text()
    assert "auto_assign_public_ip" not in text
    assert "floating_ip" not in text


def test_probe_line_has_trial_fields() -> None:
    """The probe reports address, Postgres, TLS, Traefik and egress."""
    text = (NETPROEF_DIR / "cloud-init.yaml.tftpl").read_text()
    line = re.search(r'echo "NETPROEF ([^"]*)" > /dev/ttyS0', text)
    assert line
    assert re.findall(r"(\w+)=", line[1]) == ["ts", "addr", "pg", "pgtls", "traefik", "egress"]


def test_netproef_tofu_tests_pass() -> None:
    """Tofu test passes on the trial root and on its access root."""
    for stack, passed in ((NETPROEF_DIR, 6), (ACCESS_DIR, 1)):
        init = run_tofu(stack, "init", "-backend=false", "-input=false")
        assert init.returncode == 0, init.stderr
        result = run_tofu(stack, "test")
        assert result.returncode == 0, result.stdout + result.stderr
        assert re.search(rf"\b{passed} passed\b", result.stdout), result.stdout


def test_dev_plan_works_on_a_copy_only() -> None:
    """The recipe never applies, and every tofu call runs in the temporary copy."""
    recipe = run_just("--show", "netproef-dev-plan").stdout
    assert not re.search(r"\bapply\b", recipe)
    assert 'work=$(mktemp -d "${TMPDIR:-/tmp}/netproef.XXXXXX")' in recipe
    assert 'cp -r deploy/opentofu/ovhcloud/lakehouse "$work/lakehouse"' in recipe
    assert 'root="$work/lakehouse/envs/dev"' in recipe
    calls = re.findall(r"\btofu (\S+) (\S+)", recipe)
    assert {target for target, _ in calls} == {'-chdir="$root"'}
    assert {command for _, command in calls} == {"init", "plan", "show"}


def test_dev_plan_runs_four_variants(tmp_path: Path) -> None:
    """Base, pool, route and both each get a plan without a lock, and only actions are printed."""
    write_secrets(tmp_path, "ovhcloud-dev.secrets", **PLAN_KEYS)
    log, temp = tmp_path / "log", tmp_path / "temp"
    log.mkdir()
    temp.mkdir()
    subnet = "module.network.ovh_cloud_network_private_vrack_subnet.this"
    change = {"actions": ["delete", "create"], "replace_paths": [["cidr"]], "after": {"name": "hidden-value"}}
    changes = [
        {"address": subnet, "change": change},
        {"address": "module.network.ovh_cloud_gateway.this", "change": {"actions": ["no-op"]}},
        {"address": "module.cluster.ovh_cloud_project_kube.this", "change": change},
    ]
    (log / "show.json").write_text(json.dumps({"resource_changes": changes}))
    path = fake_command(tmp_path, "tofu", FAKE_TOFU)
    env = {**os.environ, "HOME": str(tmp_path), "PATH": path, "TMPDIR": str(temp), "FAKE_LOG": str(log)}

    result = run_just("netproef-dev-plan", env=env)

    assert result.returncode == 0, result.stderr
    line = f'{subnet} delete/create replace_paths=[["cidr"]]'
    assert result.stdout.splitlines() == ["== base", line, "== pool", line, "== route", line, "== both", line]
    argv = (log / "argv").read_text().splitlines()
    assert all(call.startswith(f"-chdir={temp}/") for call in argv)
    plans = [call for call in argv if " plan " in call]
    assert len(plans) == 4
    assert all("-lock=false" in call for call in plans)
    base, pool, route, both = (log / "overrides").read_text().split("--\n")[1:]
    pool_line = 'allocation_pools = [{ start = "10.10.0.2", end = "10.10.11.254" }]'
    route_line = 'host_routes = [{ destination = "10.10.16.0/20", next_hop = "10.10.15.1" }]'
    assert base == ""
    assert (pool_line in pool, route_line in pool) == (True, False)
    assert (pool_line in route, route_line in route) == (False, True)
    assert (pool_line in both, route_line in both) == (True, True)
    assert list(temp.iterdir()) == []


def test_dev_plan_stops_on_failed_plan(tmp_path: Path) -> None:
    """A failed plan gives a non-zero exit code, and the copy is removed."""
    write_secrets(tmp_path, "ovhcloud-dev.secrets", **PLAN_KEYS)
    temp = tmp_path / "temp"
    temp.mkdir()
    path = fake_command(tmp_path, "tofu", FAILING_TOFU)
    env = {**os.environ, "HOME": str(tmp_path), "PATH": path, "TMPDIR": str(temp)}
    result = run_just("netproef-dev-plan", env=env)
    assert result.returncode == 1
    assert "Error: denied" in result.stderr
    assert "==" not in result.stdout
    assert list(temp.iterdir()) == []


def run_netproef_empty(home: Path, busy: str, body: str) -> subprocess.CompletedProcess[str]:
    """Run netproef-empty against a fake API that answers one path with a body."""
    write_secrets(home, "ovhcloud-dev.secrets", TF_VAR_service_name="dev-project")
    write_secrets(home, "ovhcloud-netproef.secrets", TF_VAR_service_name="demo-project", **CLIENT_KEYS)
    path = fake_command(home, "curl", FAKE_CURL)
    env = {**os.environ, "HOME": str(home), "PATH": path, "FAKE_BUSY": busy, "FAKE_BODY": body}
    return run_just("netproef-empty", env=env)


@pytest.mark.parametrize(("busy", "body"), [("/none", "[]"), ("/user", '[{"description":"other"}]')])
def test_netproef_empty_passes(tmp_path: Path, busy: str, body: str) -> None:
    """A project without trial resources is empty, also with a user of someone else."""
    result = run_netproef_empty(tmp_path, busy, body)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "platform-demo is empty\n"


@pytest.mark.parametrize(
    ("busy", "body", "left"),
    [
        ("/user", '[{"description":"platform-netproef console reader"}]', "user platform-netproef console reader"),
        ("/instance", '[{"name":"platform-netproef-probe"}]', "instance platform-netproef-probe"),
        ("/network/private", '[{"name":"platform-netproef"}]', "network/private platform-netproef"),
        ("/gateway", '[{"name":"platform-netproef"}]', "region/RBX-A/gateway platform-netproef"),
        ("/loadbalancer", '[{"name":"other"}]', "region/RBX-A/loadbalancing/loadbalancer other"),
    ],
)
def test_netproef_empty_names_leftover(tmp_path: Path, busy: str, body: str, left: str) -> None:
    """A resource that is left gives exit code 1 and its name."""
    result = run_netproef_empty(tmp_path, busy, body)
    assert result.returncode == 1
    assert f"left in platform-demo:\n{left}\n" in result.stderr
    assert "is empty" not in result.stdout


@pytest.mark.parametrize("busy", ["/instance", "/user"])
@pytest.mark.parametrize("body", ["", "{}"])
def test_netproef_empty_needs_a_list(tmp_path: Path, busy: str, body: str) -> None:
    """A successful answer without a list never counts as an empty project."""
    result = run_netproef_empty(tmp_path, busy, body)
    assert result.returncode != 0
    assert "is empty" not in result.stdout


@pytest.mark.parametrize("busy", ["/instance", "/user"])
def test_netproef_empty_fails_on_api_error(tmp_path: Path, busy: str) -> None:
    """A failed API call gives a non-zero exit code and never reports an empty project."""
    result = run_netproef_empty(tmp_path, busy, "error")
    assert result.returncode != 0
    assert "is empty" not in result.stdout


def test_dev_read_only_reads() -> None:
    """The recipe sends only GET requests, with the plan client of dev."""
    recipe = run_just("--show", "netproef-dev-read").stdout
    assert set(re.findall(r"\bapi (\w+)", recipe)) == {"GET"}
    assert "OVH_PLAN_CLIENT_ID" in recipe
    assert "OVH_APPLY" not in recipe
