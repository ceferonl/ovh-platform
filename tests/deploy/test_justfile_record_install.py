# SPDX-License-Identifier: MPL-2.0
"""Run the recipes of the installation video with stub tools and a fake home, offline."""

import os
import shutil
import subprocess
from base64 import b64encode
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")
TIMEOUT_SECONDS = 60
DOMAIN = "10.0.0.1.nip.io"
ADMIN_TOKEN = "synthetic-admin-token"  # noqa: S105  # synthetic value
NO_STATE = 'echo "Error: No state file was found" >&2; exit 1'
BUCKET = "ovh_cloud_storage_object_bucket.ducklake"

pytestmark = [
    pytest.mark.skipif(JUST is None, reason="just is not installed"),
    pytest.mark.skipif(shutil.which("jq") is None, reason="jq is not installed"),
]


def write_stub(folder: Path, name: str, body: str) -> None:
    """Write a shell script that stands in for a tool."""
    path = folder / "bin" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


def run_recipe(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a recipe in a folder, with the stubs of that folder first on the path."""
    assert JUST is not None
    env = {
        **os.environ,
        "PATH": f"{folder / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(folder / "home"),
        "TMPDIR": str(folder / "tmp"),
        "SSL_CERT_FILE": "/synthetic/ca.pem",
    }
    command = [JUST, "--justfile", str(REPO_ROOT / "Justfile"), "--working-directory", str(folder)]
    return subprocess.run(  # noqa: S603
        [*command, "--set", "kubeconfig", str(folder / "kubeconfig.yaml"), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=TIMEOUT_SECONDS,
    )


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    """Give a folder with a fake home, a kubeconfig and stubs that answer like a running cluster."""
    for name in ("home", "tmp"):
        (tmp_path / name).mkdir()
    (tmp_path / "kubeconfig.yaml").touch()
    # The variables of the Justfile also call uv.
    write_stub(tmp_path, "uv", "exit 0")
    write_stub(tmp_path, "helm", f'echo \'{{"global":{{"domain":"{DOMAIN}"}}}}\'')
    write_stub(tmp_path, "kubectl", f"printf '%s' '{b64encode(ADMIN_TOKEN.encode()).decode()}'")
    return tmp_path


def run_state_list(workdir: Path, tofu: str) -> subprocess.CompletedProcess[str]:
    """Run prod-state-list with this body of the tofu stub."""
    stack = workdir / "deploy/opentofu/ovhcloud"
    stack.mkdir(parents=True)
    (stack / "secrets.sh").write_text("export STATE_KEY=synthetic\n")
    write_stub(workdir, "tofu", f'[ "$STATE_KEY $*" = "synthetic state list" ] || exit 9\n{tofu}')
    return run_recipe(workdir, "prod-state-list")


@pytest.mark.parametrize(("tofu", "listed"), [("true", ""), (NO_STATE, ""), (f"echo {BUCKET}", f"{BUCKET}\n")])
def test_state_list_prints_only_resources(workdir: Path, tofu: str, listed: str) -> None:
    """A missing state counts as an empty list."""
    result = run_state_list(workdir, tofu)

    assert result.returncode == 0, result.stderr
    assert result.stdout == listed


def test_state_error_is_no_empty_state(workdir: Path) -> None:
    """A backend that does not answer fails the recipe and shows the reason."""
    result = run_state_list(workdir, 'echo "Error: backend unreachable" >&2; exit 1')

    assert result.returncode != 0
    assert "backend unreachable" in result.stderr


VIEWER_STUB = """case "$*" in *record_viewer.py*) ;; *) exit 0 ;; esac
{ echo "domain=$SRDP_DOMAIN"
  echo "folder=$SRDP_SECRETS_DIR"
  echo "token=$(cat "$SRDP_ADMIN_PAT_PATH")"
  echo "mode=$(find "$SRDP_ADMIN_PAT_PATH" -perm 600 -exec echo 600 \\;)"
  echo "ca=${SSL_CERT_FILE-unset}"; } > "$HOME/seen"
"""


@pytest.mark.parametrize("exit_code", [0, 3])
def test_viewer_recipe_passes_private_token(workdir: Path, exit_code: int) -> None:
    """The script gets the token in a private file, which is gone after success and after an error."""
    write_stub(workdir, "uv", f"{VIEWER_STUB}exit {exit_code}")

    result = run_recipe(workdir, "prod-demo-viewer")

    folder = workdir / "home/.config/platform/ovhcloud"
    assert result.returncode == exit_code, result.stderr
    assert (workdir / "home/seen").read_text().splitlines() == [
        f"domain={DOMAIN}",
        f"folder={folder}",
        f"token={ADMIN_TOKEN}",
        "mode=600",
        "ca=unset",
    ]
    assert folder.stat().st_mode & 0o777 == 0o700
    assert list((workdir / "tmp").iterdir()) == []
    assert ADMIN_TOKEN not in result.stdout + result.stderr


@pytest.mark.parametrize("kubectl", ["true", "exit 1"], ids=["empty", "error"])
def test_viewer_recipe_needs_the_token(workdir: Path, kubectl: str) -> None:
    """Without the admin token the recipe stops before the script and leaves no file."""
    write_stub(workdir, "kubectl", kubectl)
    write_stub(workdir, "uv", VIEWER_STUB)

    result = run_recipe(workdir, "prod-demo-viewer")

    assert result.returncode != 0
    assert "iam-admin-pat" in result.stderr
    assert not (workdir / "home/seen").exists()
    assert list((workdir / "tmp").iterdir()) == []


RECORDER_STUB = """all="$*"
case "$all" in *"--group recording"*) ;; *) exit 0 ;; esac
echo "${SRDP_DOMAIN-unset} ${SSL_CERT_FILE-unset} $SRDP_KUBECONFIG ${all##*openlineage }" >> "$HOME/seen"
"""


@pytest.mark.parametrize(
    ("args", "domain"),
    [
        (("empty",), "unset"),
        (("cluster",), "unset"),
        (("platform",), DOMAIN),
        (("login",), DOMAIN),
        (("chain", "retake"), DOMAIN),
        (("answers",), DOMAIN),
        (("finish",), "unset"),
    ],
    ids=lambda value: " ".join(value) if isinstance(value, tuple) else None,
)
def test_recorder_gets_domain_when_needed(workdir: Path, args: tuple[str, ...], domain: str) -> None:
    """The domain comes from the release, and only for the stages after the installation."""
    write_stub(workdir, "uv", RECORDER_STUB)
    if domain == "unset":
        write_stub(workdir, "helm", "exit 1")

    result = run_recipe(workdir, "demo-record-install", *args)

    prefix = f"{domain} unset {workdir / 'kubeconfig.yaml'}"
    assert result.returncode == 0, result.stderr
    assert (workdir / "home/seen").read_text().splitlines() == [
        f"{prefix} playwright install chromium",
        f"{prefix} python e2e/record_install.py {' '.join(args)}",
    ]


@pytest.mark.parametrize("helm", ["exit 1", "echo '{}'"], ids=["no-release", "no-domain"])
def test_missing_domain_stops_the_recorder(workdir: Path, helm: str) -> None:
    """Without a domain nothing is filmed."""
    write_stub(workdir, "uv", RECORDER_STUB)
    write_stub(workdir, "helm", helm)

    result = run_recipe(workdir, "demo-record-install", "login")

    assert result.returncode != 0
    assert "the release srdp has no domain" in result.stderr
    assert not (workdir / "home/seen").exists()
