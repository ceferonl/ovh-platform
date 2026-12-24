# SPDX-License-Identifier: MPL-2.0
"""Check the OpenTofu root of the managed Kafka of dev."""

import re
import shutil
from pathlib import Path

import pytest
from tests.deploy.test_pad_c import (
    AMBIENT,
    KEYED_SECRETS,
    PLAN_ID,
    PLAN_S3,
    REPO_ROOT,
    STACK_REL,
    STUB_TOFU,
    Sandbox,
    run_tofu,
)
from tests.deploy.test_pad_d import (
    ESO_TOKENS,
    IP_LITERAL,
    PAD_D_DIR,
    PADD_BACKEND,
    PADD_SECRETS,
    STUB_PADD,
    padd_calls,
)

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


STUB_KAFKA_OUTPUT = """[ "$1 $2 $3" = "output -json verify_access" ] && { printf '{"cert":"fake-cert","key":"fake-key"}'; exit 0; }
"""
STUB_KUBECTL_PROBE = """echo "kubectl $*" >> "$LOG"
case "$*" in *" apply "*) cat >> "$LOG.manifest";; esac
for a in "$@"; do
  case "$a" in --from-file=*) [ -s "${a##*=}" ] || exit 9;; esac
done
case "$*" in
  *kubeconfig-padd*" delete secret"*) [ -n "$DELETE_FAIL" ] && { echo "connection refused" >&2; exit 1; };;
esac
case "$*" in
  *openssl*) [ -n "$OPENSSL_FAIL" ] && { echo "verify error:num=20:unable to get local issuer certificate" >&2; exit 1; };;
esac
exit 0
"""
BOUND_PROBE_FILES = (".config/platform/kubeconfig-padc-dev.yaml", ".config/platform/kubeconfig-padd-dev.yaml")


@pytest.fixture
def kafka_sandbox(tmp_path: Path) -> Sandbox:
    """Build a sandbox with the dev and dev-kafka roots, a stub tofu with Kafka outputs and a logging stub kubectl."""
    if shutil.which("just") is None:
        pytest.skip("needs just")
    for name in ("Justfile", "srdp.toml"):
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    for sub in ("pad-c/envs/dev", "pad-d/envs/dev", "pad-d/envs/dev-kafka"):
        (tmp_path / STACK_REL / sub).mkdir(parents=True)
    cfg = tmp_path / ".config" / "platform"
    cfg.mkdir(parents=True)
    (cfg / "ovhcloud-dev-backend.hcl").write_text(PADD_BACKEND)
    for name in ("kubeconfig-padc-dev.yaml", "kubeconfig-padd-dev.yaml"):
        (cfg / name).write_text("fake kubeconfig\n")
    for name, body in (("tofu", STUB_PADD + STUB_KAFKA_OUTPUT + STUB_TOFU), ("kubectl", STUB_KUBECTL_PROBE)):
        stub = tmp_path / name
        stub.write_text(f"#!/bin/sh\n{body}")
        stub.chmod(0o755)
    sandbox = Sandbox(tmp_path)
    sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + PADD_SECRETS)
    return sandbox


def kubectl_lines(sandbox: Sandbox) -> list[str]:
    """Return the logged kubectl calls without the kubeconfig path."""
    return [line.split(" -n default ", 1)[1] for line in sandbox.log if line.startswith("kubectl ")]


def test_kafka_plan_uses_plan_account(kafka_sandbox: Sandbox) -> None:
    """padd-kafka-plan runs tofu in pad-d/envs/dev-kafka with the plan keys and the pad D inputs."""
    result = kafka_sandbox.just("padd-kafka-plan", "dev", extra_env=AMBIENT)
    assert result.returncode == 0, result.stderr
    calls = kafka_sandbox.calls("init", "plan")
    assert [call["call"] for call in calls] == ["init", "plan"]
    for call in calls:
        assert (call["client"], call["aws"], call["other"], call["ambient"]) == (PLAN_ID, PLAN_S3, "|||", ""), call
    inputs = padd_calls(kafka_sandbox)
    assert len(inputs) == 2, inputs
    for call in inputs:
        assert call["dir"].endswith("pad-d/envs/dev-kafka"), call
        assert (call["okms"], call["iokms"]) == ("okms-data", "okms-integration"), call
        assert (call["region"], call["endpoint"]) == ("gra", "https://s3.gra.example"), call


def test_kafka_recipe_rejects_stage(kafka_sandbox: Sandbox) -> None:
    """padd-kafka-plan stage exits 1 and calls no tofu."""
    result = kafka_sandbox.just("padd-kafka-plan", "stage")
    assert result.returncode == 1
    assert "only dev has a Kafka root" in result.stderr
    assert not kafka_sandbox.log


def test_kafka_stack_sees_no_eso_token(kafka_sandbox: Sandbox) -> None:
    """The Kafka stack sees neither ESO token."""
    kafka_sandbox.write_secrets("ovhcloud-dev.secrets", KEYED_SECRETS + PADD_SECRETS + ESO_TOKENS)
    result = kafka_sandbox.just("padd-kafka-plan", "dev")
    assert result.returncode == 0, result.stderr
    inputs = padd_calls(kafka_sandbox)
    assert inputs
    assert {(call["eso"], call["ieso"]) for call in inputs} == {("", "")}


@pytest.mark.parametrize("openssl_fail", ["", "1"])
def test_kafka_probe_removes_its_secret(kafka_sandbox: Sandbox, openssl_fail: str) -> None:
    """The probe deletes pod and Secret in both clusters, also when openssl fails."""
    result = kafka_sandbox.just("padd-kafka-probe", "dev", extra_env={"OPENSSL_FAIL": openssl_fail})
    assert result.returncode == (1 if openssl_fail else 0), result.stderr
    log = "\n".join(kafka_sandbox.log)
    for path in BOUND_PROBE_FILES:
        base = f"kubectl --kubeconfig {kafka_sandbox.root / path} -n default delete"
        # One delete before the create and one in the cleanup trap.
        assert log.count(f"{base} secret padd-kafka-probe --ignore-not-found") == 2
        assert log.count(f"{base} pod padd-kafka-probe padd-kafka-probe-java --ignore-not-found") == 1
    assert kafka_sandbox.log[-1].startswith("kubectl ")
    assert ("kafka mTLS FAILED" in result.stdout) is bool(openssl_fail)
    assert "fake-cert" not in result.stdout + result.stderr + log
    assert "fake-key" not in result.stdout + result.stderr + log


def test_kafka_probe_runs_java_pem_client(kafka_sandbox: Sandbox) -> None:
    """The probe runs kafka-broker-api-versions.sh in padd_kafka_client_image with ssl.keystore.type=PEM."""
    result = kafka_sandbox.just("padd-kafka-probe", "dev")
    assert result.returncode == 0, result.stderr
    assert "kafka mTLS ok" in result.stdout
    assert "kafka java PEM ok" in result.stdout
    manifest = (kafka_sandbox.root / "log.manifest").read_text()
    assert (
        "image: docker.io/apache/kafka:4.4.0@sha256:833b867a9585a141da455dc2b57431c65cbccb27f11c91f694444cca9f777e0f"
        in manifest
    )
    java = [line for line in kubectl_lines(kafka_sandbox) if "kafka-broker-api-versions.sh" in line]
    (line,) = java
    assert "exec padd-kafka-probe-java" in line
    assert "ssl.keystore.type=PEM" in line
    assert "--command-config" in line
    assert "--bootstrap-server" in line
    # The Java client runs only in the integration cluster.
    assert "kubeconfig-padd-dev.yaml" in next(row for row in kafka_sandbox.log if "kafka-broker-api-versions.sh" in row)


def test_kafka_probe_warns_when_secret_remains(kafka_sandbox: Sandbox) -> None:
    """A failing delete of the Secret prints a warning that names the cluster."""
    result = kafka_sandbox.just("padd-kafka-probe", "dev", extra_env={"DELETE_FAIL": "1"})
    assert result.returncode != 0
    assert "WARNING: Secret padd-kafka-probe may remain in the integration cluster" in result.stderr
    assert "in the data cluster" not in result.stderr
