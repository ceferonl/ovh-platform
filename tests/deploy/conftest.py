# SPDX-License-Identifier: MPL-2.0
"""Shared sandboxes of the pad D and ops-lb recipe tests."""

import shutil
from pathlib import Path

import pytest
from tests.deploy.test_pad_c import KEYED_SECRETS, REPO_ROOT, STACK_REL, STUB_TOFU, Sandbox
from tests.deploy.test_pad_d import PADD_BACKEND, PADD_SECRETS, STUB_FLUX, STUB_KUBECTL, STUB_PADD


@pytest.fixture
def padd_sandbox(tmp_path: Path) -> Sandbox:
    """Build a sandbox with the pad C and pad D dev roots and a stub tofu that logs the pad D inputs."""
    if shutil.which("just") is None:
        pytest.skip("needs just")
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    for sub in ("lakehouse/envs/dev", "integration/envs/dev", "integration/envs/dev-kafka"):
        (tmp_path / STACK_REL / sub).mkdir(parents=True)
    cfg = tmp_path / ".config" / "platform"
    cfg.mkdir(parents=True)
    (cfg / "ovhcloud-dev-backend.hcl").write_text(PADD_BACKEND)
    stub = tmp_path / "tofu"
    stub.write_text(f"#!/bin/sh\n{STUB_PADD}{STUB_TOFU}")
    stub.chmod(0o755)
    return Sandbox(tmp_path)


@pytest.fixture
def down_sandbox(padd_sandbox: Sandbox) -> Sandbox:
    """Add stub kubectl and flux binaries to the pad D sandbox."""
    for name, body in (("kubectl", STUB_KUBECTL), ("flux", STUB_FLUX)):
        stub = padd_sandbox.root / name
        stub.write_text(f"#!/bin/sh\n{body}")
        stub.chmod(0o755)
    padd_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + PADD_SECRETS)
    for name in ("kubeconfig-padc-dev.yaml", "kubeconfig-padd-dev.yaml"):
        (padd_sandbox.cfg / name).write_text("fake kubeconfig\n")
    return padd_sandbox
