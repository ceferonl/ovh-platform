# SPDX-License-Identifier: MPL-2.0
"""Offline tests of the split Gold in the pseudonymisation spike (#421)."""

import base64
import importlib
import json
import sys
from pathlib import Path
from types import ModuleType

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE = REPO_ROOT / "spikes" / "openbao-pseudonimisering"
RUNNER = SPIKE / "runner"


def load(name: str) -> ModuleType:
    """Import a module of the spike runner."""
    sys.path.insert(0, str(RUNNER))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(RUNNER))


treatment = load("ps_treatment")
bao = load("ps_bao")
source = load("ps_source")
scan = load("ps_scan")


def test_hmac_uses_the_given_key_version() -> None:
    """A client for version 2 asks for version 2, and refuses a digest of version 1."""
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(json.loads(request.content)["key_version"])
        signed = f"vault:v{replies.pop(0)}:{base64.b64encode(b'd' * 32).decode()}"
        return httpx.Response(200, json={"data": {"batch_results": [{"hmac": signed}]}})

    replies = [2, 1]
    http = httpx.Client(transport=httpx.MockTransport(answer), base_url="http://kluis/v1/")
    hmac_v2 = bao.BaoHmac(http, "token", key_version=2)
    assert hmac_v2(["persnr:1"]) == [b"d" * 32]
    with pytest.raises(treatment.HmacError, match="unexpected key version"):
        hmac_v2(["persnr:1"])
    assert asked == [2, 2]


def test_contract_key_is_no_employee_number() -> None:
    """Digits inside a contract key do not count as a number of the source."""
    secrets = source.secret_values(source.build_source())
    number = min(secrets.employee_ids)
    key = f"contract_a{number}b".ljust(len("contract_") + 32, "0")
    assert scan.find_values(key, secrets) == {}
