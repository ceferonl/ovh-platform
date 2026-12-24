# SPDX-License-Identifier: MPL-2.0
"""Check the OpenTofu root of the managed Kafka of dev."""

import re

import pytest
from tests.deploy.test_pad_c import run_tofu
from tests.deploy.test_pad_d import IP_LITERAL, PAD_D_DIR

pytestmark = pytest.mark.xdist_group("tofu")

KAFKA_DIR = PAD_D_DIR / "envs" / "dev-kafka"


def test_kafka_root_tests_pass() -> None:
    """Tofu test passes on pad-d/envs/dev-kafka, offline."""
    init = run_tofu(KAFKA_DIR, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(KAFKA_DIR, "test")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b1 passed, 0 failed\b", result.stdout), result.stdout


def test_kafka_state_key_is_own() -> None:
    """The backend of the Kafka root uses pad-d/dev-kafka.tfstate."""
    key = re.compile(r'^\s*key\s*=\s*"([^"]+)"', re.MULTILINE)
    assert key.findall((KAFKA_DIR / "versions.tf").read_text()) == ["pad-d/dev-kafka.tfstate"]


def test_kafka_root_holds_no_ip_literal() -> None:
    """No .tf file of the Kafka root holds an IP address or CIDR literal."""
    files = sorted(KAFKA_DIR.glob("*.tf"))
    assert files
    found = {path.name: IP_LITERAL.findall(path.read_text()) for path in files}
    assert {name: hits for name, hits in found.items() if hits} == {}
