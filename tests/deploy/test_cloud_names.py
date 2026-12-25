"""Issues #356 and #358: the cloud names have no hhs, and no file names an old hostname."""

import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ROOTS = ["deploy/opentofu", "deploy/gitops"]
OLD_DOMAIN = "demo-platform.eu"
OLD_HOSTNAMES = re.compile(r"\.hhs\.|demo-platform\.eu")
HISTORY = ("docs/specs/", "docs/research/", "docs/adr/")
# These files name the decision about the old test domain, or the way back to it.
ALLOWED = {"docs/06-deployment.md", "docs/reference/keuzes-nu-en-later.md", "DEMO-CHANGES.md"}
STORAGE_PREFIX = '  name_prefix    = "srdp-hhs-dev"'
# TODO(#368): remove with the spike bucket
KEPT_SPIKE = "deploy/opentofu/ovhcloud/ducklake-s3-spike/"


def tracked_lines(*roots: str) -> list[tuple[str, int, str]]:
    """Return the path, the number and the text of each line of the tracked files under the roots."""
    # Fixed argv: git with constant roots.
    listed = subprocess.run(  # noqa: S603
        ["git", "ls-files", "-z", *roots],  # noqa: S607
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    files = [(name, REPO_ROOT / name) for name in listed.stdout.split("\0") if name]
    return [
        (name, number, line)
        for name, path in files
        if path.is_file() and not path.is_symlink()
        for number, line in enumerate(path.read_text(errors="ignore").splitlines(), 1)
    ]


def test_no_hhs_in_cloud_names() -> None:
    """Only the kept spike still holds hhs."""
    left = [
        f"{name}:{number}: {line}"
        for name, number, line in tracked_lines(*ROOTS)
        if not name.startswith(KEPT_SPIKE) and "hhs" in line.lower()
    ]
    assert left == []


def test_no_old_hostname_in_repo() -> None:
    """Outside the history, no file names an old hostname, and only ALLOWED names the old test domain."""
    own = Path(__file__).relative_to(REPO_ROOT).as_posix()
    left = [
        f"{name}:{number}: {line}"
        for name, number, line in tracked_lines()
        if name != own
        and not name.startswith(HISTORY)
        and OLD_HOSTNAMES.search(line.replace(OLD_DOMAIN, "") if name in ALLOWED else line)
    ]
    assert left == []


def test_no_env_has_the_old_bucket_prefix() -> None:
    """No root still names the fixed prefix of the old dev bucket."""
    envs = REPO_ROOT / "deploy/opentofu/ovhcloud/lakehouse/envs"
    assert [e for e in ("dev", "stage", "prod") if STORAGE_PREFIX in (envs / e / "main.tf").read_text()] == []


@pytest.mark.parametrize("env", ["dev", "stage", "prod"])
def test_lakehouse_env_has_platform_name(env: str) -> None:
    """The name of each lakehouse root, which every cloud resource gets, is platform-<env>."""
    text = (REPO_ROOT / "deploy/opentofu/ovhcloud/lakehouse/envs" / env / "main.tf").read_text()
    (name,) = re.findall(r"^locals \{\n  name\s*= (.*)$", text, re.MULTILINE)
    assert name == f'"platform-{env}"'
