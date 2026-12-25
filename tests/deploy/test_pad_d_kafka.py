# SPDX-License-Identifier: MPL-2.0
"""Check the OpenTofu root of the managed Kafka of dev."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from tests.deploy.test_chart import PADC_FILES, PADC_SCALARS, find, missing_resources, render
from tests.deploy.test_pad_c import (
    AMBIENT,
    KEYED_SECRETS,
    PLAN_ID,
    PLAN_S3,
    REPO_ROOT,
    STACK_REL,
    STUB_TOFU,
    Sandbox,
    install_stub_uv,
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
    """Tofu test passes on integration/envs/dev-kafka, offline."""
    init = run_tofu(KAFKA_DIR, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(KAFKA_DIR, "test")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b1 passed, 0 failed\b", result.stdout), result.stdout


def test_kafka_state_key_is_own() -> None:
    """The backend of the Kafka root uses integration/dev-kafka.tfstate."""
    key = re.compile(r'^\s*key\s*=\s*"([^"]+)"', re.MULTILINE)
    assert key.findall((KAFKA_DIR / "versions.tf").read_text()) == ["integration/dev-kafka.tfstate"]


def test_kafka_root_holds_no_ip_literal() -> None:
    """No .tf file of the Kafka root holds an IP address or CIDR literal."""
    files = sorted(KAFKA_DIR.glob("*.tf"))
    assert files
    found = {path.name: IP_LITERAL.findall(path.read_text()) for path in files}
    assert {name: hits for name, hits in found.items() if hits} == {}


STUB_KAFKA_OUTPUT = """[ "$1 $2 $3" = "output -json verify_access" ] && { printf '{"cert":"fake-cert","key":"fake-key"}'; exit 0; }
"""
STUB_KUBECTL_PROBE = r"""printf '%s\n' "kubectl $*" >> "$LOG"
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
    for sub in ("lakehouse/envs/dev", "integration/envs/dev", "integration/envs/dev-kafka"):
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
    """padd-kafka-plan runs tofu in integration/envs/dev-kafka with the plan keys and the pad D inputs."""
    result = kafka_sandbox.just("padd-kafka-plan", "dev", extra_env=AMBIENT)
    assert result.returncode == 0, result.stderr
    calls = kafka_sandbox.calls("init", "plan")
    assert [call["call"] for call in calls] == ["init", "plan"]
    for call in calls:
        assert (call["client"], call["aws"], call["other"], call["ambient"]) == (PLAN_ID, PLAN_S3, "|||", ""), call
    inputs = padd_calls(kafka_sandbox)
    assert len(inputs) == 2, inputs
    for call in inputs:
        assert call["dir"].endswith("integration/envs/dev-kafka"), call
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


# The recipes that turn Kafka on and off, and that check the chain.
PRICE = "609,26"
SLOT_SQL = "SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = 'hr_cdc'"
HR_DEPLOYMENT = "srdp-dagster-user-deployments-hr"
INTEGRATION_SECRETS = "kafka-cdc-connect kafka-uc3 kafka-camel-soap kafka-verify"
DATA_SECRETS = "kafka-cdc-reader kafka-publisher kafka-lineage kafka-subscriber"
KAFKA_RESOURCE = "ovh_cloud_project_database.kafka"
CREATED = "2026-12-24T20:00:00Z"
CREATED_MS = 1798142400000
SKEW_MS = 5000

STUB_CHAIN_TOFU = """root=$(basename "$(pwd)")
[ "$1" = init ] && exit 0
echo "tofu $root $*" >> "$LOG"
if [ "$root $1" = "dev-kafka state" ] && [ -n "$KAFKA_STATE_MISSING" ]; then echo "No state file was found" >&2; exit 1; fi
if [ "$root $1" = "$TOFU_FAIL" ]; then echo "Error: stub" >&2; exit 1; fi
case "$root $*" in
  "dev-kafka state "*) [ -z "$KAFKA_STATE" ] || echo "$KAFKA_STATE";;
  "dev state "*) echo module.cluster.ovh_cloud_kube.this;;
  "dev output -raw kafka_port") [ -n "$PADD_PORT" ] || { echo 'Error: Output "kafka_port" not found' >&2; exit 1; }; printf '%s' "$PADD_PORT";;
  "dev-kafka output -raw kafka_port") printf '%s' "$KAFKA_PORT";;
  *" output -raw "*) printf 'fake-%s' "$3";;
  *" show "*) printf '{}';;
esac
exit 0
"""
# Logs `kubectl <cluster> <call>`. KUBECTL_FAIL holds a part of the call that must fail.
STUB_CHAIN_KUBECTL = r"""cluster=$(basename "$2" .yaml); cluster=${cluster#kubeconfig-}; cluster=${cluster%-dev}
shift 2
echo "kubectl $cluster $*" >> "$LOG"
count() { n=$(cat "$LOG.$1" 2>/dev/null || echo 0); echo $((n + 1)) > "$LOG.$1"; }
case "$*" in *"apply -f -"*) cat >> "$LOG.manifest";; esac
if [ -n "$KUBECTL_FAIL" ]; then
  case "$cluster $*" in *"$KUBECTL_FAIL"*) echo "stub kubectl failure" >&2; exit 1;; esac
fi
case "$*" in
  *"get externalsecrets"*)
    count "refresh-$cluster"
    [ -n "$STALE_SECRETS" ] && n=0
    for name in kafka-cdc-connect kafka-uc3 kafka-camel-soap kafka-verify kafka-cdc-reader kafka-publisher kafka-lineage kafka-subscriber; do
      case " $* " in *" $name "*) echo "$name=2026-12-24T20:00:0${n}Z";; esac
    done;;
  *"get secrets -o name"*)
    for name in kafka-cdc-connect kafka-uc3 kafka-camel-soap kafka-verify kafka-cdc-reader kafka-publisher kafka-lineage kafka-subscriber; do
      [ "$name" = "$MISSING_SECRET" ] || echo "secret/$name"
    done;;
  *"get secret kafka-verify"*) printf '%s' "$VERIFY_REPLY";;
  *"get nodes"*) echo 192.0.2.11;;
  *health.sh*) count health; [ "$n" -ge "${HEALTH_POLLS:-0}" ] || { echo "not running" >&2; exit 1; };;
  *"get pods -l app=kafka-connect"*) count pods; [ "$n" -ge "${POD_POLLS:-0}" ] || echo pod/kafka-connect-1;;
  *"create job"*) printf '%s' "${CREATED-2026-12-24T20:00:00Z}";;
  *"get job "*) count jobs; [ "$n" -lt "${JOB_POLLS:-0}" ] || echo "${JOB_STATE-Complete}";;
  *" logs "*) printf '%s\n' "$VERIFY_LOG";;
  *" ls -1 "*)
    count ls
    printf 'old.csv\nold.csv.done\n'
    [ "$n" -lt 1 ] || echo new.csv
    [ "$n" -lt "${DONE_POLL:-2}" ] || echo new.csv.done;;
  *" wc -l "*) echo "213 /srv/sftp/upload/hr/new.csv";;
esac
exit 0
"""
STUB_CHAIN_FLUX = """echo "flux $*" >> "$LOG"
[ -z "$FLUX_FAIL" ] || { echo "stub flux failure" >&2; exit 1; }
"""
STUB_CHAIN_GH = """echo "gh $*" >> "$LOG"
[ -z "$GH_FAIL" ] || { echo "stub gh failure" >&2; exit 1; }
"""
CHAIN_ENV = {"KAFKA_PORT": "20184", "PADD_PORT": "20184", "PADD_KAFKA_INTERVAL": "0", "PADD_UC3_CHECK_INTERVAL": "0"}


@pytest.fixture
def chain_sandbox(kafka_sandbox: Sandbox) -> Sandbox:
    """Replace the stubs of the Kafka sandbox with stubs that log one line for each call."""
    install_stub_uv(kafka_sandbox)
    for name, body in (
        ("tofu", STUB_CHAIN_TOFU),
        ("kubectl", STUB_CHAIN_KUBECTL),
        ("flux", STUB_CHAIN_FLUX),
        ("gh", STUB_CHAIN_GH),
    ):
        stub = kafka_sandbox.root / name
        stub.write_text(f"#!/bin/sh\n{body}")
        stub.chmod(0o755)
    return kafka_sandbox


def run_chain(sandbox: Sandbox, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    """Run a recipe with equal Kafka ports and without a pause between two polls."""
    return sandbox.just(*args, extra_env={**CHAIN_ENV, **env})


def steps(sandbox: Sandbox) -> list[str]:
    """Return the logged calls, without those that just makes to read srdp.toml."""
    return [line for line in sandbox.log if "uv=run --no-project python -c" not in line]


def assert_in_order(log: list[str], *parts: str) -> None:
    """Fail unless the log has a line with each part, in the given order."""
    position = 0
    for part in parts:
        found = next((i for i in range(position, len(log)) if part in log[i]), None)
        assert found is not None, f"{part!r} not found after line {position} of:\n" + "\n".join(log)
        position = found + 1


def has_call(sandbox: Sandbox, part: str) -> bool:
    """Return whether a logged call holds the text."""
    return any(part in line for line in sandbox.log)


@pytest.mark.parametrize(
    "recipe",
    ["padd-kafka-up", "padd-kafka-down", "padd-soap-send", "padd-uc3-replay", "padd-uc3-check"],
)
def test_chain_recipes_refuse_stage(chain_sandbox: Sandbox, recipe: str) -> None:
    """Only dev has a Kafka, so every other env stops before the first call."""
    flags = ["--yes"] if recipe == "padd-kafka-up" else []
    result = run_chain(chain_sandbox, recipe, "stage", *flags)
    assert result.returncode == 1
    assert "only dev has a Kafka root, got 'stage'" in result.stderr
    assert not steps(chain_sandbox)


@pytest.mark.parametrize("cluster", ["padc", "padd"])
def test_chain_recipes_need_both_kubeconfigs(chain_sandbox: Sandbox, cluster: str) -> None:
    """A missing kubeconfig stops padd-kafka-up before the paid apply."""
    (chain_sandbox.cfg / f"kubeconfig-{cluster}-dev.yaml").unlink()
    result = run_chain(chain_sandbox, "padd-kafka-up", "dev", "--yes")
    assert result.returncode == 1
    assert f"run just {cluster}-use-kubeconfig dev" in result.stderr
    assert not steps(chain_sandbox)


def test_kafka_up_needs_yes(chain_sandbox: Sandbox) -> None:
    """Without --yes the recipe prints the price and calls nothing."""
    result = run_chain(chain_sandbox, "padd-kafka-up", "dev")
    assert result.returncode == 1
    assert PRICE in result.stdout
    assert "--yes" in result.stderr
    assert not steps(chain_sandbox)


@pytest.mark.parametrize("flags", [("--yess",), ("--yes", "--issue"), ("--yes", "--issue", "abc")])
def test_kafka_up_refuses_wrong_flags(chain_sandbox: Sandbox, flags: tuple[str, ...]) -> None:
    """An unknown flag or an issue without a number stops the recipe before the first call."""
    result = run_chain(chain_sandbox, "padd-kafka-up", "dev", *flags)
    assert result.returncode == 1
    assert "usage: just padd-kafka-up dev --yes [--issue <number>]" in result.stderr
    assert not steps(chain_sandbox)


def test_kafka_up_needs_flux(chain_sandbox: Sandbox) -> None:
    """A missing flux stops the recipe before the paid apply."""
    (chain_sandbox.root / "flux").unlink()
    if shutil.which("flux"):
        pytest.skip("the host has flux")
    result = run_chain(chain_sandbox, "padd-kafka-up", "dev", "--yes")
    assert result.returncode == 1
    assert "flux not found" in result.stderr
    assert not steps(chain_sandbox)


def reconcile_call(sandbox: Sandbox) -> str:
    """Return the flux call of both recipes. It clears the failure count and waits longer than the HelmRelease does."""
    padd = sandbox.cfg / "kubeconfig-padd-dev.yaml"
    return f"flux --kubeconfig {padd} reconcile helmrelease integration -n integration --reset --timeout=21m"


def test_kafka_up_runs_in_order(chain_sandbox: Sandbox) -> None:
    """The recipe runs its steps in the order of the design, and gives each cluster only its own names."""
    result = run_chain(chain_sandbox, "padd-kafka-up", "dev", "--yes", "--issue", "105", HEALTH_POLLS="2")
    assert result.returncode == 0, result.stderr
    assert_in_order(
        chain_sandbox.log,
        f"kubectl padd -n integration get externalsecrets.external-secrets.io {INTEGRATION_SECRETS}",
        f"kubectl padc -n srdp get externalsecrets.external-secrets.io {DATA_SECRETS}",
        "tofu dev-kafka plan",
        "srdp.setup.plan_guard",
        "tofu dev-kafka apply",
        "tofu dev-kafka output -raw kafka_port",
        f"kubectl padd -n integration annotate externalsecrets.external-secrets.io {INTEGRATION_SECRETS} force-sync=",
        f"kubectl padc -n srdp annotate externalsecrets.external-secrets.io {DATA_SECRETS} force-sync=",
        "kubectl padd -n integration get secrets -o name",
        "kubectl padc -n srdp get secrets -o name",
        "kubectl padd -n integration apply -f -",
        reconcile_call(chain_sandbox),
        "kubectl padd -n integration rollout restart deployment/kafka-connect deployment/uc3 deployment/camel-soap",
        "kubectl padd -n integration exec deploy/kafka-connect -- bash /usr/local/lib/kafka-connect/health.sh",
        "kubectl padd -n integration rollout status deployment/kafka-connect --timeout=300s",
        "kubectl padd -n integration rollout status deployment/uc3 --timeout=300s",
        "kubectl padd -n integration rollout status deployment/camel-soap --timeout=300s",
        f"kubectl padc -n srdp exec deploy/{HR_DEPLOYMENT} -c dagster-user-deployments -- python -m seed cdc-reset",
        f"kubectl padc -n srdp rollout restart deployment/{HR_DEPLOYMENT}",
        f"kubectl padc -n srdp rollout status deployment/{HR_DEPLOYMENT}",
        "gh issue comment 105 --body",
    )
    assert sum("health.sh" in line for line in chain_sandbox.log) == 3
    comment = next(line for line in chain_sandbox.log if line.startswith("gh "))
    assert PRICE in comment
    assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC", comment)
    manifest = yaml.safe_load((chain_sandbox.root / "log.manifest").read_text())
    assert (manifest["kind"], manifest["metadata"]) == (
        "ConfigMap",
        {"name": "integration-kafka-replicas", "namespace": "integration"},
    )
    assert yaml.safe_load(manifest["data"]["values.yaml"]) == {
        "kafkaConnect": {"replicas": 1},
        "uc3": {"replicas": 1},
        "camelSoap": {"replicas": 1},
    }


def test_kafka_up_without_issue_is_silent(chain_sandbox: Sandbox) -> None:
    """Without --issue the recipe does not call gh."""
    result = run_chain(chain_sandbox, "padd-kafka-up", "dev", "--yes")
    assert result.returncode == 0, result.stderr
    assert not has_call(chain_sandbox, "gh ")


def test_kafka_up_needs_the_port_output(chain_sandbox: Sandbox) -> None:
    """A missing output kafka_port of integration/envs/dev stops the recipe before the paid apply."""
    result = run_chain(chain_sandbox, "padd-kafka-up", "dev", "--yes", PADD_PORT="")
    assert result.returncode == 1
    assert "cannot read the output kafka_port of integration/envs/dev" in result.stderr
    assert not has_call(chain_sandbox, "tofu dev-kafka")


@pytest.mark.parametrize("cluster", ["padd -n integration", "padc -n srdp"])
def test_kafka_up_reads_secrets_before_apply(chain_sandbox: Sandbox, cluster: str) -> None:
    """A missing ExternalSecret or a dead API of either cluster stops the recipe before it costs money."""
    result = run_chain(
        chain_sandbox,
        "padd-kafka-up",
        "dev",
        "--yes",
        KUBECTL_FAIL=f"{cluster} get externalsecrets.external-secrets.io",
    )
    assert result.returncode == 1
    assert "cannot read the ExternalSecrets of Kafka" in result.stderr
    assert "Nothing was changed" in result.stderr
    assert "Kafka may be on" not in result.stderr
    assert not has_call(chain_sandbox, "tofu dev-kafka")
    assert not has_call(chain_sandbox, "annotate")


@pytest.mark.parametrize("port", ["20185", "", "null"])
def test_kafka_up_stops_on_port_mismatch(chain_sandbox: Sandbox, port: str) -> None:
    """Another port, or no port, stops the recipe before it changes a cluster, and says that Kafka costs money."""
    result = run_chain(chain_sandbox, "padd-kafka-up", "dev", "--yes", KAFKA_PORT=port)
    assert result.returncode == 1
    assert "20184" in result.stderr
    assert "just padd-kafka-down dev" in result.stderr
    assert not has_call(chain_sandbox, "annotate")


@pytest.mark.parametrize(
    ("failure", "message", "absent"),
    [
        ({"TOFU_FAIL": "dev-kafka apply"}, "Kafka may be on", "annotate"),
        ({"GUARD_FAIL": "1"}, "Kafka may be on", "tofu dev-kafka apply"),
        ({"KUBECTL_FAIL": "padc -n srdp annotate"}, "stub kubectl failure", "flux "),
        ({"KUBECTL_FAIL": "get secrets"}, "stub kubectl failure", "flux "),
        ({"MISSING_SECRET": "kafka-uc3"}, "kafka-uc3 is not synced", "flux "),
        ({"MISSING_SECRET": "kafka-lineage"}, "kafka-lineage is not synced", "flux "),
        ({"MISSING_SECRET": "kafka-subscriber"}, "kafka-subscriber is not synced", "flux "),
        ({"STALE_SECRETS": "1"}, "kafka-cdc-connect is not synced", "flux "),
        ({"KUBECTL_FAIL": "apply -f -"}, "stub kubectl failure", "flux "),
        ({"FLUX_FAIL": "1"}, "stub flux failure", "health.sh"),
        ({"KUBECTL_FAIL": "padd -n integration rollout restart"}, "stub kubectl failure", "health.sh"),
        ({"HEALTH_POLLS": "99999"}, "hr-source-cdc does not run", "cdc-reset"),
        ({"KUBECTL_FAIL": "rollout status deployment/kafka-connect"}, "kafka-connect does not run", "cdc-reset"),
        ({"KUBECTL_FAIL": "rollout status deployment/uc3"}, "uc3 does not run", "cdc-reset"),
        ({"KUBECTL_FAIL": "rollout status deployment/camel-soap"}, "camel-soap does not run", "cdc-reset"),
        ({"KUBECTL_FAIL": "padc -n srdp rollout restart"}, "stub kubectl failure", "padc -n srdp rollout status"),
        ({"KUBECTL_FAIL": "padc -n srdp rollout status"}, "stub kubectl failure", "gh "),
        ({"GH_FAIL": "1"}, "stub gh failure", None),
    ],
)
def test_kafka_up_stops_on_each_failure(
    chain_sandbox: Sandbox, failure: dict[str, str], message: str, absent: str | None
) -> None:
    """A failed step stops the recipe before the next step, and the recipe says that Kafka may cost money."""
    limits = {"PADD_KAFKA_SECRETS_TIMEOUT": "0", "PADD_KAFKA_CONNECT_TIMEOUT": "0"}
    result = run_chain(chain_sandbox, "padd-kafka-up", "dev", "--yes", "--issue", "105", **limits, **failure)
    assert result.returncode != 0
    assert message in result.stderr
    assert f"Kafka may be on and cost EUR {PRICE} per month" in result.stderr
    assert "Kafka of dev is on" not in result.stdout
    assert absent is None or not has_call(chain_sandbox, absent)


def test_kafka_up_stops_when_reset_fails(chain_sandbox: Sandbox) -> None:
    """A failed reset exits 1 and leaves hr in the mode that it has."""
    result = run_chain(chain_sandbox, "padd-kafka-up", "dev", "--yes", KUBECTL_FAIL="cdc-reset")
    assert result.returncode == 1
    assert "hr is not restarted" in result.stderr
    assert not has_call(chain_sandbox, f"rollout restart deployment/{HR_DEPLOYMENT}")


def test_kafka_down_runs_in_order(chain_sandbox: Sandbox) -> None:
    """The recipe drops the slot before the destroy and deletes the Secrets after it."""
    result = run_chain(chain_sandbox, "padd-kafka-down", "dev", KAFKA_STATE=KAFKA_RESOURCE, POD_POLLS="2")
    assert result.returncode == 0, result.stderr
    assert_in_order(
        chain_sandbox.log,
        "kubectl padd -n integration delete configmap integration-kafka-replicas --ignore-not-found",
        reconcile_call(chain_sandbox),
        "kubectl padd -n integration get pods -l app=kafka-connect",
        "kubectl padd -n integration apply -f -",
        SLOT_SQL,
        "tofu dev-kafka destroy -input=false -auto-approve",
        f"kubectl padd -n integration delete secrets {INTEGRATION_SECRETS} --ignore-not-found",
        f"kubectl padc -n srdp delete secrets {DATA_SECRETS} --ignore-not-found",
        f"kubectl padc -n srdp rollout restart deployment/{HR_DEPLOYMENT}",
        f"kubectl padc -n srdp rollout status deployment/{HR_DEPLOYMENT}",
        "tofu dev state list",
    )
    assert sum("app=kafka-connect" in line for line in chain_sandbox.log) == 3
    assert "module.cluster.ovh_cloud_kube.this" in result.stdout


def test_kafka_down_goes_on_without_flux(chain_sandbox: Sandbox) -> None:
    """A failed reconcile is a warning: without a kafka-connect pod the recipe still destroys the paid Kafka."""
    result = run_chain(
        chain_sandbox, "padd-kafka-down", "dev", KAFKA_STATE=KAFKA_RESOURCE, FLUX_FAIL="1", POD_POLLS="1"
    )
    assert result.returncode == 0, result.stderr
    assert "WARNING: Flux did not reconcile the HelmRelease integration" in result.stderr
    assert_in_order(chain_sandbox.log, "get pods -l app=kafka-connect", SLOT_SQL, "tofu dev-kafka destroy")


def test_kafka_down_without_flux_stops_on_pod(chain_sandbox: Sandbox) -> None:
    """After a failed reconcile, a pod that stays stops the recipe before the slot drop and names the runbook."""
    env = {"KAFKA_STATE": KAFKA_RESOURCE, "FLUX_FAIL": "1", "POD_POLLS": "99999", "PADD_KAFKA_DOWN_TIMEOUT": "0"}
    result = run_chain(chain_sandbox, "padd-kafka-down", "dev", **env)
    assert result.returncode == 1
    assert "a pod of kafka-connect is still present" in result.stderr
    assert '"Remove Kafka by hand" in docs/06-deployment.md' in result.stderr
    assert "Kafka may still be on" in result.stderr
    assert not has_call(chain_sandbox, "padd-kafka-slot")
    assert not has_call(chain_sandbox, "destroy")


def test_kafka_down_names_a_real_section() -> None:
    """The section that the message of padd-kafka-down names is in the runbook."""
    assert "\n#### Remove Kafka by hand\n" in (REPO_ROOT / "docs" / "06-deployment.md").read_text()


def test_kafka_down_slot_pod_reads_secrets(chain_sandbox: Sandbox) -> None:
    """The pod connects as hr_cdc over verified TLS, and its password comes from a Secret reference."""
    result = run_chain(chain_sandbox, "padd-kafka-down", "dev", KAFKA_STATE=KAFKA_RESOURCE)
    assert result.returncode == 0, result.stderr
    pod = yaml.safe_load((chain_sandbox.root / "log.manifest").read_text())
    (container,) = pod["spec"]["containers"]
    env = {e["name"]: e.get("value") or tuple(e["valueFrom"]["secretKeyRef"].values()) for e in container["env"]}
    assert env == {
        "PGHOST": ("integration-db", "PGHOST"),
        "PGPORT": ("integration-db", "PGPORT"),
        "PGPASSWORD": ("integration-db", "HR_CDC_PASSWORD"),
        "PGUSER": "hr_cdc",
        "PGDATABASE": "hr",
        "PGSSLMODE": "verify-full",
        "PGSSLROOTCERT": "/etc/pg/ca.crt",
    }
    assert pod["metadata"]["namespace"] == "integration"
    assert "wbitt/network-multitool" in container["image"]
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert "kubectl padd -n integration delete pod padd-kafka-slot --ignore-not-found" in chain_sandbox.log


def test_kafka_down_twice_is_quiet(chain_sandbox: Sandbox) -> None:
    """With an empty state the recipe skips the destroy and still removes what may be left."""
    result = run_chain(chain_sandbox, "padd-kafka-down", "dev")
    assert result.returncode == 0, result.stderr
    assert not has_call(chain_sandbox, "destroy")
    deletes = [line for line in chain_sandbox.log if " delete " in line]
    assert len(deletes) >= 3
    assert all("--ignore-not-found" in line for line in deletes)


def test_kafka_down_goes_on_without_state(chain_sandbox: Sandbox) -> None:
    """A Kafka that never existed has no state file, and that is the same as an empty state."""
    result = run_chain(chain_sandbox, "padd-kafka-down", "dev", KAFKA_STATE_MISSING="1")
    assert result.returncode == 0, result.stderr
    assert not has_call(chain_sandbox, "destroy")


def test_kafka_down_slot_pod_has_resources(chain_sandbox: Sandbox) -> None:
    """The bare pod sets requests and limits, so a ResourceQuota accepts it."""
    result = run_chain(chain_sandbox, "padd-kafka-down", "dev", KAFKA_STATE=KAFKA_RESOURCE)
    assert result.returncode == 0, result.stderr
    pod = yaml.safe_load((chain_sandbox.root / "log.manifest").read_text())
    (container,) = pod["spec"]["containers"]
    assert missing_resources(container) == []


@pytest.mark.parametrize("step", ["apply -f -", "wait --for=condition=Ready", "exec padd-kafka-slot"])
def test_kafka_down_stops_when_slot_drop_fails(chain_sandbox: Sandbox, step: str) -> None:
    """A pod or a query that fails stops the recipe before the destroy, and the recipe prints the SQL."""
    result = run_chain(chain_sandbox, "padd-kafka-down", "dev", KAFKA_STATE=KAFKA_RESOURCE, KUBECTL_FAIL=step)
    assert result.returncode == 1
    assert SLOT_SQL in result.stderr
    assert not has_call(chain_sandbox, "destroy")
    assert not has_call(chain_sandbox, "delete secrets")


def test_kafka_down_stops_on_unreadable_state(chain_sandbox: Sandbox) -> None:
    """An unreadable state never reads as an empty state, so nothing changes."""
    result = run_chain(chain_sandbox, "padd-kafka-down", "dev", TOFU_FAIL="dev-kafka state")
    assert result.returncode == 1
    assert "cannot read the state of integration/envs/dev-kafka, nothing was changed" in result.stderr
    assert not has_call(chain_sandbox, "kubectl ")
    assert not has_call(chain_sandbox, "destroy")


@pytest.mark.parametrize(
    ("failure", "message", "absent"),
    [
        ({"KUBECTL_FAIL": "delete configmap"}, "stub kubectl failure", "flux "),
        ({"KUBECTL_FAIL": "app=kafka-connect"}, "stub kubectl failure", "destroy"),
        ({"POD_POLLS": "99999"}, "a pod of kafka-connect is still present", "padd-kafka-slot"),
        ({"TOFU_FAIL": "dev-kafka destroy"}, "Kafka may still be on", "delete secrets"),
        ({"KUBECTL_FAIL": "padd -n integration delete secrets"}, "stub kubectl failure", "rollout restart"),
        ({"KUBECTL_FAIL": "padc -n srdp delete secrets"}, "stub kubectl failure", "rollout restart"),
        ({"KUBECTL_FAIL": "rollout restart"}, "stub kubectl failure", "rollout status"),
        ({"KUBECTL_FAIL": "rollout status"}, "stub kubectl failure", "tofu dev state"),
        ({"TOFU_FAIL": "dev state"}, "Error: stub", None),
    ],
)
def test_kafka_down_stops_on_each_failure(
    chain_sandbox: Sandbox, failure: dict[str, str], message: str, absent: str | None
) -> None:
    """A failed step stops the recipe before the next step."""
    env = {"KAFKA_STATE": KAFKA_RESOURCE, "PADD_KAFKA_DOWN_TIMEOUT": "0", **failure}
    result = run_chain(chain_sandbox, "padd-kafka-down", "dev", **env)
    assert result.returncode != 0
    assert message in result.stderr
    assert absent is None or not has_call(chain_sandbox, absent)
    # After the destroy the warning about the price would be wrong.
    destroyed = has_call(chain_sandbox, "destroy") and "destroy" not in str(failure)
    assert ("Kafka may still be on" in result.stderr) is not destroyed


def test_kafka_secret_names_match_manifests(chain_sandbox: Sandbox) -> None:
    """The recipes name every ExternalSecret kafka-* of both clusters."""
    result = run_chain(chain_sandbox, "padd-kafka-down", "dev")
    assert result.returncode == 0, result.stderr
    gitops = REPO_ROOT / "deploy" / "gitops"
    for cluster, path in (
        ("padd -n integration", gitops / "clusters/ovhcloud/integration-dev/apps/externalsecret-kafka.yaml"),
        ("padc -n srdp", gitops / "srdp/ovhcloud/externalsecrets.yaml"),
    ):
        names = {doc["metadata"]["name"] for doc in yaml.safe_load_all(path.read_text())}
        (line,) = [line for line in chain_sandbox.log if f"kubectl {cluster} delete secrets " in line]
        deleted = line.split(" delete secrets ")[1].removesuffix(" --ignore-not-found").split()
        assert set(deleted) == {name for name in names if name.startswith("kafka-")}


@pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")
def test_hr_deployment_name_matches_chart(chain_sandbox: Sandbox) -> None:
    """The Deployment and the container that the recipes use are in the chart with the values of pad C."""
    result = run_chain(chain_sandbox, "padd-kafka-up", "dev", "--yes")
    assert result.returncode == 0, result.stderr
    (line,) = [line for line in chain_sandbox.log if "cdc-reset" in line]
    name, container = re.search(r"exec deploy/(\S+) -c (\S+) ", line).groups()
    deployment = find(render(*PADC_FILES, set_values=PADC_SCALARS), "Deployment", name)
    assert container in {c["name"] for c in deployment["spec"]["template"]["spec"]["containers"]}


def verify_log(*timestamps: int) -> str:
    """Return a log of kafka-verify, which always ends with a time-out error."""
    lines = [f"CreateTime:{timestamp}" for timestamp in timestamps]
    return "\n".join([*lines, "org.apache.kafka.common.errors.TimeoutException", f"Processed {len(lines)} messages"])


def test_soap_send_uses_both_cronjobs(chain_sandbox: Sandbox) -> None:
    """The recipe waits for camel-soap, sends, and then reads the topic."""
    log = verify_log(CREATED_MS - 3_600_000, CREATED_MS + 1)
    result = run_chain(chain_sandbox, "padd-soap-send", "dev", VERIFY_LOG=log, JOB_POLLS="1")
    assert result.returncode == 0, result.stderr
    assert str(CREATED_MS + 1) in result.stdout
    assert_in_order(
        chain_sandbox.log,
        "wait --for=jsonpath={.status.readyReplicas}=1 deployment/camel-soap",
        "kubectl padd -n integration create job --from=cronjob/soap-stub soap-send-",
        "kubectl padd -n integration get job soap-send-",
        "kubectl padd -n integration create job --from=cronjob/kafka-verify soap-verify-",
        "kubectl padd -n integration get job soap-verify-",
        "kubectl padd -n integration logs job/soap-verify-",
    )


@pytest.mark.parametrize(
    ("timestamps", "code"),
    [
        ((), 1),
        ((CREATED_MS - SKEW_MS - 1,), 1),
        ((CREATED_MS - SKEW_MS,), 0),
        # A time in seconds is far below a time in milliseconds.
        ((CREATED_MS // 1000 + 60,), 1),
        # The order in the log does not matter.
        ((CREATED_MS + 1, CREATED_MS - 3_600_000), 0),
    ],
)
def test_soap_send_needs_a_new_message(chain_sandbox: Sandbox, timestamps: tuple[int, ...], code: int) -> None:
    """Both jobs exit 0 without a new message, so only the timestamp decides."""
    result = run_chain(chain_sandbox, "padd-soap-send", "dev", VERIFY_LOG=verify_log(*timestamps))
    assert result.returncode == code, result.stderr
    if code:
        assert "no new message on srdp.hr.contract.changed" in result.stderr


@pytest.mark.parametrize(
    ("failure", "message", "absent"),
    [
        ({"KUBECTL_FAIL": "deployment/camel-soap"}, "camel-soap is not ready", "create job"),
        ({"KUBECTL_FAIL": "cronjob/soap-stub"}, "stub kubectl failure", "cronjob/kafka-verify"),
        ({"CREATED": ""}, "has no creation time", "cronjob/kafka-verify"),
        ({"JOB_STATE": "Failed"}, "failed, read its log", "cronjob/kafka-verify"),
        ({"JOB_STATE": ""}, "is not complete after 0 seconds", "cronjob/kafka-verify"),
        ({"KUBECTL_FAIL": "get job soap-send"}, "stub kubectl failure", "cronjob/kafka-verify"),
        ({"KUBECTL_FAIL": "get job soap-verify"}, "stub kubectl failure", " logs "),
        ({"KUBECTL_FAIL": " logs "}, "stub kubectl failure", None),
    ],
)
def test_soap_send_stops_on_each_failure(
    chain_sandbox: Sandbox, failure: dict[str, str], message: str, absent: str | None
) -> None:
    """A failed step stops the recipe, also when an old log would pass."""
    env = {"VERIFY_LOG": verify_log(CREATED_MS + 1), "PADD_JOB_TIMEOUT": "0", **failure}
    result = run_chain(chain_sandbox, "padd-soap-send", "dev", **env)
    assert result.returncode != 0
    assert message in result.stderr
    assert absent is None or not has_call(chain_sandbox, absent)


def test_uc3_replay_starts_job_from_cronjob(chain_sandbox: Sandbox) -> None:
    """The recipe starts one Job from the CronJob and waits until it is complete."""
    result = run_chain(chain_sandbox, "padd-uc3-replay", "dev", JOB_POLLS="2")
    assert result.returncode == 0, result.stderr
    assert_in_order(
        chain_sandbox.log,
        "kubectl padd -n integration create job --from=cronjob/uc3-replay uc3-replay-",
        "kubectl padd -n integration get job uc3-replay-",
    )
    assert sum(" get job " in line for line in chain_sandbox.log) == 3


@pytest.mark.parametrize(
    ("state", "message"), [("Failed", "failed, read its log"), ("", "is not complete after 0 seconds")]
)
def test_uc3_replay_fails_with_its_job(chain_sandbox: Sandbox, state: str, message: str) -> None:
    """A Job that fails or does not end fails the recipe."""
    result = run_chain(chain_sandbox, "padd-uc3-replay", "dev", JOB_STATE=state, PADD_JOB_TIMEOUT="0")
    assert result.returncode == 1
    assert re.search(rf"job uc3-replay-\d+ {message}", result.stderr)


def test_uc3_check_reports_new_file(chain_sandbox: Sandbox) -> None:
    """The recipe checks both clients, lists the files, changes the source, and waits for a new file with its done file."""
    result = run_chain(chain_sandbox, "padd-uc3-check", "dev")
    assert result.returncode == 0, result.stderr
    assert_in_order(
        chain_sandbox.log,
        "wait --for=jsonpath={.status.readyReplicas}=1 deployment/kafka-connect --timeout=60s",
        "wait --for=jsonpath={.status.readyReplicas}=1 deployment/uc3 --timeout=60s",
        "kubectl padd -n integration exec deploy/uc3-sftp-receiver -- ls -1 /srv/sftp/upload/hr",
        f"kubectl padc -n srdp exec deploy/{HR_DEPLOYMENT} -c dagster-user-deployments -- python -m seed cdc-toggle",
        "ls -1 /srv/sftp/upload/hr",
        "ls -1 /srv/sftp/upload/hr",
        "wc -l /srv/sftp/upload/hr/new.csv",
    )
    assert "new.csv" in result.stdout
    assert "213" in result.stdout
    assert "old.csv" not in result.stdout


@pytest.mark.parametrize(
    ("failure", "message", "absent"),
    [
        (
            {"KUBECTL_FAIL": "=1 deployment/kafka-connect"},
            "kafka-connect is not ready, the source was not",
            "cdc-toggle",
        ),
        ({"KUBECTL_FAIL": "=1 deployment/uc3"}, "uc3 is not ready, the source was not changed", "cdc-toggle"),
        ({"KUBECTL_FAIL": " ls -1 "}, "stub kubectl failure", "cdc-toggle"),
        ({"KUBECTL_FAIL": "cdc-toggle"}, "stub kubectl failure", "wc -l"),
        # The .csv is there, but its .done file never comes.
        ({"DONE_POLL": "99999"}, "no new .csv with a .done after 0 seconds", "wc -l"),
        ({"KUBECTL_FAIL": " wc -l ", "DONE_POLL": "1"}, "stub kubectl failure", None),
    ],
)
def test_uc3_check_stops_on_each_failure(
    chain_sandbox: Sandbox, failure: dict[str, str], message: str, absent: str | None
) -> None:
    """A failed call or a file without a done file fails the recipe."""
    result = run_chain(chain_sandbox, "padd-uc3-check", "dev", PADD_UC3_CHECK_TIMEOUT="0", **failure)
    assert result.returncode != 0
    assert message in result.stderr
    assert absent is None or not has_call(chain_sandbox, absent)


# Base64 of kafka.example.org:20184.
BOOTSTRAP_B64 = "a2Fma2EuZXhhbXBsZS5vcmc6MjAxODQ="


@pytest.mark.parametrize(
    ("secret", "expected"),
    [(f"kafka-verify={BOOTSTRAP_B64}", '"kafka_bootstrap":"kafka.example.org:20184"'), ("", '"kafka_bootstrap":null')],
)
def test_netcheck_reads_kafka_bootstrap(chain_sandbox: Sandbox, secret: str, expected: str) -> None:
    """The targets hold the bootstrap of the Secret, or null while Kafka is off."""
    result = run_chain(chain_sandbox, "padd-netcheck", "dev", VERIFY_REPLY=secret)
    assert result.returncode == 0, result.stderr
    (line,) = [line for line in chain_sandbox.log if "srdp.setup.padd_netcheck" in line]
    assert expected in line
    assert ("the Kafka checks are skipped" in result.stdout) is not bool(secret)
    pod = yaml.safe_load((chain_sandbox.root / "log.manifest").read_text())
    volume = next(v["secret"] for v in pod["spec"]["volumes"] if v["name"] == "kafka")
    assert (volume["secretName"], volume["optional"]) == ("kafka-verify", True)
    mounts = {m["name"]: m["mountPath"] for m in pod["spec"]["containers"][0]["volumeMounts"]}
    assert mounts["kafka"] == "/etc/kafka"


def test_netcheck_pod_has_resources(chain_sandbox: Sandbox) -> None:
    """The bare pod sets requests and limits, so a ResourceQuota accepts it."""
    result = run_chain(chain_sandbox, "padd-netcheck", "dev")
    assert result.returncode == 0, result.stderr
    pod = yaml.safe_load((chain_sandbox.root / "log.manifest").read_text())
    (container,) = pod["spec"]["containers"]
    assert missing_resources(container) == []


def test_netcheck_stops_on_empty_bootstrap(chain_sandbox: Sandbox) -> None:
    """A Secret without a bootstrap is an error, because Kafka is on and the check would be skipped."""
    result = run_chain(chain_sandbox, "padd-netcheck", "dev", VERIFY_REPLY="kafka-verify=")
    assert result.returncode == 1
    assert "kafka-verify has no bootstrap" in result.stderr
    assert not has_call(chain_sandbox, "srdp.setup.padd_netcheck")
