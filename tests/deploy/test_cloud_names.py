"""Issue #356, criterion 2: the cloud names in the code have no hhs."""

import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ROOTS = ["deploy/opentofu", "deploy/gitops"]
HOSTNAME = re.compile(r'\.hhs\b|"mesh\.hhs"|mesh\.hhs\.')
STORAGE_PREFIX = '  name_prefix    = "srdp-hhs-dev"'
# TODO(#368): remove with the spike bucket
KEPT_SPIKE = "deploy/opentofu/ovhcloud/ducklake-s3-spike/"


def test_no_hhs_in_cloud_names() -> None:
    """Only the hostname label, the fixed lakehouse prefix of dev and the kept spike still hold hhs."""
    # Fixed argv: git with the constant ROOTS.
    listed = subprocess.run(  # noqa: S603
        ["git", "ls-files", *ROOTS],  # noqa: S607
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    left = [
        f"{name}:{number}: {line}"
        for name in listed.stdout.splitlines()
        if not name.startswith(KEPT_SPIKE)
        for number, line in enumerate((REPO_ROOT / name).read_text(errors="ignore").splitlines(), 1)
        if "hhs" in HOSTNAME.sub("", line).lower() and line != STORAGE_PREFIX
    ]
    assert left == []


def test_only_dev_keeps_the_old_bucket_prefix() -> None:
    """The fixed prefix is in envs/dev alone, until #388."""
    envs = REPO_ROOT / "deploy/opentofu/ovhcloud/lakehouse/envs"
    assert [e for e in ("dev", "stage", "prod") if STORAGE_PREFIX in (envs / e / "main.tf").read_text()] == ["dev"]


@pytest.mark.parametrize("env", ["dev", "stage", "prod"])
def test_lakehouse_env_has_platform_name(env: str) -> None:
    """The name of each lakehouse root, which every cloud resource gets, is platform-<env>."""
    text = (REPO_ROOT / "deploy/opentofu/ovhcloud/lakehouse/envs" / env / "main.tf").read_text()
    (name,) = re.findall(r"^locals \{\n  name\s*= (.*)$", text, re.MULTILINE)
    assert name == f'"platform-{env}"'
