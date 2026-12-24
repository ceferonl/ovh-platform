"""Check the recovery test (#383) offline, without credentials."""

import re
from pathlib import Path

import pytest
from tests.deploy.test_kafka_profile_spike import run_tofu

REPO_ROOT = Path(__file__).resolve().parents[2]
RESTORE_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "restore-test"


# `tofu init` writes .terraform into a directory of the repo, so the tofu tests share one
# pytest-xdist worker (`--dist loadgroup` in CI).
@pytest.mark.xdist_group("tofu")
@pytest.mark.parametrize(("root", "runs"), [(RESTORE_DIR / "access", 1), (RESTORE_DIR, 3)], ids=["access", "bucket"])
def test_tofu_roots_pass(root: Path, runs: int) -> None:
    """Tofu test passes for both restore test roots with mock providers."""
    init = run_tofu(root, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(root, "test", "-no-color")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(rf"\b{runs} passed\b", result.stdout), result.stdout
