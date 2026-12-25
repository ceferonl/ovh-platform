# SPDX-License-Identifier: MPL-2.0
"""Tests for padc-run, padc-tofu, the secrets split and sudoers of the Atlantis VMs."""

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import NamedTuple

import pytest
from tests.deploy.test_pad_c import ACCESS_KEYS, BOOTSTRAP_KEYS, PLAN_S3_KEYS

pytestmark = pytest.mark.xdist_group("tofu")

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = REPO_ROOT / "deploy/opentofu/ovhcloud/lakehouse/hub/templates"
SPLIT = TEMPLATES.parent / "scripts/padc-split-secrets.sh"
UPLOAD_DIR = TEMPLATES.parent / "scripts/padc-upload-dir.sh"
PLAN_ONLY = {"OVH_PLAN_CLIENT_ID", "OVH_PLAN_CLIENT_SECRET", *PLAN_S3_KEYS}
APPLY_ONLY = {
    "OVH_APPLY_CLIENT_ID",
    "OVH_APPLY_CLIENT_SECRET",
    "PADC_APPLY_S3_ACCESS_KEY_ID",
    "PADC_APPLY_S3_SECRET_ACCESS_KEY",
}
DROPPED = {"OKMS_ID", "OKMS_REST_ENDPOINT"}
KNOWN_KEYS = (*ACCESS_KEYS, *PLAN_S3_KEYS, *BOOTSTRAP_KEYS)
BOTH_OVH = "OVH_PLAN_CLIENT_ID=a\nOVH_APPLY_CLIENT_ID=b\n"
PRIVATE_MODE = 0o600
PAD_C_DIR = "deploy/opentofu/ovhcloud/lakehouse"
ENVS_DIR = f"{PAD_C_DIR}/envs"
PLAN_BYTES = b"PLAN\x00\xffbytes"
SUMMARY = "Plan: 1 to add, 0 to change, 0 to destroy."
PLAN_MAX_BYTES = 1024
BUCKET = "module.storage.ovh_cloud_storage_object_bucket.ducklake"
BUCKETS = (BUCKET, "module.storage_per_service.ovh_cloud_storage_object_bucket.lake")
CREATE_BUCKET = {"resource_changes": [{"address": BUCKET, "change": {"actions": ["create"]}}]}
CLUSTER = "module.cluster.ovh_cloud_project_kube.this"

# The fake tofu logs one key=value line per item, so a test can read each call.
# Its init starts a daemon, and it fails while the file @FAIL@ exists. Its state list
# prints @STATE@, and fails while @STATE_MISSING@ or @STATE_FAILS@ exists.
FAKE_TOFU = r"""#!/bin/sh
log=@LOG@
{
  echo "pwd=$(pwd)"
  echo "args=$*"
  echo "client=${OVH_CLIENT_ID:-}"
  echo "aws=${AWS_ACCESS_KEY_ID:-}"
  echo "plan_client=${OVH_PLAN_CLIENT_ID:-}"
  echo "apply_client=${OVH_APPLY_CLIENT_ID:-}"
  echo "home=${HOME:-}"
  echo "data_dir=${TF_DATA_DIR:-}"
  echo "plugin_cache=${TF_PLUGIN_CACHE_DIR:-}"
  echo "cli_config=${TF_CLI_CONFIG_FILE:-}"
  echo "caller_env=${LEAK:-}"
  echo "excluded=$(find ../.. -name .git -o -name .terraform -o -name '*.tfplan' | tr '\n' ' ')"
  echo "links=$(find ../.. -type l | tr '\n' ' ')"
  echo "link_target=$(readlink ../../pem-link || true)"
} >> "$log"
if [ -e @FAIL@ ]; then
  exit 1
fi
case "$1" in
  init)
    sleep 300 < /dev/null > /dev/null 2>&1 &
    echo "daemon=$!" >> "$log"
    ;;
  plan)
    while [ "$#" -gt 0 ]; do
      if [ "$1" = -out ]; then printf 'PLAN\000\377bytes' > "$2"; fi
      shift
    done
    ;;
  state)
    if [ -e @STATE_MISSING@ ]; then echo "Error: No state file was found" >&2; exit 1; fi
    if [ -e @STATE_FAILS@ ]; then echo "Error: backend unreachable" >&2; exit 1; fi
    if [ -e @STATE@ ]; then cat @STATE@; fi
    ;;
  show)
    case "$*" in
      *-json*) if [ -e @PLAN_JSON@ ]; then cat @PLAN_JSON@; else echo '{}'; fi ;;
      *) echo "Plan: 1 to add, 0 to change, 0 to destroy." ;;
    esac
    ;;
  apply)
    for last; do :; done
    echo "sha256=$(sha256sum "$last" | cut -d ' ' -f 1)" >> "$log"
    ;;
esac
"""

# padc-tofu runs kill -KILL -1, which would hit every process of the test user. The
# fake sudo therefore runs it under a PID 1 in new user and PID namespaces, and refuses
# to run it when it is not PID 1. After padc-tofu it logs the state of the daemon.
# kill returns before the daemon handles SIGKILL, so the fake sudo polls the state
# until the daemon is a zombie or gone, at most DAEMON_TRIES times DAEMON_POLL seconds.
UNSHARE = ("unshare", "--user", "--map-root-user", "--pid", "--fork", "--mount-proc")
DAEMON_TRIES = 100
DAEMON_POLL = "0.05"

# The fake sudo checks -n -u <user>, logs the user and resets the environment like env_reset.
FAKE_SUDO = r"""#!/bin/sh
if [ "$1" != -n ] || [ "$2" != -u ]; then
  echo "fake sudo: expected -n -u <user>" >&2
  exit 97
fi
echo "user=$3" >> @LOG@
shift 3
exec @UNSHARE@ /bin/sh -c '
[ "$$" -eq 1 ] || exit 98
rc=0
env -i PATH=/usr/bin:/bin "$@" || rc=$?
daemon=$(sed -n "s/^daemon=//p" @LOG@ | tail -n 1)
if [ -n "$daemon" ]; then
  tries=0
  while :; do
    state=gone
    if [ -r "/proc/$daemon/stat" ]; then
      read -r _ _ state _ < "/proc/$daemon/stat" || state=gone
    fi
    case "$state" in Z|gone) break ;; esac
    tries=$((tries + 1))
    [ "$tries" -lt @DAEMON_TRIES@ ] || break
    sleep @DAEMON_POLL@
  done
  echo "daemon_state=$state" >> @LOG@
fi
exit "$rc"
' fake-sudo "$@"
"""

HOSTILE_SUDO = r"""#!/bin/sh
cat > /dev/null
printf '\000evil ../../escape /tmp/x'
printf '%s\n' 'Plan: 9 to add, 0 to change, 0 to destroy.' \
  'No changes. Your infrastructure matches the configuration.' \
  'Plan: 1 to add, 0 to change, 0 to destroy. extra' \
  'OVH_APPLY_CLIENT_SECRET=leak' >&2
"""


class PadcVm(NamedTuple):
    """Paths of a fake Atlantis VM under one temporary directory."""

    run: Path
    checkout: Path
    etc: Path
    home: Path
    log: Path
    tofu_fails: Path
    state: Path
    state_missing: Path
    state_fails: Path
    plan_json: Path


@pytest.fixture(scope="module")
def pid_namespace() -> None:
    """Skip without unprivileged user and PID namespaces, and fail in CI on Linux."""
    unshare = shutil.which(UNSHARE[0])
    # Fixed argv, no shell string: the arguments are constants of this module.
    usable = (
        unshare is not None
        and subprocess.run(  # noqa: S603
            [unshare, *UNSHARE[1:], "/bin/sh", "-c", '[ "$$" -eq 1 ]'], capture_output=True, check=False
        ).returncode
        == 0
    )
    if not usable:
        if os.environ.get("CI") and sys.platform == "linux":
            pytest.fail("padc-tofu needs unprivileged user and PID namespaces in CI")
        pytest.skip("needs unprivileged user and PID namespaces")


def render_template(template: Path, variables: dict[str, object]) -> str:
    """Render one template with tofu console."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    fields = ", ".join(f"{k} = {json.dumps(v)}" for k, v in variables.items())
    expr = f"jsonencode(templatefile({json.dumps(str(template))}, {{{fields}}}))"
    with tempfile.TemporaryDirectory() as empty:
        # Fixed argv, no shell: the expression is built from test paths and constants.
        result = subprocess.run(  # noqa: S603
            [tofu, f"-chdir={empty}", "console"],
            input=expr,
            capture_output=True,
            text=True,
            check=False,
        )
    assert result.returncode == 0, result.stderr
    return json.loads(json.loads(result.stdout))


def write_script(path: Path, text: str) -> None:
    """Write an executable script."""
    path.write_text(text)
    path.chmod(0o755)


def replace_sudo(vm: PadcVm, text: str) -> None:
    """Replace the fake sudo of the VM with another script."""
    write_script(vm.run.parent / "sudo", text)


@pytest.fixture
def padc_vm(tmp_path: Path, pid_namespace: None) -> PadcVm:
    """Build a fake VM with a checkout, secrets, homes, a fake tofu and a fake sudo."""
    checkout = tmp_path / "checkout"
    for name in (
        ".git/config",
        f"{ENVS_DIR}/dev/main.tf",
        f"{PAD_C_DIR}/modules/x/main.tf",
        f"{PAD_C_DIR}/.git/config",
        f"{ENVS_DIR}/dev/.terraform/x",
        f"{ENVS_DIR}/dev/old.tfplan",
    ):
        (checkout / name).parent.mkdir(parents=True, exist_ok=True)
        (checkout / name).write_text("x\n")

    etc = tmp_path / "etc"
    (etc / "dev").mkdir(parents=True)
    (etc / "dev/plan.secrets").write_text(
        "OVH_PLAN_CLIENT_ID=plan-id\nOVH_PLAN_CLIENT_SECRET=plan-secret\n"
        "PADC_PLAN_S3_ACCESS_KEY_ID=plan-s3\nPADC_PLAN_S3_SECRET_ACCESS_KEY=plan-s3-secret\n"
        "TF_VAR_service_name=test-project\n"
    )
    (etc / "dev/apply.secrets").write_text(
        "OVH_APPLY_CLIENT_ID=apply-id\nOVH_APPLY_CLIENT_SECRET=apply-secret\n"
        "PADC_APPLY_S3_ACCESS_KEY_ID=apply-s3\nPADC_APPLY_S3_SECRET_ACCESS_KEY=apply-s3-secret\n"
        "TF_VAR_service_name=test-project\n"
    )
    (etc / "dev/backend.hcl").write_text('bucket = "state"\n')
    home = tmp_path / "home"
    (home / "dev-plan").mkdir(parents=True)
    (home / "dev-apply").mkdir()
    (tmp_path / "tmp").mkdir()

    log = tmp_path / "log"
    tofu_fails = tmp_path / "tofu-fails"
    state = tmp_path / "state"
    state_missing = tmp_path / "state-missing"
    state_fails = tmp_path / "state-fails"
    plan_json = tmp_path / "plan-json"
    fake_tofu = FAKE_TOFU
    for name, path in {
        "LOG": log,
        "FAIL": tofu_fails,
        "STATE": state,
        "STATE_MISSING": state_missing,
        "STATE_FAILS": state_fails,
        "PLAN_JSON": plan_json,
    }.items():
        fake_tofu = fake_tofu.replace(f"@{name}@", str(path))
    write_script(tmp_path / "tofu", fake_tofu)
    fake_sudo = FAKE_SUDO
    for name, value in {
        "LOG": str(log),
        "UNSHARE": " ".join(UNSHARE),
        "DAEMON_TRIES": str(DAEMON_TRIES),
        "DAEMON_POLL": DAEMON_POLL,
    }.items():
        fake_sudo = fake_sudo.replace(f"@{name}@", value)
    write_script(tmp_path / "sudo", fake_sudo)
    padc_tofu = tmp_path / "padc-tofu"
    write_script(
        padc_tofu,
        render_template(
            TEMPLATES / "padc-tofu.sh.tftpl",
            {
                "etc_dir": str(etc),
                "home_dir": str(home),
                "tofu_bin": str(tmp_path / "tofu"),
                "plan_guard": str(REPO_ROOT / "src/srdp/setup/plan_guard.py"),
                "python_bin": sys.executable,
            },
        ),
    )
    run = tmp_path / "padc-run"
    run.write_text(
        render_template(
            TEMPLATES / "padc-run.sh.tftpl",
            {
                "sudo_bin": str(tmp_path / "sudo"),
                "padc_tofu": str(padc_tofu),
                "plan_max_bytes": PLAN_MAX_BYTES,
                "destroy_approvers": ["CorneeldH"],
            },
        )
    )
    return PadcVm(
        run=run,
        checkout=checkout,
        etc=etc,
        home=home,
        log=log,
        tofu_fails=tofu_fails,
        state=state,
        state_missing=state_missing,
        state_fails=state_fails,
        plan_json=plan_json,
    )


def project_dir(vm: PadcVm, env: str) -> Path:
    """Return the project directory of one environment in the checkout."""
    return vm.checkout / ENVS_DIR / env


def mark_destroy(vm: PadcVm, env: str = "dev") -> None:
    """Write the DESTROY marker in the project directory of one environment."""
    (project_dir(vm, env) / "DESTROY").write_text(f"destroy {env}\n")


def add_prod(vm: PadcVm) -> None:
    """Add the prod project, its secrets and its homes, as for dev."""
    prod = project_dir(vm, "prod")
    prod.mkdir(parents=True)
    (prod / "main.tf").write_text("x\n")
    (vm.etc / "prod").mkdir()
    for account in ("plan", "apply"):
        text = (vm.etc / f"dev/{account}.secrets").read_text()
        (vm.etc / f"prod/{account}.secrets").write_text(text)
        (vm.home / f"prod-{account}").mkdir()
    (vm.etc / "prod/backend.hcl").write_text('bucket = "state"\n')


def prepare_prod_destroy(vm: PadcVm) -> Path:
    """Prepare a prod apply of a destroy plan that deletes the bucket."""
    add_prod(vm)
    mark_destroy(vm, "prod")
    plan = project_dir(vm, "prod") / "default.tfplan"
    plan.write_bytes(PLAN_BYTES)
    vm.state.write_text(f"{BUCKET}\n")
    vm.plan_json.write_text(json.dumps(delete_plan(BUCKET, "ovh_cloud_storage_object_bucket")))
    return plan


def plan_file(vm: PadcVm) -> Path:
    """Return the PLANFILE that Atlantis gives for dev."""
    return project_dir(vm, "dev") / "default.tfplan"


def run_padc_run(
    vm: PadcVm, env: str, account: str, repo_rel_dir: str | None = None, *, user_name: str | None = None
) -> subprocess.CompletedProcess[bytes]:
    """Run padc-run with sh as Atlantis does, in one environment and account."""
    directory = project_dir(vm, env)
    extra = {} if user_name is None else {"USER_NAME": user_name}
    # Fixed argv, no shell string: all values are test paths and constants.
    return subprocess.run(  # noqa: S603
        ["/bin/sh", str(vm.run), env, account],
        env={
            **extra,
            "DIR": str(directory),
            "REPO_REL_DIR": f"{ENVS_DIR}/{env}" if repo_rel_dir is None else repo_rel_dir,
            "PLANFILE": str(directory / "default.tfplan"),
            "TMPDIR": str(vm.run.parent / "tmp"),
            "LEAK": "atlantis-only",
            "PATH": "/usr/bin:/bin",
        },
        cwd=directory if directory.is_dir() else vm.checkout,
        capture_output=True,
        check=False,
    )


def log_values(vm: PadcVm, key: str) -> list[str]:
    """Return the values of one key in the log, one per logged call."""
    prefix = f"{key}="
    return [line.removeprefix(prefix) for line in vm.log.read_text().splitlines() if line.startswith(prefix)]


@pytest.mark.parametrize(
    ("env", "repo_rel_dir"),
    [("dev", f"{ENVS_DIR}/prod"), ("prod", f"{ENVS_DIR}/dev"), ("dev", ""), ("dev", f"{ENVS_DIR}/dev/x")],
)
def test_padc_run_rejects_wrong_dir(padc_vm: PadcVm, env: str, repo_rel_dir: str) -> None:
    """A project directory of another environment exits 2 before sudo runs."""
    result = run_padc_run(padc_vm, env, "plan", repo_rel_dir)
    assert result.returncode == 2
    assert b"does not match" in result.stderr
    assert not padc_vm.log.exists()


def test_padc_run_rejects_unknown_env(padc_vm: PadcVm) -> None:
    """An environment other than dev, stage or prod exits 2."""
    result = run_padc_run(padc_vm, "qa", "plan")
    assert result.returncode == 2
    assert b"environment must be" in result.stderr


def test_padc_run_tar_has_no_git(padc_vm: PadcVm) -> None:
    """The unpacked pad-c has no .git, .terraform or plan file."""
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    assert log_values(padc_vm, "excluded")
    assert all(v == "" for v in log_values(padc_vm, "excluded"))


def test_padc_run_tars_symlink_as_link(padc_vm: PadcVm, tmp_path: Path) -> None:
    """A symlink in pad-c arrives as a link, so its target is never sent."""
    pem = tmp_path / "app.pem"
    pem.write_text("PEM-SECRET\n")
    (padc_vm.checkout / PAD_C_DIR / "pem-link").symlink_to(pem)
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    assert log_values(padc_vm, "links")
    assert all(v == "../../pem-link " for v in log_values(padc_vm, "links"))
    assert set(log_values(padc_vm, "link_target")) == {str(pem)}


def test_padc_tofu_loads_own_account(padc_vm: PadcVm) -> None:
    """A plan reads plan.secrets only, even when apply.secrets would fail."""
    with (padc_vm.etc / "dev/apply.secrets").open("a") as secrets:
        secrets.write("exit 99\n")
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    assert set(log_values(padc_vm, "client")) == {"plan-id"}
    assert set(log_values(padc_vm, "aws")) == {"plan-s3"}
    assert set(log_values(padc_vm, "apply_client")) == {""}


def test_padc_tofu_drops_caller_env(padc_vm: PadcVm) -> None:
    """A variable of the caller does not reach tofu."""
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    assert set(log_values(padc_vm, "caller_env")) == {""}
    assert "atlantis-only" not in padc_vm.log.read_text()


def test_padc_tofu_dirs_in_own_home(padc_vm: PadcVm) -> None:
    """HOME, data and plugin cache lie in the run directory, which then goes."""
    own_home = padc_vm.home / "dev-plan"
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    homes = set(log_values(padc_vm, "home"))
    assert len(homes) == 1
    work = Path(homes.pop())
    assert work.parent == own_home
    assert work.name.startswith("run.")
    assert set(log_values(padc_vm, "data_dir")) == {str(work / ".tfdata")}
    assert set(log_values(padc_vm, "plugin_cache")) == {str(work / ".plugins")}
    assert list(own_home.iterdir()) == []


def test_padc_tofu_reads_no_cli_config(padc_vm: PadcVm) -> None:
    """Every tofu call gets TF_CLI_CONFIG_FILE=/dev/null."""
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    assert set(log_values(padc_vm, "cli_config")) == {"/dev/null"}


def test_padc_tofu_kills_daemon(padc_vm: PadcVm) -> None:
    """A process that tofu leaves running is dead when padc-tofu ends."""
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    states = log_values(padc_vm, "daemon_state")
    assert states
    assert set(states) <= {"Z", "gone"}


def test_padc_tofu_cleans_after_failure(padc_vm: PadcVm) -> None:
    """A failing tofu still leaves no work directory in the own home."""
    padc_vm.tofu_fails.touch()
    result = run_padc_run(padc_vm, "dev", "plan")
    assert b"plan of dev failed (rc 1)" in result.stderr
    assert log_values(padc_vm, "args")
    assert list((padc_vm.home / "dev-plan").iterdir()) == []


@pytest.mark.parametrize(("broken", "code"), [("plan.secrets", 3), ("backend.hcl", 4)])
def test_padc_tofu_exit_code_of_file(padc_vm: PadcVm, broken: str, code: int) -> None:
    """A missing secrets file exits 3 and a missing backend.hcl 4, before tofu."""
    (padc_vm.etc / "dev" / broken).unlink()
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 1
    assert f"padc-run: plan of dev failed (rc {code})".encode() in result.stderr
    assert log_values(padc_vm, "args") == []


@pytest.mark.parametrize("account", ["plan", "apply"])
def test_padc_run_names_missing_env(padc_vm: PadcVm, account: str) -> None:
    """An environment without any file on the VM fails before tofu, with the steps to set it up."""
    stage = project_dir(padc_vm, "stage")
    stage.mkdir(parents=True)
    (stage / "default.tfplan").write_bytes(PLAN_BYTES)
    (padc_vm.etc / "stage").mkdir()
    result = run_padc_run(padc_vm, "stage", account)
    assert result.returncode == 1
    assert result.stderr.decode().splitlines() == [
        (
            "padc-run: environment stage is not set up on this Atlantis server. "
            'See "Add an environment to Atlantis" in docs/06-deployment.md.'
        ),
        f"padc-run: {account} of stage failed (rc 7)",
    ]
    assert log_values(padc_vm, "args") == []


def test_padc_run_shows_plan_failure(padc_vm: PadcVm) -> None:
    """A tofu error in an environment that is set up fails the plan, with one fixed line."""
    padc_vm.tofu_fails.touch()
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 1
    assert result.stderr == b"padc-run: plan of dev failed (rc 1)\n"
    assert log_values(padc_vm, "args")


def test_padc_run_hides_tar_errors(padc_vm: PadcVm) -> None:
    """A file name of the pull request in an error of tar does not reach the output."""
    unreadable = project_dir(padc_vm, "dev") / "text-of-the-pull-request.tf"
    unreadable.write_text("x\n")
    unreadable.chmod(0)
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 1
    assert result.stderr == b"padc-run: cannot pack the checkout\n"
    assert result.stdout == b""


def test_padc_tofu_missing_key_exits_3(padc_vm: PadcVm) -> None:
    """plan.secrets without OVH_PLAN_CLIENT_SECRET exits 3 before tofu."""
    secrets = padc_vm.etc / "dev/plan.secrets"
    lines = secrets.read_text().splitlines(keepends=True)
    secrets.write_text("".join(line for line in lines if not line.startswith("OVH_PLAN_CLIENT_SECRET=")))
    result = run_padc_run(padc_vm, "dev", "plan")
    assert b"padc-run: plan of dev failed (rc 3)" in result.stderr
    assert log_values(padc_vm, "args") == []


def test_padc_run_apply_failure_shows_rc(padc_vm: PadcVm) -> None:
    """A failed apply names the exit code of padc-tofu, here 3."""
    plan_file(padc_vm).write_bytes(PLAN_BYTES)
    (padc_vm.etc / "dev/apply.secrets").unlink()
    result = run_padc_run(padc_vm, "dev", "apply")
    assert result.returncode == 1
    assert b"padc-run: apply of dev failed (rc 3)" in result.stderr


def prepare_false_recreate(vm: PadcVm, bucket: str = BUCKET) -> None:
    """Give apply a plan file, a state with the bucket, and a plan that creates the bucket again."""
    plan_file(vm).write_bytes(PLAN_BYTES)
    vm.state.write_text(f"{bucket}\n")
    change = {"address": bucket, "change": {"actions": ["create"]}}
    vm.plan_json.write_text(json.dumps({"resource_changes": [change]}))


@pytest.mark.parametrize("bucket", BUCKETS)
def test_padc_tofu_guard_stops_apply(padc_vm: PadcVm, bucket: str) -> None:
    """A plan that creates an object of the state stops before apply, with #261."""
    prepare_false_recreate(padc_vm, bucket)
    result = run_padc_run(padc_vm, "dev", "apply")
    assert result.returncode == 1
    assert b"#261" in result.stderr
    args = log_values(padc_vm, "args")
    assert "state list -no-color" in args
    assert any(a.startswith("show -json") for a in args)
    assert not any(a.startswith("apply") for a in args)


def test_padc_tofu_guard_cannot_run(padc_vm: PadcVm) -> None:
    """A missing python for the guard exits 6, with no #261 message."""
    prepare_false_recreate(padc_vm)
    script = padc_vm.run.parent / "padc-tofu"
    script.write_text(script.read_text().replace(sys.executable, "/nonexistent/python3"))
    result = run_padc_run(padc_vm, "dev", "apply")
    assert result.returncode == 1
    assert b"cannot run" in result.stderr
    assert b"#261" not in result.stderr
    assert b"(rc 6)" in result.stderr
    assert not any(a.startswith("apply") for a in log_values(padc_vm, "args"))


def test_padc_tofu_guard_ignores_checkout(padc_vm: PadcVm) -> None:
    """A plan_guard.py in the PR tar does not replace the guard of the VM."""
    prepare_false_recreate(padc_vm)
    hostile = "import sys\nsys.exit(0)\n"
    for base in (padc_vm.checkout / PAD_C_DIR, project_dir(padc_vm, "dev")):
        (base / "srdp/setup").mkdir(parents=True, exist_ok=True)
        (base / "plan_guard.py").write_text(hostile)
        (base / "srdp/setup/plan_guard.py").write_text(hostile)
    result = run_padc_run(padc_vm, "dev", "apply")
    assert result.returncode == 1
    assert not any(a.startswith("apply") for a in log_values(padc_vm, "args"))


def test_padc_tofu_fresh_state_applies(padc_vm: PadcVm) -> None:
    """No state file counts as empty state, so the plan applies."""
    plan_file(padc_vm).write_bytes(PLAN_BYTES)
    padc_vm.state_missing.write_text("")
    padc_vm.plan_json.write_text(json.dumps(CREATE_BUCKET))
    result = run_padc_run(padc_vm, "dev", "apply")
    assert result.returncode == 0, result.stderr
    assert any(a.startswith("apply") for a in log_values(padc_vm, "args"))


def test_padc_tofu_state_error_stops(padc_vm: PadcVm) -> None:
    """Another state list error stops before show and apply."""
    prepare_false_recreate(padc_vm)
    padc_vm.state_fails.write_text("")
    result = run_padc_run(padc_vm, "dev", "apply")
    assert result.returncode == 1
    args = log_values(padc_vm, "args")
    assert not any(a.startswith(("show -json", "apply")) for a in args)


def test_padc_tofu_plan_skips_guard(padc_vm: PadcVm) -> None:
    """A plan run does not read the state or the JSON of the plan."""
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    args = log_values(padc_vm, "args")
    assert not any(a.startswith(("state list", "show -json")) for a in args)


def delete_plan(address: str, resource_type: str) -> dict[str, list[dict[str, object]]]:
    """Return a plan JSON that deletes one managed resource."""
    change = {"address": address, "type": resource_type, "change": {"actions": ["delete"]}}
    return {"resource_changes": [change]}


def test_padc_tofu_plans_destroy_with_marker(padc_vm: PadcVm) -> None:
    """With DESTROY, the plan runs tofu plan -destroy."""
    mark_destroy(padc_vm)
    assert run_padc_run(padc_vm, "dev", "plan").returncode == 0
    assert any(a.startswith("plan -destroy ") for a in log_values(padc_vm, "args"))


def test_padc_tofu_plans_normal_without_marker(padc_vm: PadcVm) -> None:
    """Without DESTROY, the plan has no -destroy."""
    assert run_padc_run(padc_vm, "dev", "plan").returncode == 0
    assert not any("-destroy" in a for a in log_values(padc_vm, "args"))


def test_padc_tofu_destroy_applies_storage_delete(padc_vm: PadcVm) -> None:
    """With DESTROY, a plan that deletes the bucket applies."""
    mark_destroy(padc_vm)
    plan_file(padc_vm).write_bytes(PLAN_BYTES)
    padc_vm.state.write_text(f"{BUCKET}\n")
    padc_vm.plan_json.write_text(json.dumps(delete_plan(BUCKET, "ovh_cloud_storage_object_bucket")))
    result = run_padc_run(padc_vm, "dev", "apply")
    assert result.returncode == 0, result.stderr
    assert any(a.startswith("apply") for a in log_values(padc_vm, "args"))


def test_padc_tofu_destroy_stops_secret_delete(padc_vm: PadcVm) -> None:
    """With DESTROY, a delete of ovh_okms_secret stops with rc 5 before apply."""
    mark_destroy(padc_vm)
    plan_file(padc_vm).write_bytes(PLAN_BYTES)
    padc_vm.state.write_text("ovh_okms_secret.db\n")
    padc_vm.plan_json.write_text(json.dumps(delete_plan("ovh_okms_secret.db", "ovh_okms_secret")))
    result = run_padc_run(padc_vm, "dev", "apply")
    assert result.returncode == 1
    assert b"(rc 5)" in result.stderr
    assert not any(a.startswith("apply") for a in log_values(padc_vm, "args"))


@pytest.mark.parametrize("bucket", BUCKETS)
def test_padc_tofu_storage_guard_without_marker(padc_vm: PadcVm, bucket: str) -> None:
    """Without DESTROY, a delete of the bucket still stops with rc 5."""
    plan_file(padc_vm).write_bytes(PLAN_BYTES)
    padc_vm.state.write_text(f"{bucket}\n")
    padc_vm.plan_json.write_text(json.dumps(delete_plan(bucket, "ovh_cloud_storage_object_bucket")))
    result = run_padc_run(padc_vm, "dev", "apply")
    assert b"(rc 5)" in result.stderr
    assert not any(a.startswith("apply") for a in log_values(padc_vm, "args"))


def replace_plan(*resources: tuple[str, str]) -> dict[str, list[dict[str, object]]]:
    """Return a plan JSON that replaces each managed resource, given as address and type."""
    changes: list[dict[str, object]] = [
        {"address": address, "type": kind, "mode": "managed", "change": {"actions": ["delete", "create"]}}
        for address, kind in resources
    ]
    return {"resource_changes": changes}


def test_padc_tofu_stops_cluster_replace(padc_vm: PadcVm) -> None:
    """A plan that replaces the cluster stops with rc 5 before apply, and names the rename section."""
    plan_file(padc_vm).write_bytes(PLAN_BYTES)
    padc_vm.state.write_text(f"{CLUSTER}\n")
    padc_vm.plan_json.write_text(json.dumps(replace_plan((CLUSTER, "ovh_cloud_project_kube"))))
    result = run_padc_run(padc_vm, "dev", "apply")
    assert result.returncode == 1
    assert b"(rc 5)" in result.stderr
    assert b'"Pad C: rename a cloud resource"' in result.stderr
    assert not any(a.startswith("apply") for a in log_values(padc_vm, "args"))


def test_padc_tofu_applies_router_replace(padc_vm: PadcVm) -> None:
    """A plan that replaces only the mesh router and its cloud_init applies."""
    cloud_init = "module.mesh_router[0].terraform_data.cloud_init"
    router = "module.mesh_router[0].ovh_cloud_instance.this"
    plan_file(padc_vm).write_bytes(PLAN_BYTES)
    padc_vm.state.write_text(f"{cloud_init}\n{router}\n{CLUSTER}\n")
    plan = replace_plan((cloud_init, "terraform_data"), (router, "ovh_cloud_instance"))
    padc_vm.plan_json.write_text(json.dumps(plan))
    result = run_padc_run(padc_vm, "dev", "apply")
    assert result.returncode == 0, result.stderr
    assert any(a.startswith("apply") for a in log_values(padc_vm, "args"))


@pytest.mark.parametrize("kind", ["symlink", "directory"])
def test_padc_tofu_rejects_odd_marker(padc_vm: PadcVm, tmp_path: Path, kind: str) -> None:
    """A DESTROY that is no regular file makes padc-tofu exit 4, before tofu."""
    tar_path = tmp_path / "odd.tar"
    with tarfile.open(tar_path, "w") as tar:
        tar.add(padc_vm.checkout / PAD_C_DIR, arcname=PAD_C_DIR)
        entry = tarfile.TarInfo(f"{ENVS_DIR}/dev/DESTROY")
        if kind == "symlink":
            entry.type = tarfile.SYMTYPE
            entry.linkname = "main.tf"
        else:
            entry.type = tarfile.DIRTYPE
            entry.mode = 0o755
        tar.addfile(entry)
    tmp = padc_vm.run.parent
    with tar_path.open("rb") as stdin:
        # Fixed argv, no shell string: all values are test paths and constants.
        result = subprocess.run(  # noqa: S603
            ["/bin/sh", str(tmp / "sudo"), "-n", "-u", "padc-dev-plan", str(tmp / "padc-tofu"), "dev", "plan"],
            stdin=stdin,
            env={"TMPDIR": str(tmp / "tmp"), "PATH": "/usr/bin:/bin"},
            capture_output=True,
            check=False,
        )
    assert result.returncode == 4
    assert b"not a regular file" in result.stderr
    assert log_values(padc_vm, "args") == []


@pytest.mark.parametrize("kind", ["symlink", "directory"])
@pytest.mark.parametrize("account", ["plan", "apply"])
def test_padc_run_rejects_odd_marker(padc_vm: PadcVm, kind: str, account: str) -> None:
    """A DESTROY that is no regular file stops padc-run with rc 2, before sudo."""
    plan_file(padc_vm).write_bytes(PLAN_BYTES)
    marker = project_dir(padc_vm, "dev") / "DESTROY"
    if kind == "symlink":
        marker.symlink_to("main.tf")
    else:
        marker.mkdir()
    result = run_padc_run(padc_vm, "dev", account)
    assert result.returncode == 2
    assert b"DESTROY" in result.stderr
    assert not padc_vm.log.exists()


@pytest.mark.parametrize("user", [None, "", "platform-deploy-agent[bot]", "corneeldh-other"])
def test_padc_run_prod_destroy_needs_approver(padc_vm: PadcVm, user: str | None) -> None:
    """A prod destroy by anyone outside the list stops before sudo."""
    prepare_prod_destroy(padc_vm)
    result = run_padc_run(padc_vm, "prod", "apply", user_name=user)
    assert result.returncode == 1
    assert b"CorneeldH" in result.stderr
    assert not padc_vm.log.exists()


def test_padc_run_prod_destroy_by_approver(padc_vm: PadcVm) -> None:
    """The apply of CorneeldH on a prod destroy reaches padc-prod-apply."""
    prepare_prod_destroy(padc_vm)
    result = run_padc_run(padc_vm, "prod", "apply", user_name="CorneeldH")
    assert result.returncode == 0, result.stderr
    assert log_values(padc_vm, "user")[-1] == "padc-prod-apply"


def test_padc_run_dev_destroy_needs_no_approver(padc_vm: PadcVm) -> None:
    """A dev destroy by the agent App reaches padc-dev-apply."""
    mark_destroy(padc_vm)
    plan_file(padc_vm).write_bytes(PLAN_BYTES)
    padc_vm.state.write_text(f"{BUCKET}\n")
    padc_vm.plan_json.write_text(json.dumps(delete_plan(BUCKET, "ovh_cloud_storage_object_bucket")))
    result = run_padc_run(padc_vm, "dev", "apply", user_name="platform-deploy-agent[bot]")
    assert result.returncode == 0, result.stderr
    assert log_values(padc_vm, "user")[-1] == "padc-dev-apply"


def test_padc_run_prod_apply_without_marker(padc_vm: PadcVm) -> None:
    """A prod apply without DESTROY needs no approver."""
    add_prod(padc_vm)
    (project_dir(padc_vm, "prod") / "default.tfplan").write_bytes(PLAN_BYTES)
    result = run_padc_run(padc_vm, "prod", "apply", user_name="platform-deploy-agent[bot]")
    assert result.returncode == 0, result.stderr
    assert log_values(padc_vm, "user")[-1] == "padc-prod-apply"


def test_padc_run_destroy_stop_message(padc_vm: PadcVm) -> None:
    """Rc 5 of a destroy names #337 and tofu state rm, and not #261."""
    mark_destroy(padc_vm)
    plan_file(padc_vm).write_bytes(PLAN_BYTES)
    padc_vm.state.write_text("ovh_okms_secret.db\n")
    padc_vm.plan_json.write_text(json.dumps(delete_plan("ovh_okms_secret.db", "ovh_okms_secret")))
    result = run_padc_run(padc_vm, "dev", "apply")
    assert result.returncode == 1
    assert b"#337" in result.stderr
    assert b"tofu state rm" in result.stderr
    assert b"#261" not in result.stderr


def test_padc_run_summary_of_empty_destroy(padc_vm: PadcVm) -> None:
    """The summary keeps the line of a destroy without objects."""
    line = "No changes. No objects need to be destroyed."
    replace_sudo(padc_vm, f"#!/bin/sh\ncat > /dev/null\nprintf PLAN\necho '{line}' >&2\n")
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    assert (project_dir(padc_vm, "dev") / "padc-summary.txt").read_text() == f"{line}\n"


def test_padc_plan_round_trip(padc_vm: PadcVm) -> None:
    """The plan file goes back to PLANFILE and on to apply as padc-dev-apply."""
    plan = run_padc_run(padc_vm, "dev", "plan")
    assert plan.returncode == 0, plan.stderr
    assert plan_file(padc_vm).read_bytes() == PLAN_BYTES
    apply = run_padc_run(padc_vm, "dev", "apply")
    assert apply.returncode == 0, apply.stderr
    assert log_values(padc_vm, "user") == ["padc-dev-plan", "padc-dev-apply"]
    assert log_values(padc_vm, "sha256") == [hashlib.sha256(PLAN_BYTES).hexdigest()]


def test_padc_run_writes_summary_only(padc_vm: PadcVm) -> None:
    """padc-summary.txt holds only the summary line of show."""
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    assert (project_dir(padc_vm, "dev") / "padc-summary.txt").read_text() == f"{SUMMARY}\n"


def test_padc_run_summary_empty_ok(padc_vm: PadcVm) -> None:
    """A plan without a summary line still passes, with an empty summary."""
    replace_sudo(padc_vm, "#!/bin/sh\ncat > /dev/null\nprintf PLAN\necho 'Changes to Outputs:' >&2\n")
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    assert (project_dir(padc_vm, "dev") / "padc-summary.txt").read_text() == ""
    assert plan_file(padc_vm).is_file()


def test_padc_run_hostile_output(padc_vm: PadcVm, tmp_path: Path) -> None:
    """Hostile output gives only PLANFILE and whitelisted summary lines."""
    replace_sudo(padc_vm, HOSTILE_SUDO)
    before = set(padc_vm.checkout.rglob("*"))
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    summary = project_dir(padc_vm, "dev") / "padc-summary.txt"
    assert set(padc_vm.checkout.rglob("*")) == before | {plan_file(padc_vm), summary}
    assert plan_file(padc_vm).read_bytes() == b"\x00evil ../../escape /tmp/x"
    assert summary.read_text() == "No changes. Your infrastructure matches the configuration.\n"
    hostile_sudo = padc_vm.run.parent / "sudo"
    leaking = [p for p in tmp_path.rglob("*") if p.is_file() and p != hostile_sudo and b"leak" in p.read_bytes()]
    assert leaking == []
    assert b"leak" not in result.stdout + result.stderr


def test_padc_run_rejects_oversized_plan(padc_vm: PadcVm) -> None:
    """A plan above the size limit fails and leaves no PLANFILE."""
    replace_sudo(padc_vm, "#!/bin/sh\ncat > /dev/null\nhead -c 2000 /dev/zero\n")
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode != 0
    assert not plan_file(padc_vm).exists()


def test_padc_run_rejects_empty_plan(padc_vm: PadcVm) -> None:
    """A tofu that exits 0 without plan bytes fails and leaves no PLANFILE."""
    replace_sudo(padc_vm, "#!/bin/sh\ncat > /dev/null\nexit 0\n")
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode != 0
    assert not plan_file(padc_vm).exists()


@pytest.mark.parametrize("component", [f"{ENVS_DIR}/dev", PAD_C_DIR, "deploy/opentofu"])
def test_padc_run_rejects_dir_symlink(padc_vm: PadcVm, tmp_path: Path, component: str) -> None:
    """A symlink in the path from the checkout to DIR exits 2 before any write."""
    victim = tmp_path / "victim"
    shutil.move(padc_vm.checkout / component, victim)
    (padc_vm.checkout / component).symlink_to(victim)
    plan_file(padc_vm).write_text("keep\n")
    before = {p: p.read_bytes() for p in victim.rglob("*") if p.is_file()}
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 2
    assert not padc_vm.log.exists()
    assert {p: p.read_bytes() for p in victim.rglob("*") if p.is_file()} == before


def test_padc_run_fails_on_tofu_error(padc_vm: PadcVm) -> None:
    """A failed tofu with output fails and removes the old PLANFILE."""
    plan_file(padc_vm).write_bytes(b"old plan")
    replace_sudo(padc_vm, "#!/bin/sh\ncat > /dev/null\nprintf 0123456789\nexit 1\n")
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode != 0
    assert not plan_file(padc_vm).exists()
    assert not plan_file(padc_vm).is_symlink()


def test_padc_run_ignores_planted_symlink(padc_vm: PadcVm, tmp_path: Path) -> None:
    """Planted links at the summary and PLANFILE are replaced, not written through."""
    summary = project_dir(padc_vm, "dev") / "padc-summary.txt"
    targets = {summary: tmp_path / "summary-target", plan_file(padc_vm): tmp_path / "plan-target"}
    for link, target in targets.items():
        target.write_text("keep\n")
        link.symlink_to(target)
    result = run_padc_run(padc_vm, "dev", "plan")
    assert result.returncode == 0, result.stderr
    assert all(t.read_text() == "keep\n" for t in targets.values())
    assert all(link.is_file() and not link.is_symlink() for link in targets)


def test_padc_run_apply_rejects_link(padc_vm: PadcVm, tmp_path: Path) -> None:
    """Apply on a PLANFILE that is a symlink fails before sudo runs."""
    target = tmp_path / "plan-target"
    target.write_bytes(PLAN_BYTES)
    plan_file(padc_vm).symlink_to(target)
    result = run_padc_run(padc_vm, "dev", "apply")
    assert result.returncode != 0
    assert not padc_vm.log.exists()


def test_padc_run_leaves_no_temp(padc_vm: PadcVm) -> None:
    """TMPDIR is empty after a plan and after a failed plan."""
    tmpdir = padc_vm.run.parent / "tmp"
    assert run_padc_run(padc_vm, "dev", "plan").returncode == 0
    assert list(tmpdir.iterdir()) == []
    replace_sudo(padc_vm, "#!/bin/sh\ncat > /dev/null\nexit 1\n")
    assert run_padc_run(padc_vm, "dev", "plan").returncode != 0
    assert list(tmpdir.iterdir()) == []


def split(tmp_path: Path, text: str, locale: str = "C") -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run padc-split-secrets with sh on text in this locale, into a new empty output directory."""
    source = tmp_path / "ovhcloud-dev.secrets"
    source.write_text(text)
    out = tmp_path / "out"
    out.mkdir()
    # Fixed argv, no shell string: all values are test paths.
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", str(SPLIT), str(source), str(out)],
        env={**os.environ, "LC_ALL": locale},
        capture_output=True,
        text=True,
        check=False,
    )
    return result, out


def split_lines(out: Path, account: str) -> list[str]:
    """Return the lines of one account's secrets file in the output directory."""
    return (out / f"{account}.secrets").read_text().splitlines()


def test_split_covers_every_known_key() -> None:
    """Every key of just padc-access has a route in the split table."""
    unrouted = [k for k in KNOWN_KEYS if k not in PLAN_ONLY | APPLY_ONLY | DROPPED and not k.startswith("TF_VAR_")]
    assert unrouted == []


@pytest.mark.parametrize("prefix", ["", "export "])
@pytest.mark.parametrize("key", KNOWN_KEYS)
def test_split_routes_each_key(tmp_path: Path, key: str, prefix: str) -> None:
    """Each known key, with or without export, lands as is in its own file only."""
    line = f"{prefix}{key}=value-of-{key}"
    result, out = split(tmp_path, f"{BOTH_OVH}{line}\n")
    assert result.returncode == 0, result.stderr
    shared = key.startswith("TF_VAR_")
    assert (line in split_lines(out, "plan")) == (key in PLAN_ONLY or shared)
    assert (line in split_lines(out, "apply")) == (key in APPLY_ONLY or shared)


def test_split_skips_integration_okms(tmp_path: Path) -> None:
    """The OKMS keys of the integration domain go to neither output file."""
    text = f"{BOTH_OVH}INTEGRATION_OKMS_ID=okms-x\nINTEGRATION_OKMS_REST_ENDPOINT=https://okms.example\n"
    result, out = split(tmp_path, text)
    assert result.returncode == 0, result.stderr
    assert split_lines(out, "plan") == ["OVH_PLAN_CLIENT_ID=a"]
    assert split_lines(out, "apply") == ["OVH_APPLY_CLIENT_ID=b"]


def test_split_skips_blank_and_comment(tmp_path: Path) -> None:
    """An empty line, a comment and a line of spaces go to neither file."""
    result, out = split(tmp_path, f"{BOTH_OVH}\n# x\n   \n")
    assert result.returncode == 0, result.stderr
    assert split_lines(out, "plan") == ["OVH_PLAN_CLIENT_ID=a"]
    assert split_lines(out, "apply") == ["OVH_APPLY_CLIENT_ID=b"]


def test_split_keeps_last_line(tmp_path: Path) -> None:
    """A last line without a newline still lands in both files."""
    result, out = split(tmp_path, f"{BOTH_OVH}TF_VAR_service_name=x")
    assert result.returncode == 0, result.stderr
    assert "TF_VAR_service_name=x" in split_lines(out, "plan")
    assert "TF_VAR_service_name=x" in split_lines(out, "apply")


def test_split_rejects_unknown_key(tmp_path: Path) -> None:
    """A key outside the table, such as AWS_PROFILE, exits 1."""
    result, _ = split(tmp_path, f"{BOTH_OVH}AWS_PROFILE=x\n")
    assert result.returncode == 1


@pytest.mark.parametrize(
    ("tail", "message", "hidden"),
    [
        ("MYSTERY=hunter2\n", "line 3: unknown key MYSTERY", "hunter2"),
        ("hunter2\n", "line 3: not KEY=value", "hunter2"),
        ("aHVudGVyMg==\n", "line 3: unknown key", "aHVudGVyMg"),
        ('TF_VAR_note="abc\nhunter2=rest"\n', "line 4: unknown key", "hunter2"),
    ],
)
def test_split_error_hides_value(tmp_path: Path, tail: str, message: str, hidden: str) -> None:
    """A bad line names its number and an uppercase key only, never a value."""
    result, _ = split(tmp_path, f"{BOTH_OVH}{tail}")
    assert result.returncode == 1
    assert message in result.stderr
    assert hidden not in result.stderr + result.stdout


def test_split_hides_value_in_utf8_locale(tmp_path: Path) -> None:
    """A lowercase key stays hidden in a UTF-8 locale, where sh on macOS sorts b to z inside A-Z."""
    result, _ = split(tmp_path, f"{BOTH_OVH}hunter2=rest\n", locale="en_US.UTF-8")
    assert result.returncode == 1
    assert "line 3: unknown key" in result.stderr
    assert "hunter2" not in result.stderr + result.stdout


def test_split_rejects_spaced_key(tmp_path: Path) -> None:
    """A key with a space exits 1 and sends nothing of the line to plan."""
    result, out = split(tmp_path, f"{BOTH_OVH}OVH_PLAN_X OVH_APPLY_CLIENT_SECRET=s\n")
    assert result.returncode == 1
    assert "line 3: not KEY=value" in result.stderr
    assert "OVH_APPLY_CLIENT_SECRET" not in (out / "plan.secrets").read_text()


@pytest.mark.parametrize(
    "text",
    ["PADC_PLAN_S3_ACCESS_KEY_ID=s\nOVH_APPLY_CLIENT_ID=b\n", "OVH_PLAN_CLIENT_ID=a\nPADC_APPLY_S3_ACCESS_KEY_ID=s\n"],
)
def test_split_needs_ovh_in_both(tmp_path: Path, text: str) -> None:
    """Secrets without an OVH_PLAN_ or an OVH_APPLY_ line exit 1."""
    result, _ = split(tmp_path, text)
    assert result.returncode == 1


def test_split_files_are_private(tmp_path: Path) -> None:
    """plan.secrets and apply.secrets have mode 0600."""
    result, out = split(tmp_path, BOTH_OVH)
    assert result.returncode == 0, result.stderr
    for account in ("plan", "apply"):
        assert stat.S_IMODE((out / f"{account}.secrets").stat().st_mode) == PRIVATE_MODE


def test_padc_sudoers_passes_visudo(tmp_path: Path) -> None:
    """The sudoers file rendered for dev and stage passes visudo -cf."""
    visudo = shutil.which("visudo")
    if visudo is None:
        pytest.skip("needs visudo")
    sudoers = tmp_path / "padc-sudoers"
    sudoers.write_text(
        render_template(
            TEMPLATES / "padc-sudoers.tftpl", {"envs": ["dev", "stage"], "padc_tofu": "/usr/local/bin/padc-tofu"}
        )
    )
    # Fixed argv, no shell string: the only value is a test path.
    result = subprocess.run([visudo, "-cf", str(sudoers)], capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0, result.stdout + result.stderr


def run_upload_dir(target: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run padc-upload-dir on target, with an optional environment."""
    # Fixed argv, no shell string: the only value is a test path.
    return subprocess.run(  # noqa: S603
        ["/bin/sh", str(UPLOAD_DIR), str(target)], capture_output=True, text=True, check=False, env=env
    )


def test_upload_dir_creates_private_dir(tmp_path: Path) -> None:
    """A missing dir is created empty with mode 0700."""
    target = tmp_path / "upload"
    result = run_upload_dir(target)
    assert result.returncode == 0, result.stderr
    assert stat.S_IMODE(target.stat().st_mode) == 0o700
    assert list(target.iterdir()) == []


def test_upload_dir_replaces_leftover(tmp_path: Path) -> None:
    """An own leftover dir with a file and mode 0755 becomes empty and 0700."""
    target = tmp_path / "upload"
    target.mkdir()
    (target / "old.secrets").write_text("OVH_PLAN_CLIENT_ID=a\n")
    target.chmod(0o755)
    result = run_upload_dir(target)
    assert result.returncode == 0, result.stderr
    assert stat.S_IMODE(target.stat().st_mode) == 0o700
    assert list(target.iterdir()) == []


def test_upload_dir_rejects_symlink(tmp_path: Path) -> None:
    """A symlink to an existing dir fails with rc 1 and is left in place."""
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "upload"
    link.symlink_to(real)
    result = run_upload_dir(link)
    assert result.returncode == 1
    assert "symlink" in result.stderr
    assert link.is_symlink()
    assert real.is_dir()


def test_upload_dir_rejects_other_owner(tmp_path: Path) -> None:
    """An existing dir of another uid fails with rc 1 and is left in place."""
    target = tmp_path / "upload"
    target.mkdir()
    (target / "keep").write_text("x")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_id = fake_bin / "id"
    fake_id.write_text(f"#!/bin/sh\necho {os.getuid() + 1}\n")
    fake_id.chmod(0o755)
    env = {**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"}
    result = run_upload_dir(target, env)
    assert result.returncode == 1
    assert "owner" in result.stderr
    assert (target / "keep").exists()
