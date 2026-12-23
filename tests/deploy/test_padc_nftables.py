# SPDX-License-Identifier: MPL-2.0
"""Tests for the shared nftables template of the pad-c VMs."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.xdist_group("tofu")

TEMPLATE = Path(__file__).resolve().parents[2] / "deploy/opentofu/ovhcloud/pad-c/templates/nftables.conf.tftpl"
ANYWHERE = ["0.0.0.0/0"]
CASES = {
    "headscale": [
        {"comment": "https", "protocol": "tcp", "port": 443, "sources": ANYWHERE},
        {"comment": "stun", "protocol": "udp", "port": 3478, "sources": ANYWHERE},
        {"comment": "ssh", "protocol": "tcp", "port": 22, "sources": ["203.0.113.7/32"]},
    ],
    "atlantis": [
        {
            "comment": "github webhook",
            "protocol": "tcp",
            "port": 443,
            "sources": ["192.30.252.0/22", "185.199.108.0/22"],
        },
        {"comment": "ssh", "protocol": "tcp", "port": 22, "sources": ["203.0.113.7/32"]},
    ],
    "router": [],
}


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a fixed argv and return the finished process."""
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=False)  # noqa: S603


@pytest.mark.parametrize("name", CASES)
def test_rulesets_pass_nft_check(name: str, tmp_path: Path) -> None:
    """Rendered rulesets for Headscale, Atlantis and the router pass nft -c."""
    tofu, nft, unshare = (shutil.which(b) for b in ("tofu", "nft", "unshare"))
    if not (tofu and nft and unshare):
        pytest.skip("tofu, nft or unshare is missing")
    if _run([unshare, "-rn", "true"], tmp_path).returncode != 0:
        pytest.skip("unshare -rn is not allowed here")

    rules = json.dumps(CASES[name])
    (tmp_path / "main.tf").write_text(
        f'output "ruleset" {{\n  value = templatefile("{TEMPLATE}", {{ rules = jsondecode({json.dumps(rules)}) }})\n}}\n'
    )
    for step in (["init", "-input=false"], ["apply", "-auto-approve", "-input=false"]):
        done = _run([tofu, *step], tmp_path)
        assert done.returncode == 0, done.stdout + done.stderr
    rendered = _run([tofu, "output", "-raw", "ruleset"], tmp_path)
    assert rendered.returncode == 0, rendered.stderr
    ruleset = tmp_path / "ruleset.nft"
    ruleset.write_text(rendered.stdout)

    checked = _run([unshare, "-rn", nft, "-c", "-f", str(ruleset)], tmp_path)
    assert checked.returncode == 0, checked.stderr
