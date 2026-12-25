# SPDX-License-Identifier: MPL-2.0
"""Check the recipes of the integration layer with stub tools, offline."""

import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml
from tests.conftest import Postgres, docker
from tests.deploy.test_justfile_azure import (
    DOMAIN,
    EXTERNALSECRETS_APPLY,
    JUST,
    JUSTFILE,
    OUTPUTS,
    REPO_ROOT,
    Stubs,
    clear_outputs,
    config_dir,
    first_index,
    kubeconfig_path,
    read_log,
    run_ok,
    run_recipe,
    show_recipe,
    stubs,
    write_stub,
)

__all__ = ["stubs"]

pytestmark = pytest.mark.skipif(JUST is None, reason="just is not installed")

ROLE_JOB = REPO_ROOT / "deploy" / "kubernetes" / "integration-in-cluster" / "hr-cdc-role-job.yaml"
PADC_VALUES = REPO_ROOT / "deploy" / "kubernetes" / "srdp-chart" / "values-padc.yaml"
INTEGRATION_CHART = REPO_ROOT / "deploy" / "kubernetes" / "integration-chart"
INTEGRATION_VALUES = "deploy/kubernetes/integration-in-cluster/values.yaml"
UP = "azure-integration-up"
SWITCH = "TF_VAR_integration_enabled="
PLATFORM_VERSION = "0.1.0-rc.9"
KEY_READS = 3
ROLE_JOB_APPLY = f"kubectl apply -f {ROLE_JOB.relative_to(REPO_ROOT)}"
STRIMZI_INSTALL = "helm upgrade --install strimzi oci://quay.io/strimzi-helm/strimzi-kafka-operator --version 1.4.0"
CHART_INSTALL = "helm upgrade --install integration "
HR = "srdp-dagster-user-deployments-hr"
SEED = f"exec deploy/{HR} -c dagster-user-deployments -- python -m seed"
KAFKA_SECRETS = ("kafka-cdc-reader", "kafka-publisher", "kafka-lineage", "kafka-subscriber")
CLEANUP_WARNING = "integration layer cleanup incomplete, tofu destroy goes on"
STALE_KUBECONFIG = "/nonexistent/other-cluster.yaml"
GATEWAY_URL = "http://127.0.0.1:18082"
FORWARD = "kubectl port-forward --namespace integration svc/gravitee-apim-gateway 18082:82"
FORWARD_ENDED = "port-forward ended"
SET_STARTED = "testset SRDP_DOMAIN="
SOAP_SEND = "kubectl -n integration create job --from=cronjob/soap-stub soap-send-"
SOAP_VERIFY = "kubectl -n integration create job --from=cronjob/kafka-verify soap-verify-"
# The stub gives every Job the creation time 2026-12-24T20:00:00Z.
JOB_CREATED_MS = 1798142400000
FORWARD_WAIT_SECONDS = 60
CLIENT_SECRET = "uc3-secret-example"  # noqa: S105  # synthetic value
ACCOUNTS = f"CLIENT_ID_UC3=uc3-example\nCLIENT_SECRET_UC3={CLIENT_SECRET}\n"
SECRETS_CHECK = "secrets-check"
COST_WARNING = "node pool may be on and costs money"
WAL_LEVEL = "azurerm_postgresql_flexible_server_configuration.wal_level[0]"
SERVER = "azurerm_postgresql_flexible_server.main"
STATE_RM = "tofu -chdir=deploy/opentofu/azure state rm"
DESTROY = "destroy -auto-approve"
STATE_WARNING = "cannot take wal_level out of the state"

# Answers the calls of the integration layer, and leaves every other call to the stub of the lakehouse.
KUBECTL = r"""
echo "$KUBECONFIG" >> "$STUB_KUBECONFIGS"
own() { echo "kubectl $*" >> "$STUB_LOG"; }
crd() { echo "customresourcedefinition.apiextensions.k8s.io/$1"; }
# secret_key NAME KEY: the Secret holds the new key only after STUB_KEY_READS reads.
secret_key() {
  n=$(($(cat "$STUB_DIR/reads-$1" 2>/dev/null || echo 0) + 1)); echo "$n" > "$STUB_DIR/reads-$1"
  if [ "$n" -gt "${STUB_KEY_READS:-0}" ]; then echo "{\"data\":{\"password\":\"b2xk\",\"$2\":\"c2VjcmV0LXZhbHVl\"}}"
  else echo '{"data":{"password":"b2xk"}}'; fi
}
if [ -n "$STUB_CLUSTER_DOWN" ]; then own "$@"; echo "no route to the cluster" >&2; exit 1; fi
case "$*" in
  *"get kafka srdp-kafka"*) own "$@"
    if [ -n "$STUB_KAFKA_NOT_READY" ]; then echo '{"metadata":{"generation":2},"status":{"observedGeneration":2}}'
    else echo "{\"metadata\":{\"generation\":2},\"status\":{\"observedGeneration\":${STUB_KAFKA_OBSERVED:-2},\"conditions\":[{\"type\":\"Ready\",\"status\":\"True\"}]}}"; fi ;;
  *"get crd"*) own "$@"
    crd externalsecrets.external-secrets.io; crd secretstores.external-secrets.io
    if [ -z "$STUB_NO_KAFKA_CRDS" ]; then
      for kind in kafkas kafkanodepools kafkatopics kafkausers; do crd "$kind.kafka.strimzi.io"; done
    fi ;;
  *"get secret srdp-hr-source"*) own "$@"; secret_key srdp-hr-source cdc-password ;;
  *"get secret srdp-gravitee"*) own "$@"; secret_key srdp-gravitee properties-encryption-secret ;;
  *"get pv"*"-o json"*) own "$@"
    if [ -f "$STUB_DIR/pvs.json" ]; then cat "$STUB_DIR/pvs.json"; else echo '{"items":[]}'; fi ;;
  *"get pv"*"-o name"*) own "$@"
    # STUB_PV_FAILURES reads fail, and each of them takes 60 seconds on the clock of STUB_CLOCK.
    n=$(($(cat "$STUB_DIR/pv-reads" 2>/dev/null || echo 0) + 1)); echo "$n" > "$STUB_DIR/pv-reads"
    if [ "$n" -le "${STUB_PV_FAILURES:-0}" ]; then echo 60 >> "$STUB_DIR/clock"; echo "no route to the cluster" >&2; exit 1; fi
    if [ -f "$STUB_DIR/pvs-left" ]; then cat "$STUB_DIR/pvs-left"; fi ;;
  "delete secret "*) own "$@"; if [ -n "$STUB_DELETE_FAILS" ]; then echo "example refusal" >&2; exit 1; fi ;;
  *"delete kafka"*) own "$@"; if [ -n "$STUB_KAFKA_STUCK" ]; then echo "timed out" >&2; exit 1; fi ;;
  *"get kafkatopics.kafka.strimzi.io"*"-o name"*) own "$@"; echo kafkatopic.kafka.strimzi.io/stuck-topic ;;
  port-forward*) own "$@"
    if [ -n "$STUB_FORWARD_REFUSED" ]; then echo "address already in use" >&2; exit 1; fi
    trap 'echo "port-forward ended" >> "$STUB_LOG"; exit 0' TERM
    if [ -z "$STUB_FORWARD_SILENT" ]; then echo "Forwarding from 127.0.0.1:18082 -> 8082"; fi
    # The pause of the stub folder does not wait, so take the one of the system. The limit of 60 s ends a forward that a recipe forgets.
    n=0
    until [ -f "$STUB_DIR/drop-forward" ] || [ "$n" -ge 600 ]; do PATH=/usr/bin:/bin sleep 0.1; n=$((n + 1)); done
    echo "lost connection to pod" >&2; exit 1 ;;
  *"create job"*) own "$@"; printf '%s' "2026-12-24T20:00:00Z" ;;
  *"get job "*) own "$@"; echo "${STUB_JOB_STATE-Complete}" ;;
  *"logs job/soap-verify"*) own "$@"; echo "CreateTime:${STUB_EVENT_MS-1798142400001}" ;;
  *health.sh*) own "$@"; if [ -n "$STUB_CONNECT_BROKEN" ]; then echo "connector FAILED"; exit 1; fi ;;
  "apply -k "*) own "$@"; if [ -f "$3/gravitee.yaml" ]; then sed "s/^/gravitee-manifest: /" "$3/gravitee.yaml" >> "$STUB_LOG"; fi ;;
  *) exec "$(dirname "$0")/kubectl-lakehouse" "$@" ;;
esac
"""
# Bash reads this file at its start. Time passes only in the clock file, so the speed of the machine plays no part.
STUB_CLOCK = r"""
sleep() { echo "$1" >> "$STUB_DIR/clock"; SECONDS="$(awk '{ total += $1 } END { print total }' "$STUB_DIR/clock")"; }
"""
HELM = r"""
echo "$KUBECONFIG" >> "$STUB_KUBECONFIGS"
case "$1 $2" in
  "template gravitee") echo "rendered by helm template" ;;
  package*) grep platform-release-tag "$2/values.yaml" | sed "s/^ */package-tag: /" >> "$STUB_LOG" ;;
esac
exec "$(dirname "$0")/helm-lakehouse" "$@"
"""
UV = r"""
case "$*" in
  *"cluster_integration_secrets.py --check"*) echo "secrets-check $5" >> "$STUB_LOG"
    # The real script runs, and a PATH with only the stubs has no ssh-keygen.
    if [ -n "$STUB_NO_SSH_KEYGEN" ]; then PATH="$(dirname "$0")"; fi
    shift 2; exec "$STUB_PYTHON" "$@" ;;
  *cluster_integration_secrets.py*) echo "uv $* KUBECONFIG=${KUBECONFIG-unset}" >> "$STUB_LOG"; exit 0 ;;
  *test_cloudrun.py*)
    echo "testset SRDP_TESTSET_GATEWAY_URL=${SRDP_TESTSET_GATEWAY_URL-unset}" >> "$STUB_LOG"
    echo "testset args $*" >> "$STUB_LOG"
    if [ -n "$STUB_FORWARD_DROPS" ]; then touch "$STUB_DIR/drop-forward"; PATH=/usr/bin:/bin sleep 1; fi
    if [ -n "$STUB_SET_HANGS" ]; then touch "$STUB_DIR/set-started"; PATH=/usr/bin:/bin sleep 60; fi
    if [ -n "$STUB_SET_FAILS" ]; then exit 1; fi ;;
  *gravitee_manifest.py*) echo "uv $*" >> "$STUB_LOG"; echo "https://charts.example.test apim 9.9.9"; exit 0 ;;
esac
exec "$(dirname "$0")/uv-lakehouse" "$@"
"""
TOFU = r"""
case "$*" in
  *" apply "*) if [ -n "$STUB_APPLY_EXIT" ]; then echo "tofu $*" >> "$STUB_LOG"; exit "$STUB_APPLY_EXIT"; fi ;;
  *" state list") if [ -n "$STUB_STATE_UNREADABLE" ]; then
      n=$(($(cat "$STUB_DIR/state-lists" 2>/dev/null || echo 0) + 1)); echo "$n" > "$STUB_DIR/state-lists"
      if [ "$n" = 1 ]; then echo "tofu $*" >> "$STUB_LOG"; echo "No state file was found" >&2; exit 1; fi
    fi ;;
  *" state rm "*) echo "tofu $*" >> "$STUB_LOG"
    if [ -n "$STUB_STATE_RM_FAILS" ]; then echo "Error acquiring the state lock" >&2; exit 1; fi
    for address; do :; done
    grep -vxF "$address" "$STUB_STATE" > "$STUB_STATE.new"; mv "$STUB_STATE.new" "$STUB_STATE"; exit 0 ;;
  *destroy*) if [ -n "$STUB_DESTROY_FAILS" ]; then echo "tofu $*" >> "$STUB_LOG"; exit 1; fi; rm -f "$STUB_STATE" ;;
esac
exec "$(dirname "$0")/tofu-lakehouse" "$@"
"""
# Answers the version, and makes an empty file for each output. The keystores of the check go nowhere.
OPENSSL = r"""
if [ "$1" = version ]; then echo "${STUB_OPENSSL_VERSION:-OpenSSL 3.2.0 23 Nov 2023}"; exit 0; fi
previous=""
for arg; do case "$previous" in -out|-keyout) : > "$arg" ;; esac; previous="$arg"; done
"""


def add_integration_stubs(stub_dir: Path) -> None:
    """Put the stubs of the integration layer in front of the stubs of the lakehouse."""
    for name, body in (("kubectl", KUBECTL), ("helm", HELM), ("uv", UV), ("tofu", TOFU)):
        (stub_dir / name).rename(stub_dir / f"{name}-lakehouse")
        write_stub(stub_dir / name, body)
    write_stub(stub_dir / "openssl", OPENSSL)


@pytest.fixture
def cluster(stubs: Stubs, tmp_path: Path) -> Stubs:
    """Add a running lakehouse and stub answers for the integration layer."""
    add_integration_stubs(tmp_path / "bin")
    kubeconfig_path(stubs).write_text(OUTPUTS["kubeconfig"])
    accounts = accounts_path(stubs)
    accounts.parent.mkdir()
    accounts.write_text(ACCOUNTS)
    env = {
        **stubs.env,
        "STUB_DIR": str(tmp_path),
        "STUB_KUBECONFIGS": str(tmp_path / "kubeconfigs"),
        "KUBECONFIG": STALE_KUBECONFIG,
        "STUB_PYTHON": sys.executable,
    }
    return stubs._replace(env=env)


def with_env(cluster: Stubs, **env: str) -> Stubs:
    """Return the stubs with extra environment variables."""
    return cluster._replace(env={**cluster.env, **env})


def accounts_path(stubs: Stubs) -> Path:
    """Return the accounts file that azure-up writes."""
    return config_dir(stubs) / "azure" / "zitadel-service-accounts-kind.secrets"


def marker_path(stubs: Stubs) -> Path:
    """Return the file that keeps the integration layer on."""
    return config_dir(stubs) / "azure-integration.on"


def switches(lines: list[str], command: str) -> set[str]:
    """Return the values of the switch in every tofu call of one command."""
    prefix = f"tofu-switch {command} {SWITCH}"
    return {line.removeprefix(prefix) for line in lines if line.startswith(prefix)}


def run_down(cluster: Stubs) -> subprocess.CompletedProcess[str]:
    """Run the shared cleanup recipe on the kubeconfig of the test."""
    return run_recipe(cluster.env, "_cluster-integration-down", str(kubeconfig_path(cluster)))


def write_pvs(cluster: Stubs, left: list[str]) -> None:
    """Give the cluster one volume of each namespace, and name the volumes that stay."""
    items = ",".join(
        f'{{"metadata":{{"name":"pv-{ns}"}},"spec":{{"claimRef":{{"namespace":"{ns}"}}}}}}'
        for ns in ("integration", "kafka-profile", "srdp")
    )
    folder = Path(cluster.env["STUB_DIR"])
    (folder / "pvs.json").write_text(f'{{"items":[{items}]}}')
    (folder / "pvs-left").write_text("".join(f"persistentvolume/{name}\n" for name in left))


def write_state(cluster: Stubs, *addresses: str) -> None:
    """Put resources in the state."""
    Path(cluster.env["STUB_STATE"]).write_text("".join(f"{address}\n" for address in addresses))


def role_job() -> dict:
    """Return the manifest of the role Job."""
    return yaml.safe_load(ROLE_JOB.read_text())


def test_integration_up_needs_the_lakehouse(cluster: Stubs) -> None:
    """Without a kubeconfig the recipe stops before tofu and names azure-up."""
    kubeconfig_path(cluster).unlink()
    result = run_recipe(cluster.env, UP)
    assert result.returncode == 1
    assert "run 'just azure-up' first" in result.stderr
    assert read_log(cluster.log) == []
    assert not marker_path(cluster).exists()


@pytest.mark.parametrize("recipe", [UP, "azure-testset"])
def test_empty_kubeconfig_is_no_cluster(cluster: Stubs, recipe: str) -> None:
    """A failed azure-up can leave an empty kubeconfig, and then the recipe names azure-up before any call."""
    kubeconfig_path(cluster).write_text("")
    result = run_recipe(cluster.env, recipe)
    assert result.returncode == 1
    assert "run 'just azure-up' first" in result.stderr
    assert read_log(cluster.log) == []


def test_azure_down_skips_an_empty_kubeconfig(cluster: Stubs) -> None:
    """With an empty kubeconfig azure-down does not try the integration layer, and tofu destroy runs."""
    kubeconfig_path(cluster).write_text("")
    result = run_recipe(cluster.env, "azure-down")
    assert result.returncode == 0, result.stderr
    assert CLEANUP_WARNING not in result.stderr
    lines = read_log(cluster.log)
    assert not any("get crd" in line for line in lines)
    assert any(DESTROY in line for line in lines)


def stopped_before_apply(cluster: Stubs, **env: str) -> str:
    """Run the recipe, check that it stops without a change, and return its error output."""
    result = run_recipe(with_env(cluster, **env).env, UP)
    assert result.returncode == 1
    lines = read_log(cluster.log)
    assert any(line.startswith(SECRETS_CHECK) for line in lines)
    assert not any(" apply " in line for line in lines)
    assert not marker_path(cluster).exists()
    assert "nothing was changed" in result.stderr
    assert COST_WARNING not in result.stderr
    assert CLIENT_SECRET not in result.stdout + result.stderr
    return result.stderr


def test_integration_up_needs_the_accounts_file(cluster: Stubs) -> None:
    """Without the accounts file the recipe stops before tofu apply and names the file."""
    accounts_path(cluster).unlink()
    assert str(accounts_path(cluster)) in stopped_before_apply(cluster)


@pytest.mark.parametrize("name", ["CLIENT_ID_UC3", "CLIENT_SECRET_UC3"])
def test_integration_up_needs_the_uc3_client(cluster: Stubs, name: str) -> None:
    """Without a key of the UC3 client the recipe stops before tofu apply and names only the key."""
    kept = [line for line in ACCOUNTS.splitlines() if not line.startswith(f"{name}=")]
    accounts_path(cluster).write_text("\n".join(kept))
    assert name in stopped_before_apply(cluster)


def test_integration_up_needs_ssh_keygen(cluster: Stubs) -> None:
    """Without ssh-keygen the recipe stops before tofu apply."""
    assert "ssh-keygen not found" in stopped_before_apply(cluster, STUB_NO_SSH_KEYGEN="1")


def test_integration_up_needs_a_new_openssl(cluster: Stubs) -> None:
    """With OpenSSL 3.0 the recipe stops before tofu apply and names the version it needs."""
    error = stopped_before_apply(cluster, STUB_OPENSSL_VERSION="OpenSSL 3.0.13 30 Jan 2024")
    assert "need OpenSSL 3.2 or newer" in error


def test_failed_apply_warns_about_costs(cluster: Stubs) -> None:
    """A failed apply keeps its exit code, and the last line names the costs and both ways out."""
    result = run_recipe(with_env(cluster, STUB_APPLY_EXIT="7").env, UP)
    assert result.returncode == 7
    assert COST_WARNING in result.stderr
    assert "run the recipe again" in result.stderr
    assert "just azure-down" in result.stderr
    assert marker_path(cluster).exists()


def test_late_failure_warns_about_costs(cluster: Stubs) -> None:
    """A failure in the shared recipe, long after the apply, gives the same warning."""
    result = run_recipe(with_env(cluster, INTEGRATION_KAFKA_TIMEOUT="0", STUB_KAFKA_NOT_READY="1").env, UP)
    assert result.returncode == 1
    assert COST_WARNING in result.stderr


def test_good_run_gives_no_cost_warning(cluster: Stubs) -> None:
    """After a complete run there is nothing to warn about."""
    result = run_recipe(cluster.env, UP)
    assert result.returncode == 0, result.stderr
    assert COST_WARNING not in result.stdout + result.stderr


def test_integration_up_needs_a_stack(cluster: Stubs) -> None:
    """With an old kubeconfig and an empty state, the recipe builds nothing."""
    clear_outputs(cluster)
    result = run_recipe(cluster.env, UP)
    assert result.returncode == 1
    assert "run 'just azure-up' first" in result.stderr
    assert not any(" apply " in line for line in read_log(cluster.log))
    assert not marker_path(cluster).exists()


def test_integration_up_turns_the_switch_on(cluster: Stubs) -> None:
    """Tofu apply sees TF_VAR_integration_enabled=true."""
    lines = run_ok(cluster, UP)
    assert switches(lines, "apply") == {"true"}
    apply = lines[first_index(lines, "tofu -chdir=deploy/opentofu/azure apply")]
    assert "-auto-approve -input=false" in apply
    assert "-target" not in apply
    assert marker_path(cluster).exists()


def test_azure_up_keeps_integration_on(cluster: Stubs) -> None:
    """After azure-integration-up, a second azure-up also applies with TF_VAR_integration_enabled=true."""
    run_ok(cluster, UP)
    cluster.log.unlink()
    assert switches(run_ok(cluster, "azure-up"), "apply") == {"true"}


def test_azure_up_alone_leaves_the_switch_off(cluster: Stubs) -> None:
    """Without the marker every tofu call sees TF_VAR_integration_enabled=false, also with another ambient value."""
    lines = run_ok(with_env(cluster, TF_VAR_integration_enabled="true"), "azure-up")
    values = [line.split(SWITCH)[1] for line in lines if line.startswith("tofu-switch ")]
    assert values
    assert set(values) == {"false"}


def test_integration_up_runs_in_order(cluster: Stubs) -> None:
    """The steps run from tofu to the restart of hr, each after the step that it needs."""
    lines = run_ok(cluster, UP)
    steps = [
        SECRETS_CHECK,
        "tofu -chdir=deploy/opentofu/azure apply",
        EXTERNALSECRETS_APPLY,
        "kubectl delete job hr-cdc-role",
        ROLE_JOB_APPLY,
        "job/hr-cdc-role",
        STRIMZI_INSTALL,
        "kubectl apply -k deploy/kubernetes/kafka-profile/overlays/azure",
        "get kafka srdp-kafka",
        "kubectl wait kafkauser --all --namespace kafka-profile --for=condition=Ready",
        "kubectl apply -k deploy/kubernetes/integration-in-cluster",
        "kubectl wait externalsecret --all --namespace integration --for=condition=Ready",
        "cluster_integration_secrets.py",
        "helm template gravitee",
        "gravitee-manifest: rendered by helm template",
        "rollout status deployment/gravitee-apim-api",
        "rollout status deployment/gravitee-apim-gateway",
        f"{SEED} cdc-publication",
        CHART_INSTALL,
        "rollout restart deployment/kafka-connect deployment/uc3 deployment/camel-soap",
        "health.sh",
        "rollout status deployment/kafka-connect",
        f"{SEED} cdc-reset",
        f"rollout restart deployment/{HR}",
        f"rollout status deployment/{HR}",
    ]
    indexes = [first_index(lines, step) for step in steps]
    assert indexes == sorted(indexes)
    assert len(set(indexes)) == len(steps)


def test_integration_up_stays_in_its_cluster(cluster: Stubs) -> None:
    """Every kubectl and helm call uses the Azure kubeconfig, also with another KUBECONFIG in the shell."""
    lines = run_ok(cluster, UP)
    assert set(read_log(Path(cluster.env["STUB_KUBECONFIGS"]))) == {str(kubeconfig_path(cluster))}
    script = lines[first_index(lines, "cluster_integration_secrets.py")]
    assert script.endswith(f"{accounts_path(cluster)} KUBECONFIG={kubeconfig_path(cluster)}")


def test_shared_up_uses_only_its_argument(cluster: Stubs) -> None:
    """Without the Azure recipe around it, the shared recipe still replaces the KUBECONFIG of the shell."""
    kubeconfig = str(kubeconfig_path(cluster))
    args = (kubeconfig, "azure", DOMAIN, str(accounts_path(cluster)), PLATFORM_VERSION)
    result = run_recipe(cluster.env, "_cluster-integration-up", *args)
    assert result.returncode == 0, result.stderr
    assert set(read_log(Path(cluster.env["STUB_KUBECONFIGS"]))) == {kubeconfig}


def test_integration_up_waits_for_kafka_secrets(cluster: Stubs) -> None:
    """The Kafka Secrets in srdp are refreshed and Ready before the script makes the other Secrets."""
    lines = run_ok(cluster, UP)
    names = " ".join(f"externalsecret/{name}" for name in KAFKA_SECRETS)
    wait = first_index(lines, f"kubectl wait {names} --namespace srdp --for=condition=Ready")
    refresh = first_index(lines, f"kubectl annotate {names} --namespace srdp --overwrite force-sync=")
    assert refresh < wait < first_index(lines, "cluster_integration_secrets.py")


def test_integration_up_renders_gravitee(cluster: Stubs) -> None:
    """Helm renders the chart that the manifest script names, as release gravitee in namespace integration."""
    lines = run_ok(cluster, UP)
    template = lines[first_index(lines, "helm template")]
    assert template.startswith("helm template gravitee apim --repo https://charts.example.test --version 9.9.9 ")
    assert "--namespace integration" in template
    folder = lines[first_index(lines, "gravitee_manifest.py")].split()[-1]
    assert f"-f {folder}/values.yaml" in template
    assert f"kubectl apply -k {folder}" in lines
    assert not Path(folder).exists()


def test_integration_up_stops_without_kafka(cluster: Stubs) -> None:
    """With no time and no Ready, the recipe fails, names srdp-kafka and installs no chart."""
    result = run_recipe(with_env(cluster, INTEGRATION_KAFKA_TIMEOUT="0", STUB_KAFKA_NOT_READY="1").env, UP)
    assert result.returncode != 0
    assert "srdp-kafka" in result.stderr
    lines = read_log(cluster.log)
    assert any(STRIMZI_INSTALL in line for line in lines)
    assert not any(CHART_INSTALL in line for line in lines)


def test_integration_up_ignores_an_old_ready(cluster: Stubs) -> None:
    """Ready of an older generation of the Kafka resource does not count."""
    result = run_recipe(with_env(cluster, INTEGRATION_KAFKA_TIMEOUT="0", STUB_KAFKA_OBSERVED="1").env, UP)
    assert result.returncode != 0
    assert "srdp-kafka" in result.stderr


def test_integration_up_stops_on_broken_connector(cluster: Stubs) -> None:
    """A connector that never runs stops the recipe before the reset of the CDC generation."""
    result = run_recipe(with_env(cluster, STUB_CONNECT_BROKEN="1").env, UP)
    assert result.returncode != 0
    assert "connector FAILED" in result.stderr
    assert not any("cdc-reset" in line for line in read_log(cluster.log))


def test_integration_chart_is_pinned(cluster: Stubs) -> None:
    """The chart copy is pinned and packaged as azure_platform_version, and the repository file is not changed."""
    before = (INTEGRATION_CHART / "values.yaml").read_text()
    lines = run_ok(cluster, UP)
    assert (INTEGRATION_CHART / "values.yaml").read_text() == before
    package = lines[first_index(lines, "helm package")]
    pin = lines[first_index(lines, "platform_release.py pin-chart")]
    assert pin.endswith(f" pin-chart {package.split()[2]}/values.yaml {PLATFORM_VERSION}")
    assert f"--version {PLATFORM_VERSION}" in package
    assert "deploy/kubernetes/integration-chart" not in package
    assert f'package-tag: tag: "{PLATFORM_VERSION}" # platform-release-tag' in lines
    install = lines[first_index(lines, CHART_INSTALL)]
    assert re.search(rf"/integration-chart-{re.escape(PLATFORM_VERSION)}\.tgz ", install)
    assert "--namespace integration --timeout 20m" in install
    assert "--wait" not in install
    assert f"-f {INTEGRATION_VALUES}" in install
    assert f"--set-string global.domain={DOMAIN}" in install
    assert f"--set-string graviteeSetup.upstream=https://api.{DOMAIN}" in install


def test_shared_recipes_name_no_cloud() -> None:
    """The shared recipes hold no azure, tofu or az."""
    for recipe in ("_cluster-integration-up", "_cluster-integration-down", "_cluster-soap-send", "_cluster-testset"):
        assert not re.search(r"azure|tofu|\baz\b", show_recipe(recipe), re.IGNORECASE)


@pytest.mark.parametrize(
    "recipe", ["_cluster-integration-up", "_cluster-integration-down", "_cluster-soap-send", "_cluster-testset"]
)
def test_shared_recipes_need_a_kubeconfig(cluster: Stubs, recipe: str) -> None:
    """A path without a file stops the recipe before kubectl and helm."""
    extra = {
        "_cluster-integration-up": ("azure", DOMAIN, str(accounts_path(cluster)), PLATFORM_VERSION),
        "_cluster-testset": (DOMAIN, "integratie", str(accounts_path(cluster))),
    }
    args = extra.get(recipe, ())
    result = run_recipe(cluster.env, recipe, STALE_KUBECONFIG, *args)
    assert result.returncode == 1
    assert STALE_KUBECONFIG in result.stderr
    assert read_log(cluster.log) == []


def test_cluster_testset_unknown_profile(cluster: Stubs) -> None:
    """An unknown profile exits 2 before the kubeconfig check and any tool."""
    args = (STALE_KUBECONFIG, DOMAIN, "half", str(accounts_path(cluster)))
    result = run_recipe(cluster.env, "_cluster-testset", *args)
    assert result.returncode == 2
    assert "unknown profile 'half'" in result.stderr
    assert read_log(cluster.log) == []


def test_azure_down_removes_integration_first(cluster: Stubs) -> None:
    """Kafka resources, Strimzi and both namespaces go before helm uninstall srdp and before tofu destroy."""
    result = run_recipe(cluster.env, "azure-down")
    assert result.returncode == 0, result.stderr
    assert CLEANUP_WARNING not in result.stderr
    lines = read_log(cluster.log)
    steps = [
        "get crd -o name",
        "delete namespace integration",
        "delete kafkatopics.kafka.strimzi.io,kafkausers.kafka.strimzi.io --all --namespace kafka-profile",
        "delete kafkas.kafka.strimzi.io,kafkanodepools.kafka.strimzi.io --all --namespace kafka-profile",
        "helm uninstall strimzi",
        "delete namespace kafka-profile",
        "helm uninstall srdp",
        "destroy -auto-approve",
    ]
    indexes = [first_index(lines, step) for step in steps]
    assert indexes == sorted(indexes)
    assert set(read_log(Path(cluster.env["STUB_KUBECONFIGS"]))) == {str(kubeconfig_path(cluster))}


def test_down_limits_every_delete(cluster: Stubs) -> None:
    """Every delete and the uninstall accept a missing object and have a time limit."""
    assert run_down(cluster).returncode == 0
    removals = [line for line in read_log(cluster.log) if line.startswith(("kubectl delete", "helm uninstall"))]
    assert removals
    assert all("--ignore-not-found" in line and "--timeout" in line for line in removals)


def test_down_cleans_namespace_srdp(cluster: Stubs) -> None:
    """The objects of the integration layer in srdp go, and the ExternalSecrets go before the Secrets."""
    assert run_down(cluster).returncode == 0
    lines = [line for line in read_log(cluster.log) if line.startswith("kubectl delete") and "--namespace srdp" in line]
    names = " ".join(KAFKA_SECRETS)
    external = first_index(lines, f"delete externalsecrets.external-secrets.io {names} ")
    assert external < first_index(lines, f"delete secret {names} ")
    for target in (
        "secretstores.external-secrets.io kafka-clients",
        "serviceaccount kafka-clients",
        "rolebinding integration-platform",
        "role integration-platform",
    ):
        assert any(f"delete {target} " in line for line in lines), target


def test_azure_down_without_integration_is_clean(cluster: Stubs) -> None:
    """Without the Kafka CRDs, azure-down asks for no Kafka type and prints no cleanup warning."""
    result = run_recipe(with_env(cluster, STUB_NO_KAFKA_CRDS="1").env, "azure-down")
    assert result.returncode == 0, result.stderr
    assert CLEANUP_WARNING not in result.stderr
    lines = read_log(cluster.log)
    assert not any("kafka.strimzi.io" in line for line in lines)
    assert "--ignore-not-found" in lines[first_index(lines, "helm uninstall strimzi")]


def test_down_removes_finalizers_after_timeout(cluster: Stubs) -> None:
    """A Kafka resource that does not go loses its finalizers, and the cleanup goes on."""
    result = run_down(with_env(cluster, STUB_KAFKA_STUCK="1"))
    assert result.returncode == 0, result.stderr
    lines = read_log(cluster.log)
    patch = first_index(lines, "patch kafkatopic.kafka.strimzi.io/stuck-topic --namespace kafka-profile")
    assert '{"metadata":{"finalizers":null}}' in lines[patch]
    assert patch < first_index(lines, "helm uninstall strimzi")


def test_down_waits_for_its_volumes(cluster: Stubs) -> None:
    """A volume of another namespace that stays does not hold the cleanup."""
    write_pvs(cluster, left=["pv-srdp"])
    result = run_down(cluster)
    assert result.returncode == 0, result.stderr


def test_down_fails_on_left_volume(cluster: Stubs) -> None:
    """A volume of the integration layer that stays gives code 1 and its name, after a bounded wait."""
    write_pvs(cluster, left=["pv-kafka-profile", "pv-srdp"])
    result = run_down(with_env(cluster, INTEGRATION_VOLUME_TIMEOUT="0"))
    assert result.returncode == 1
    assert "pv-kafka-profile" in result.stderr
    assert "pv-srdp" not in result.stderr
    assert "pv-integration" not in result.stderr


def test_down_counts_slow_reads(cluster: Stubs) -> None:
    """Failing reads of 60 seconds count for the limit of 600 seconds, so they cannot hold tofu destroy for an hour."""
    write_pvs(cluster, left=[])
    clock = Path(cluster.env["STUB_DIR"]) / "clock.sh"
    clock.write_text(STUB_CLOCK)
    result = run_down(with_env(cluster, BASH_ENV=str(clock), STUB_PV_FAILURES="100"))
    assert result.returncode == 1
    assert "pv-kafka-profile" in result.stderr
    reads = [line for line in read_log(cluster.log) if "get pv -o name" in line]
    # Nine rounds of a read and a pause of 10 seconds take 630 seconds. A count of only the pauses gives 61 reads.
    assert len(reads) <= 10


def test_down_survives_one_failed_read(cluster: Stubs) -> None:
    """A failed read of the volumes is no empty list, and the next good read ends the wait."""
    write_pvs(cluster, left=[])
    result = run_down(with_env(cluster, STUB_PV_FAILURES="1"))
    assert result.returncode == 0, result.stderr
    assert len([line for line in read_log(cluster.log) if "get pv -o name" in line]) == 2


def test_down_goes_on_after_a_failed_delete(cluster: Stubs) -> None:
    """A delete that fails does not stop the cleanup, and the recipe reports it with code 1."""
    result = run_down(with_env(cluster, STUB_DELETE_FAILS="1"))
    assert result.returncode == 1
    assert "a part of the integration layer may be left" in result.stderr
    lines = read_log(cluster.log)
    failed = first_index(lines, "kubectl delete secret ")
    assert failed < first_index(lines, "helm uninstall strimzi") < first_index(lines, "delete namespace kafka-profile")


def test_integration_up_waits_for_new_keys(cluster: Stubs) -> None:
    """The role Job starts only after both Secrets hold their newest key: cdc-password and properties-encryption-secret."""
    result = run_recipe(with_env(cluster, STUB_KEY_READS=str(KEY_READS)).env, UP)
    assert result.returncode == 0, result.stderr
    lines = read_log(cluster.log)
    job = first_index(lines, ROLE_JOB_APPLY)
    refresh = first_index(lines, "kubectl annotate -f deploy/kubernetes/azure/externalsecrets.yaml")
    assert "--overwrite force-sync=" in lines[refresh]
    for name in ("srdp-hr-source", "srdp-gravitee"):
        reads = [i for i, line in enumerate(lines) if f"get secret {name}" in line]
        assert len(reads) == KEY_READS + 1
        assert refresh < reads[0]
        assert reads[-1] < job


def test_integration_up_names_a_missing_key(cluster: Stubs) -> None:
    """A key that never comes stops the recipe with its name, without a value and without the role Job."""
    result = run_recipe(with_env(cluster, STUB_KEY_READS="100000").env, UP)
    assert result.returncode != 0
    assert "srdp-hr-source" in result.stderr
    assert "cdc-password" in result.stderr
    assert "b2xk" not in result.stdout + result.stderr
    assert not any(ROLE_JOB_APPLY in line for line in read_log(cluster.log))


def test_azure_down_survives_failed_cleanup(cluster: Stubs) -> None:
    """When the cluster does not answer, tofu destroy still runs."""
    down = with_env(cluster, STUB_CLUSTER_DOWN="1")
    assert run_down(down).returncode == 1
    result = run_recipe(down.env, "azure-down")
    assert result.returncode == 0, result.stderr
    assert CLEANUP_WARNING in result.stderr
    assert any("destroy -auto-approve" in line for line in read_log(cluster.log))


def test_azure_down_clears_the_marker(cluster: Stubs) -> None:
    """The marker goes after a good destroy and stays after a failed one."""
    marker_path(cluster).touch()
    assert run_recipe(with_env(cluster, STUB_DESTROY_FAILS="1").env, "azure-down").returncode != 0
    assert marker_path(cluster).exists()
    run_ok(cluster, "azure-down")
    assert not marker_path(cluster).exists()


def test_azure_down_forgets_wal_level(cluster: Stubs) -> None:
    """Only wal_level leaves the state, before the destroy, and the backup of the state stays outside the repository."""
    write_state(cluster, SERVER, WAL_LEVEL)
    result = run_recipe(cluster.env, "azure-down")
    assert result.returncode == 0, result.stderr
    assert STATE_WARNING not in result.stderr
    lines = read_log(cluster.log)
    removals = [line for line in lines if line.startswith(STATE_RM)]
    assert removals == [f"{STATE_RM} -backup={config_dir(cluster)}/azure-lakehouse.tfstate.backup {WAL_LEVEL}"]
    assert first_index(lines, STATE_RM) < first_index(lines, DESTROY)


@pytest.mark.parametrize("addresses", [(SERVER,), ()], ids=["lakehouse", "second-run"])
def test_azure_down_without_wal_level_is_silent(cluster: Stubs, addresses: tuple[str, ...]) -> None:
    """Without wal_level in the state, azure-down removes nothing from it and prints no warning."""
    write_state(cluster, *addresses)
    result = run_recipe(cluster.env, "azure-down")
    assert result.returncode == 0, result.stderr
    assert STATE_WARNING not in result.stderr
    lines = read_log(cluster.log)
    assert not any(line.startswith(STATE_RM) for line in lines)
    assert any(DESTROY in line for line in lines)


def test_azure_down_without_state_file_is_silent(cluster: Stubs) -> None:
    """Before the first apply there is no state file and tofu state list fails, which is no problem."""
    result = run_recipe(with_env(cluster, STUB_STATE_UNREADABLE="1").env, "azure-down")
    assert result.returncode == 0, result.stderr
    assert "No state file was found" not in result.stderr
    assert STATE_WARNING not in result.stderr
    assert any(DESTROY in line for line in read_log(cluster.log))


@pytest.mark.parametrize("failure", ["STUB_STATE_RM_FAILS", "STUB_STATE_UNREADABLE"])
def test_azure_down_survives_a_state_error(cluster: Stubs, failure: str) -> None:
    """When wal_level cannot leave the state, azure-down warns and tofu destroy still runs."""
    write_state(cluster, SERVER, WAL_LEVEL)
    (config_dir(cluster) / "azure-lakehouse.tfstate").write_text("{}")
    result = run_recipe(with_env(cluster, **{failure: "1"}).env, "azure-down")
    assert result.returncode == 0, result.stderr
    assert STATE_WARNING in result.stderr
    assert any(DESTROY in line for line in read_log(cluster.log))


def run_testset(cluster: Stubs, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    """Run azure-testset with extra environment variables."""
    return run_recipe(with_env(cluster, **env).env, "azure-testset", *args)


def test_testset_integratie_forwards_the_gateway(cluster: Stubs) -> None:
    """Profile integratie runs all checks through a forward to the gateway, and ends that forward."""
    result = run_testset(cluster, "integratie")
    assert result.returncode == 0, result.stderr
    lines = read_log(cluster.log)
    assert f"testset SRDP_TESTSET_GATEWAY_URL={GATEWAY_URL}" in lines
    assert "not integration" not in lines[first_index(lines, "testset args")]
    steps = [FORWARD, f"curl -s -o /dev/null --max-time 5 {GATEWAY_URL}", SET_STARTED, FORWARD_ENDED]
    indexes = [first_index(lines, step) for step in steps]
    assert indexes == sorted(indexes)
    assert set(read_log(Path(cluster.env["STUB_KUBECONFIGS"]))) == {str(kubeconfig_path(cluster))}


def test_testset_integratie_sends_soap_after_the_set(cluster: Stubs) -> None:
    """The Jobs from soap-stub and kafka-verify start after the test set."""
    result = run_testset(cluster, "integratie")
    assert result.returncode == 0, result.stderr
    assert f"new message on srdp.hr.contract.changed with timestamp {JOB_CREATED_MS + 1} ms" in result.stdout
    lines = read_log(cluster.log)
    indexes = [first_index(lines, step) for step in (SET_STARTED, "deployment/camel-soap", SOAP_SEND, SOAP_VERIFY)]
    assert indexes == sorted(indexes)


def test_testset_lakehouse_starts_no_forward(cluster: Stubs) -> None:
    """Without an argument azure-testset runs profile lakehouse, without a forward and a SOAP message."""
    result = run_testset(cluster)
    assert result.returncode == 0, result.stderr
    lines = read_log(cluster.log)
    assert lines[first_index(lines, "testset args")].endswith("-m not integration")
    assert "testset SRDP_TESTSET_GATEWAY_URL=unset" in lines
    assert not any("port-forward" in line or "create job" in line for line in lines)


def test_testset_refuses_unknown_profile(cluster: Stubs) -> None:
    """Another profile stops azure-testset with code 2 before any call."""
    result = run_testset(cluster, "pad-a")
    assert result.returncode == 2
    assert "unknown profile 'pad-a', use lakehouse or integratie" in result.stderr
    assert read_log(cluster.log) == []


def test_testset_needs_a_stack(cluster: Stubs) -> None:
    """With an old kubeconfig and an empty state, no check runs."""
    clear_outputs(cluster)
    result = run_testset(cluster)
    assert result.returncode == 1
    assert "no domain in the state, run 'just azure-up' first" in result.stderr
    assert not any(line.startswith("testset ") for line in read_log(cluster.log))


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ({"STUB_FORWARD_REFUSED": "1"}, "address already in use"),
        ({"STUB_FORWARD_SILENT": "1"}, "does not answer"),
        ({"STUB_CURL_EXIT": "52"}, "does not answer"),
    ],
)
def test_testset_stops_without_a_gateway(cluster: Stubs, failure: dict[str, str], message: str) -> None:
    """A forward that ends or never answers stops the recipe before the test set, and does not stay."""
    result = run_testset(cluster, "integratie", **failure)
    assert result.returncode == 1
    assert "the forward to gravitee-apim-gateway" in result.stderr
    assert message in result.stderr
    lines = read_log(cluster.log)
    assert not any(line.startswith("testset ") for line in lines)
    assert (FORWARD_ENDED in lines) == ("STUB_FORWARD_REFUSED" not in failure)


def test_testset_reports_a_lost_forward(cluster: Stubs) -> None:
    """A forward that ends during the test set fails the recipe, also when the test set passes."""
    result = run_testset(cluster, "integratie", STUB_FORWARD_DROPS="1")
    assert result.returncode == 1
    assert "the forward to gravitee-apim-gateway ended during the test set" in result.stderr
    assert "lost connection to pod" in result.stderr
    assert not any("create job" in line for line in read_log(cluster.log))


def test_failed_testset_ends_the_forward(cluster: Stubs) -> None:
    """A failed test set fails the recipe, ends the forward and sends no SOAP message."""
    result = run_testset(cluster, "integratie", STUB_SET_FAILS="1")
    assert result.returncode == 1
    assert "ended during the test set" not in result.stderr
    lines = read_log(cluster.log)
    assert FORWARD_ENDED in lines
    assert not any("create job" in line for line in lines)


def test_interrupt_ends_the_forward(cluster: Stubs) -> None:
    """Ctrl-C during the test set ends the forward, which ignores the interrupt itself."""
    assert JUST is not None
    # Fixed argv, no shell: every argument comes from this test module.
    process = subprocess.Popen(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), "--working-directory", str(REPO_ROOT), "azure-testset", "integratie"],
        env=with_env(cluster, STUB_SET_HANGS="1").env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + FORWARD_WAIT_SECONDS
        while not (Path(cluster.env["STUB_DIR"]) / "set-started").exists():
            assert process.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.1)
        os.killpg(process.pid, signal.SIGINT)
        assert process.wait(timeout=FORWARD_WAIT_SECONDS) != 0
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    assert FORWARD_ENDED in read_log(cluster.log)


def test_cluster_soap_send_needs_a_new_message(cluster: Stubs) -> None:
    """The shared recipe uses only its kubeconfig, and an old event does not count."""
    old = with_env(cluster, STUB_EVENT_MS=str(JOB_CREATED_MS - 3_600_000))
    result = run_recipe(old.env, "_cluster-soap-send", str(kubeconfig_path(cluster)))
    assert result.returncode == 1
    assert "no new message on srdp.hr.contract.changed" in result.stderr
    assert set(read_log(Path(cluster.env["STUB_KUBECONFIGS"]))) == {str(kubeconfig_path(cluster))}


def test_cluster_soap_send_stops_on_a_failed_job(cluster: Stubs) -> None:
    """A failed send stops the recipe before it reads the topic."""
    failed = with_env(cluster, STUB_JOB_STATE="Failed")
    result = run_recipe(failed.env, "_cluster-soap-send", str(kubeconfig_path(cluster)))
    assert result.returncode == 1
    assert "failed, read its log" in result.stderr
    assert not any(SOAP_VERIFY in line for line in read_log(cluster.log))


def test_role_job_reads_only_secrets() -> None:
    """The Job takes both passwords from Secrets, uses verify-full and the postgres digest of values-padc.yaml."""
    job = role_job()
    assert (job["metadata"]["name"], job["metadata"]["namespace"]) == ("hr-cdc-role", "srdp")
    pod = job["spec"]["template"]["spec"]
    container = pod["containers"][0]
    env = {item["name"]: item for item in container["env"]}
    sources = {
        name: tuple(item["valueFrom"]["secretKeyRef"].values()) for name, item in env.items() if "valueFrom" in item
    }
    assert sources == {
        "PGHOST": ("srdp-postgres", "host"),
        "PGUSER": ("srdp-postgres", "username"),
        "PGPASSWORD": ("srdp-postgres", "password"),
        "PGPORT": ("srdp-chart-values", "postgres-port"),
        "HR_SOURCE_CDC_PASSWORD": ("srdp-hr-source", "cdc-password"),
    }
    assert env["PGDATABASE"]["value"] == "hr"
    assert env["PGSSLMODE"]["value"] == "verify-full"
    values = yaml.safe_load(PADC_VALUES.read_text())
    reference = values["zitadel"]["zitadel"]["initContainers"][0]
    assert container["image"] == reference["image"]
    assert container["securityContext"] == reference["securityContext"]
    assert container["volumeMounts"] == reference["volumeMounts"]
    assert env["PGSSLROOTCERT"]["value"] == "/db-ssl-ca-crt/ca.crt"
    assert pod["volumes"] == [{"name": "db-ssl-ca-crt", "secret": {"secretName": "postgres-ca"}}]


def psql(server: Postgres, statement: str) -> str:
    """Run one statement as the superuser and return its output."""
    run = docker("exec", server.name, "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-tAc", statement)
    assert run.returncode == 0, run.stderr.decode()
    return run.stdout.decode().strip()


@pytest.fixture
def role_job_server(postgres_cluster: Postgres) -> Postgres:
    """Give the Job an empty database hr, without the roles of an earlier test."""
    psql(postgres_cluster, "DROP DATABASE IF EXISTS hr WITH (FORCE)")
    psql(postgres_cluster, "DROP ROLE IF EXISTS hr_cdc, limited_admin, other_admin")
    postgres_cluster.createdb("hr")
    return postgres_cluster


def run_role_job(server: Postgres, admin: str, password: str) -> subprocess.CompletedProcess[bytes]:
    """Run the command of the Job in the Postgres container, as an admin with password pw."""
    env = {
        "PGHOST": "127.0.0.1",
        "PGPORT": "5432",
        "PGDATABASE": "hr",
        "PGUSER": admin,
        "PGPASSWORD": "pw",
        "HR_SOURCE_CDC_PASSWORD": password,
    }
    flags = [part for name, value in env.items() for part in ("-e", f"{name}={value}")]
    command = role_job()["spec"]["template"]["spec"]["containers"][0]["command"]
    return docker("exec", *flags, server.name, *command)


def test_role_job_works_for_a_limited_admin(role_job_server: Postgres) -> None:
    """An admin with CREATEROLE and REPLICATION, without superuser, runs the Job twice."""
    psql(role_job_server, "CREATE ROLE limited_admin LOGIN CREATEROLE REPLICATION PASSWORD 'pw'")
    for password in ("first-example", "second-example"):
        run = run_role_job(role_job_server, "limited_admin", password)
        assert run.returncode == 0, run.stderr.decode()
        assert password.encode() not in run.stdout + run.stderr
    assert psql(role_job_server, "SELECT rolreplication FROM pg_roles WHERE rolname = 'hr_cdc'") == "t"


def test_role_job_fails_without_replication(role_job_server: Postgres) -> None:
    """An admin without the replication right fails on CREATE ROLE and leaves no role."""
    psql(role_job_server, "CREATE ROLE other_admin LOGIN CREATEROLE PASSWORD 'pw'")
    run = run_role_job(role_job_server, "other_admin", "first-example")
    assert run.returncode != 0
    assert "permission denied to create role" in run.stderr.decode()
    assert b"first-example" not in run.stdout + run.stderr
    assert psql(role_job_server, "SELECT count(*) FROM pg_roles WHERE rolname = 'hr_cdc'") == "0"


def test_role_job_script_makes_the_role(role_job_server: Postgres) -> None:
    """On a real Postgres two runs give hr_cdc the replication right and the last password, and print no password."""
    for password in ("first-example", "it's-second"):
        run = run_role_job(role_job_server, "postgres", password)
        assert run.returncode == 0, run.stderr.decode()
        assert password.encode() not in run.stdout + run.stderr
    query = "SELECT rolreplication, has_schema_privilege('public', 'USAGE') FROM pg_roles WHERE rolname = current_user"
    login = ["-e", "PGUSER=hr_cdc", "-e", "PGPASSWORD=it's-second"]
    # The image trusts 127.0.0.1, so the login goes to the address of the container, which asks for the password.
    hostname = docker("exec", role_job_server.name, "hostname", "-i").stdout.decode().split()[0]
    shown = docker(
        "exec", "-e", f"PGHOST={hostname}", "-e", "PGDATABASE=hr", *login, role_job_server.name, "psql", "-tAc", query
    )
    assert shown.stdout.decode().strip() == "t|t", shown.stderr.decode()
