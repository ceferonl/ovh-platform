"""Check the pad C hub OpenTofu root offline, without credentials."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

# `tofu init` writes .terraform into a directory of the repo, so the tofu tests share one
# pytest-xdist worker (`--dist loadgroup` in CI).
pytestmark = pytest.mark.xdist_group("tofu")

REPO_ROOT = Path(__file__).resolve().parents[2]
OVHCLOUD_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud"
HUB_DIR = OVHCLOUD_DIR / "lakehouse" / "hub"

PLACEHOLDER = re.compile(r"CHANGE_ME_[A-Z0-9_]+")
ENVIRONMENTS = ("dev", "stage", "prod")
# just --show prints a recipe with the variable name, before just fills it in.
ZONE_VARIABLE = "{{ padc_zone }}"


def test_hub_zones_derive_from_parent() -> None:
    """Every environment zone is <env> under the parent zone from the variable."""
    dns = (HUB_DIR / "dns.tf").read_text()
    assert re.search(r'variable "parent_zone" \{', dns)
    assert 'for env in ["dev", "stage", "prod"] : env => "${env}.${var.parent_zone}"' in dns


def test_zone_is_the_delegated_domain() -> None:
    """The pad C zone is the domain that the other DNS provider delegates."""
    assert run_just("--evaluate", "padc_zone").strip() == "platform.cefero.nl"


def test_domain_is_set_once() -> None:
    """Only the Justfile variable names the domain, so a change is one line."""
    domain = run_just("--evaluate", "padc_zone").strip()
    assert domain
    assert (REPO_ROOT / "Justfile").read_text().count(domain) == 1
    code = "".join(path.read_text() for path in sorted(HUB_DIR.glob("*.tf")))
    assert domain not in code


def test_delegation_targets_are_absolute() -> None:
    """Every NS record target ends with a dot, so it is not relative to the zone."""
    dns = (HUB_DIR / "dns.tf").read_text()
    ns_blocks = re.findall(r'fieldtype\s*=\s*"NS".*?target\s*=\s*"([^"]+)"', dns, re.DOTALL)
    assert len(ns_blocks) == 1
    assert all(target.endswith("}.") for target in ns_blocks), ns_blocks


def test_parent_delegates_each_environment() -> None:
    """All NS records live in the parent zone, so no environment key reaches a delegation."""
    dns = (HUB_DIR / "dns.tf").read_text()
    records = re.findall(r'resource "ovh_domain_zone_record" "\w+" \{.*?\n\}', dns, re.DOTALL)
    assert len(records) == 1
    assert re.search(r"zone\s*=\s*data\.ovh_domain_zone\.parent\.name", records[0])
    assert "setproduct(keys(local.env_zones), local.ns_indexes)" in records[0]
    assert re.search(r"subdomain\s*=\s*each\.value\.env\b", records[0])


def test_delegation_keys_are_static() -> None:
    """NS records iterate over fixed indexes, so a name server change updates in place."""
    dns = (HUB_DIR / "dns.tf").read_text()
    assert "for_each = toset(" not in dns
    assert re.search(r"ns_indexes\s*=\s*\[0,\s*1\]", dns)


def test_hub_never_orders_or_ends_a_zone() -> None:
    """The hub reads the zones that the maintainer ordered, so its key needs no order rights."""
    code = "".join(path.read_text() for path in sorted(HUB_DIR.glob("*.tf")))
    assert 'resource "ovh_domain_zone" ' not in code
    assert "ovh_order_cart" not in code
    assert re.findall(r'data "ovh_domain_zone" "(\w+)"', code) == ["parent", "env"]


def test_hub_zone_has_no_wildcard() -> None:
    """No record in the hub has subdomain *."""
    dns = (HUB_DIR / "dns.tf").read_text()
    assert not re.search(r'subdomain\s*=\s*"\*', dns)


def test_hub_state_is_local() -> None:
    """The hub keeps local state until it has a state bucket of its own."""
    assert 'backend "local" {}' in (HUB_DIR / "versions.tf").read_text()


DNS_RECORD_ACTIONS = {
    "dnsZone:apiovh:get",
    "dnsZone:apiovh:record/get",
    "dnsZone:apiovh:record/create",
    "dnsZone:apiovh:record/edit",
    "dnsZone:apiovh:record/delete",
    "dnsZone:apiovh:refresh",
    # external-dns reads the SOA serial of the zone before each change.
    "dnsZone:apiovh:soa/get",
}


def test_dns_key_actions_are_records_only() -> None:
    """The DNS keys may read the zone and its SOA and manage records, and nothing else."""
    keys = (HUB_DIR / "keys.tf").read_text()
    actions = re.search(r"dns_record_actions\s*=\s*\[([^\]]*)\]", keys, re.DOTALL)
    assert actions
    assert set(re.findall(r'"([^"]+)"', actions[1])) == DNS_RECORD_ACTIONS


def test_dns_key_policy_is_own_zone_only() -> None:
    """Each policy names one resource: the zone of its own environment."""
    keys = (HUB_DIR / "keys.tf").read_text()
    policy = re.search(r'resource "ovh_iam_policy" "dns" \{.*?\n\}', keys, re.DOTALL)
    assert policy
    assert re.search(r"resources\s*=\s*\[data\.ovh_domain_zone\.env\[each\.key\]\.urn\]", policy[0])
    assert "ovh_domain_zone.parent" not in policy[0]
    assert "for_each = local.env_zones" in policy[0]


def test_dns_key_identity_is_its_client() -> None:
    """Each policy binds only the OAuth2 client of its own environment."""
    keys = (HUB_DIR / "keys.tf").read_text()
    assert re.search(r"identities\s*=\s*\[ovh_me_api_oauth2_client\.dns\[each\.key\]\.identity\]", keys)


HUB_VARIABLES = {
    "OVH_ENDPOINT",
    "OVH_CLIENT_ID",
    "OVH_CLIENT_SECRET",
    "TF_VAR_hub_service_name",
    "TF_VAR_operator_ssh_cidr",
    "TF_VAR_operator_ssh_public_key",
    "TF_VAR_operators",
    "TF_VAR_environments",
}


def run_just(*args: str) -> str:
    """Return the stdout of a just command in the repo root."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [just, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout


def test_hub_secrets_example_has_placeholders() -> None:
    """The hub operator file exports the provider and hub variables, as CHANGE_ME_ values."""
    text = (HUB_DIR / "secrets.sh.example").read_text()
    exports = dict(re.findall(r"^export (\w+)=(\"[^\"]*\"|'[^']*')$", text, re.MULTILINE))
    assert set(exports) == HUB_VARIABLES
    assert all(PLACEHOLDER.search(value) for value in exports.values()), exports
    assignments = re.findall(r"^\s*(\w+)=", text, re.MULTILINE)
    assert not assignments, assignments


def test_hub_plan_state_is_private() -> None:
    """padc-hub-plan keeps state and plan in ~/.config/platform with umask 077."""
    shown = run_just("--show", "padc-hub-plan")
    assert "umask 077 && cd deploy/opentofu/ovhcloud/lakehouse/hub" in shown
    assert "$HOME/.config/platform/ovhcloud-padc-hub.tfstate" in shown
    assert "$HOME/.config/platform/ovhcloud-hub.secrets" in shown
    assert '-out="$HOME/.config/platform/ovhcloud-padc-hub.tfplan"' in shown


def test_hub_plan_gets_the_domain() -> None:
    """padc-hub-plan passes the domain to OpenTofu, and the saved plan keeps it."""
    assert f'-var="parent_zone={ZONE_VARIABLE}"' in run_just("--show", "padc-hub-plan")


def test_hub_apply_uses_saved_plan() -> None:
    """padc-hub-apply applies only the reviewed plan file, without a prompt."""
    shown = run_just("--show", "padc-hub-apply")
    assert 'tofu apply -input=false "$HOME/.config/platform/ovhcloud-padc-hub.tfplan"' in shown
    assert "-auto-approve" not in shown


def test_hub_apply_checks_plan() -> None:
    """padc-hub-apply runs the plan check before it applies the saved plan."""
    shown = run_just("--show", "padc-hub-apply")
    for needle in (
        "tofu state list",
        "tofu show -json",
        "srdp.setup.plan_guard",
        "just padc-hub-plan, then just padc-hub-apply",
    ):
        assert needle in shown, needle
    assert shown.index("srdp.setup.plan_guard") < shown.index("tofu apply -input=false")


def test_hub_apply_stops_when_guard_fails(tmp_path: Path) -> None:
    """A plan guard exit above 0 stops padc-hub-apply before any tofu apply call."""
    home = tmp_path / "home"
    (home / ".config" / "platform").mkdir(parents=True)
    (home / ".config" / "platform" / "ovhcloud-hub.secrets").write_text("")
    (home / ".config" / "platform" / "ovhcloud-padc-hub.tfplan").write_text("plan")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    (bin_dir / "tofu").write_text(f'#!/bin/sh\necho "$@" >> {calls}\n')
    # The Justfile reads srdp.toml through uv, so only the plan guard call fails.
    real_uv = shutil.which("uv")
    (bin_dir / "uv").write_text(
        f'#!/bin/sh\ncase "$*" in *srdp.setup.plan_guard*) exit 1;; esac\nexec {real_uv} "$@"\n'
    )
    for fake in bin_dir.iterdir():
        fake.chmod(0o755)
    env = {"HOME": str(home), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    # Fixed argv, no shell: the recipe comes from the Justfile in this repo.
    result = subprocess.run(
        ["just", "padc-hub-apply"],  # noqa: S607
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    logged = calls.read_text().splitlines()
    assert any(line.startswith("state list") for line in logged)
    assert any(line.startswith("show") for line in logged)
    assert "apply" not in calls.read_text().split()
    assert (home / ".config" / "platform" / "ovhcloud-padc-hub.tfplan").exists()


def test_dns_keys_go_to_secrets_file() -> None:
    """padc-hub-apply sends the DNS keys through jq to a new file under umask 077."""
    shown = run_just("--show", "padc-hub-apply")
    assert "$HOME/.config/platform/ovhcloud-padc-dns.secrets" in shown
    assert re.search(r'umask 077 && set -o pipefail && [^\n]*tofu output -json \| jq [^\n]* > "\$f\.new"', shown)
    assert "sed -i" not in shown


def key_filter() -> str:
    """Return the jq filter that padc-hub-apply uses for the DNS keys."""
    found = re.search(r"jq -r '([^']+)'", run_just("--show", "padc-hub-apply"))
    assert found
    return found[1]


def run_key_filter(ids: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run the jq filter on synthetic OpenTofu outputs."""
    jq = shutil.which("jq")
    if jq is None:
        pytest.skip("needs jq")
    outputs = {
        "dns_client_ids": {"value": ids},
        "dns_client_secrets": {"value": {env: f"test-{env}" for env in ENVIRONMENTS}},
    }
    # Fixed argv, no shell: the filter comes from the Justfile in this repo.
    return subprocess.run(  # noqa: S603
        [jq, "-r", key_filter()], input=json.dumps(outputs), capture_output=True, text=True, check=False
    )


def test_key_filter_writes_every_key() -> None:
    """The filter writes an ID and a secret for each environment."""
    lines = run_key_filter({env: f"id-{env}" for env in ENVIRONMENTS}).stdout.splitlines()
    assert sorted(lines) == sorted(
        line
        for env in ENVIRONMENTS
        for line in (f"DNS_{env.upper()}_CLIENT_ID=id-{env}", f"DNS_{env.upper()}_CLIENT_SECRET=test-{env}")
    )


def test_key_filter_fails_on_missing_key() -> None:
    """A missing key stops the recipe, so it never writes an empty value."""
    assert run_key_filter({"dev": "id-dev", "stage": "id-stage"}).returncode != 0


def test_hub_has_no_destroy_recipe() -> None:
    """Zones and delegation stay when an environment goes (spec C14)."""
    assert "padc-hub-destroy" not in run_just("--summary")


def test_key_check_covers_every_other_zone() -> None:
    """The dev key must be refused in the stage, prod and parent zones."""
    shown = run_just("--show", "padc-dns-key-check")
    refused = re.findall(r"^\s*attempt (.+) \S+ 404$", shown, re.MULTILINE)
    assert refused == [f"stage.{ZONE_VARIABLE}", f"prod.{ZONE_VARIABLE}", ZONE_VARIABLE]


def test_key_check_proves_that_refused_zones_exist() -> None:
    """A wrong zone name also gives 404, so stage and prod must answer to their own key."""
    shown = run_just("--show", "padc-dns-key-check")
    controls = dict(re.findall(r"^\s*control (STAGE|PROD) (.+)$", shown, re.MULTILINE))
    assert controls == {"STAGE": f"stage.{ZONE_VARIABLE}", "PROD": f"prod.{ZONE_VARIABLE}"}


def test_key_check_keeps_secrets_out_of_argv() -> None:
    """padc-dns-key-check passes the credentials through curl --config, not as arguments."""
    shown = run_just("--show", "padc-dns-key-check")
    assert "--config <(printf" in shown
    argv_credential = r"(-H|--header|-u|--user|-d|--data\S*)\s+[\"']?(Authorization|client_secret|client_id)[^\n]*\$"
    assert not re.search(argv_credential, shown)
    assert "set -x" not in shown


def run_hub_tofu(*args: str) -> subprocess.CompletedProcess[str]:
    """Initialise the hub root without backend and run one tofu command in it."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    # Fixed argv, no shell: every argument comes from this test module.
    init = subprocess.run(  # noqa: S603
        [tofu, f"-chdir={HUB_DIR}", "init", "-backend=false", "-input=false"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert init.returncode == 0, init.stderr
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [tofu, f"-chdir={HUB_DIR}", *args], capture_output=True, text=True, check=False
    )


def test_hub_mesh_tests_pass() -> None:
    """ACL, auto-approvers, tag owners, records, ports, cloud-init and config hold."""
    result = run_hub_tofu("test", "-filter=tests/mesh.tftest.hcl")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b16 passed\b", result.stdout)


def test_hub_atlantis_tests_pass() -> None:
    """Atlantis is off by default and builds two isolated servers when on."""
    result = run_hub_tofu("test", "-filter=tests/atlantis.tftest.hcl")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"\b54 passed\b", result.stdout)


def test_hub_never_reads_agent_pem() -> None:
    """No file of the hub names the pem of the agent App."""
    for path in HUB_DIR.rglob("*"):
        if path.suffix in {".tf", ".hcl", ".tftpl", ".sh"} and ".terraform" not in path.parts:
            assert "github-app-platform-deploy-agent.pem" not in path.read_text(), path


def test_hub_validates() -> None:
    """The hub root initialises without backend and validates."""
    result = run_hub_tofu("validate")
    assert result.returncode == 0, result.stdout + result.stderr


def test_headscale_is_pinned() -> None:
    """Cloud-init checks the Headscale package against a version and sha256 from locals."""
    mesh = (HUB_DIR / "mesh.tf").read_text()
    template = (HUB_DIR / "templates" / "cloud-init.yaml.tftpl").read_text()
    assert re.search(r'headscale_version\s*=\s*"\d+\.\d+\.\d+"', mesh)
    assert re.search(r'headscale_sha256\s*=\s*"[0-9a-f]{64}"', mesh)
    assert re.search(
        r"\$\{headscale_sha256\}\s+headscale_\$\{headscale_version\}_linux_amd64\.deb.*sha256sum -c", template
    )


def test_atlantis_is_pinned() -> None:
    """Atlantis, tofu, Traefik and tailscale each have a version and sha256 in locals, and cloud-init checks all four."""
    atlantis = (HUB_DIR / "atlantis.tf").read_text()
    template = (HUB_DIR / "templates" / "atlantis-cloud-init.yaml.tftpl").read_text()
    for name in ("atlantis", "tofu", "traefik", "tailscale"):
        assert re.search(rf'{name}_version\s*=\s*"v?\d+\.\d+\.\d+"', atlantis)
        assert re.search(rf'{name}_sha256\s*=\s*"[0-9a-f]{{64}}"', atlantis)
        assert re.search(rf"\$\{{{name}_sha256\}}\s+.*sha256sum -c", template)


ATLANTIS_UPLOAD_RESOURCES = {"atlantis_files", "atlantis_env", "atlantis_mesh"}
# The upload dir key of each resource, as it appears in atlantis.tf.
ATLANTIS_UPLOAD_KEYS = {
    "atlantis_files": "[each.key]",
    "atlantis_env": "[each.key]",
    "atlantis_mesh": '["${each.key}/mesh"]',
}
# A destination can hold a quoted key, so the value runs to the end of its line.
DESTINATION = re.compile(r'^\s*destination\s*=\s*"(.*)"\s*$', re.MULTILINE)


def atlantis_provisioners() -> dict[str, list[tuple[str, str]]]:
    """Return the (kind, body) provisioners of the Atlantis upload resources, in file order."""
    text = (HUB_DIR / "atlantis.tf").read_text()
    found: dict[str, list[tuple[str, str]]] = {}
    for block in re.finditer(r'resource "terraform_data" "(atlantis_(?:files|env|mesh))" \{.*?\n\}', text, re.DOTALL):
        found[block[1]] = [
            (m[1], m[2]) for m in re.finditer(r'provisioner "(file|remote-exec)" \{(.*?)\n  \}', block[0], re.DOTALL)
        ]
    assert set(found) == ATLANTIS_UPLOAD_RESOURCES
    return found


def test_atlantis_uploads_avoid_tmp() -> None:
    """No file provisioner writes to /tmp; each writes into its upload dir."""
    for name, provisioners in atlantis_provisioners().items():
        files = [body for kind, body in provisioners if kind == "file"]
        assert files, name
        for body in files:
            destination = DESTINATION.search(body)
            assert destination, body
            assert not destination[1].startswith("/tmp"), destination[1]  # noqa: S108
            assert destination[1].startswith(f"${{local.atlantis_upload_dirs{ATLANTIS_UPLOAD_KEYS[name]}}}/"), (
                destination[1]
            )


def test_atlantis_destinations_avoid_tmp() -> None:
    """No file provisioner in atlantis.tf writes to /tmp."""
    destinations = DESTINATION.findall((HUB_DIR / "atlantis.tf").read_text())
    assert destinations
    for destination in destinations:
        assert not destination.startswith("/tmp"), destination  # noqa: S108


def test_atlantis_scripts_avoid_tmp() -> None:
    """Every connection block puts its remote-exec script in the 0700 ~/.ssh of debian."""
    text = (HUB_DIR / "atlantis.tf").read_text()
    assert re.search(
        r'atlantis_script_path\s*=\s*"/home/\$\{local\.atlantis_ssh_user\}/\.ssh/terraform_%RAND%\.sh"', text
    )
    connections = re.findall(r"\n  connection \{(.*?)\n  \}", text, re.DOTALL)
    assert len(connections) == len(ATLANTIS_UPLOAD_RESOURCES)
    for body in connections:
        assert re.search(r"script_path\s*=\s*local\.atlantis_script_path\b", body), body


def test_atlantis_uploads_reach_cleanup() -> None:
    """The upload dir is prepared first and every upload continues on failure."""
    for name, provisioners in atlantis_provisioners().items():
        kind, body = provisioners[0]
        assert kind == "remote-exec", name
        prepare = "local.atlantis_upload_prepare_commands" + ATLANTIS_UPLOAD_KEYS[name]
        assert re.search(rf"inline\s*=\s*{re.escape(prepare)}\s*$", body, re.MULTILINE), name
        assert "on_failure" not in body, name
        for kind, body in provisioners:
            if kind == "file":
                assert re.search(r"on_failure\s*=\s*continue", body), (name, body)
        assert provisioners[-1][0] == "remote-exec", name


def test_headscale_vm_ignores_user_data() -> None:
    """A changed cloud-init never reinstalls the Headscale VM, which holds the node database."""
    mesh = (HUB_DIR / "mesh.tf").read_text()
    instance = re.search(r'resource "ovh_cloud_instance" "headscale" \{.*?\n\}', mesh, re.DOTALL)
    assert instance
    assert re.search(r"ignore_changes\s*=\s*\[[^\]]*\buser_data\b", instance[0])


def test_headscale_vm_ignores_image_and_key() -> None:
    """A new Debian 12 image ID or a new operator key never rebuilds the Headscale VM."""
    mesh = (HUB_DIR / "mesh.tf").read_text()
    instance = re.search(r'resource "ovh_cloud_instance" "headscale" \{.*?\n\}', mesh, re.DOTALL)
    assert instance
    ignored = re.search(r"ignore_changes\s*=\s*\[([^\]]*)\]", instance[0])
    assert ignored
    assert {"user_data", "image_id", "ssh_key_name"} <= {name.strip() for name in ignored[1].split(",")}


def test_atlantis_vm_ignores_user_data() -> None:
    """A changed cloud-init is ignored in place; the cloud-init hash trigger replaces the VM."""
    atlantis = (HUB_DIR / "atlantis.tf").read_text()
    instance = re.search(r'resource "ovh_cloud_instance" "atlantis" \{.*?\n\}', atlantis, re.DOTALL)
    assert instance
    assert re.search(r"ignore_changes\s*=\s*\[[^\]]*\buser_data\b", instance[0])


def test_atlantis_vm_replaced_on_new_pin() -> None:
    """A new cloud-init hash replaces the Atlantis VM through replace_triggered_by."""
    atlantis = (HUB_DIR / "atlantis.tf").read_text()
    instance = re.search(r'resource "ovh_cloud_instance" "atlantis" \{.*?\n\}', atlantis, re.DOTALL)
    assert instance
    lifecycle = re.search(r"lifecycle \{.*", instance[0], re.DOTALL)
    assert lifecycle
    assert re.search(r"replace_triggered_by\s*=\s*\[terraform_data\.atlantis_cloud_init\[each\.key\]\]", lifecycle[0])


def test_mesh_key_stays_out_of_argv() -> None:
    """The key travels over ssh stdout and files, never as an argument or with set -x."""
    shown = run_just("--show", "padc-mesh-key")
    assert "set -x" not in shown
    assert "ssh -i" in shown
    assert "jq -er .key" in shown
    for line in shown.splitlines():
        if re.search(r"\b(tofu|curl)\b", line):
            assert "$key" not in line
            assert "-var=" not in line
    plan = run_just("--show", "padc-hub-plan")
    assert "-var=router_auth_keys" not in plan
    assert '-var="router_auth_keys' not in plan
    assert 'export TF_VAR_router_auth_keys="$' in plan
    assert "--arg k" not in plan
    assert "--arg key" not in plan


def test_mesh_key_file_is_private() -> None:
    """The recipe sets umask 077 and replaces the key file through a new file and mv."""
    shown = run_just("--show", "padc-mesh-key")
    assert "umask 077" in shown
    assert re.search(r'> "\$f\.new"', shown)
    assert 'mv "$f.new" "$f"' in shown
    assert "ovhcloud-padc-router-$env.key" in shown
    assert "set -euo pipefail" in shown


def test_mesh_key_tag_matches_env() -> None:
    """The pre-auth key carries tag:router-<env>, the tag that the ACL auto-approves."""
    shown = run_just("--show", "padc-mesh-key")
    assert '--tags "tag:router-$env"' in shown
    assert "--reusable --expiration 2160h" in shown
    assert "-o json" in shown


def test_router_keys_write_okms_secret() -> None:
    """router-keys.tf writes {"auth_key": key} to mesh/router-auth-key and guards routed environments."""
    keys = (HUB_DIR / "router-keys.tf").read_text()
    assert 'variable "router_auth_keys"' in keys
    assert "sensitive   = true" in keys
    assert "for_each = nonsensitive(toset(keys(var.router_auth_keys)))" in keys
    assert 'path    = "mesh/router-auth-key"' in keys
    assert "jsonencode({ auth_key = var.router_auth_keys[each.key] })" in keys
    code = (HUB_DIR / "headscale.tf").read_text()
    files = re.search(r'resource "terraform_data" "headscale_files" \{.*?\n\}', code, re.DOTALL)
    assert files
    assert re.search(r"precondition\s*\{", files[0])
    assert "ignore_changes" not in keys


def mesh_session_source() -> str:
    """Return the session script and the checks of padc-mesh-probe."""
    script = (REPO_ROOT / "scripts/padc-mesh-session.sh").read_text()
    return f"{script}\n{run_just('--show', '_padc-mesh-probe-checks')}"


@pytest.mark.parametrize("recipe", ["padc-mesh-probe", "padc-atlantis-probe"])
def test_probe_never_touches_system_tailscale(recipe: str) -> None:
    """Every tailscale call of the probe uses the private socket and userspace networking."""
    shown = mesh_session_source() if recipe == "padc-mesh-probe" else run_just("--show", recipe)
    assert "set -x" not in shown
    assert "set -euo pipefail" in shown
    assert "trap " in shown
    assert re.search(r"tailscaled\b[^\n]*--tun=userspace-networking", shown)
    for line in shown.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if re.search(r"(^|[\s;&|(])tailscaled\s", stripped):
            assert "--socket=" in stripped, stripped
            assert "--tun=userspace-networking" in stripped, stripped
        for call in re.finditer(r"(?:^|[\s;&|(])tailscale\s", stripped):
            assert "--socket=" in stripped[call.start() :], stripped
    assert re.search(r"tailscale\s+--socket=\S+\s+up\b", shown)
    assert not re.search(r"tailscale\s+(up|set|down|logout)\b", shown)
    assert "systemctl" not in shown
    assert "--auth-key=file:" in shown
    assert not re.search(r"--auth-key=(?!file:)", shown)


# A shell expansion that holds an address or a key; $label is the only thing a helper prints.
ADDRESS_EXPANSION = re.compile(r"\$(?:\{?[12]\b|\{?(?:ip|public_ip|mesh_ip|host_ip|hub_ip|target|key)\b)")
PRINT_CALL = re.compile(r"(?:^|[\s;&|({])(?:echo|printf)\s")


def test_atlantis_probe_prints_no_address() -> None:
    """No echo or printf of padc-atlantis-probe, also to stderr, expands an address or a key."""
    shown = run_just("--show", "padc-atlantis-probe")
    printed = 0
    for line in shown.splitlines():
        for call in PRINT_CALL.finditer(line):
            printed += 1
            assert not ADDRESS_EXPANSION.search(line[call.start() :]), line
    assert printed > 0
    assert 'atlantis_port_blocked "atlantis-$server:22" "$mesh_ip" 22' in shown
    assert 'outside_blocked "$host:4141" 4141' in shown
    assert 'outside_blocked "$host:443" 443' in shown


def test_atlantis_probe_ssh_errors_stay_in_a_log() -> None:
    """ssh, the mesh join and the private tailscaled write stderr to the temp dir, not the terminal."""
    shown = run_just("--show", "padc-atlantis-probe")
    wrappers = [line.strip() for line in shown.splitlines() if re.match(r"\s*(hub_ssh|vm_ssh)\(\) \{ ssh ", line)]
    assert len(wrappers) == 2
    for wrapper in wrappers:
        assert '2>>"$tmp/ssh.log"' in wrapper, wrapper
    assert re.search(r"tailscale\s+--socket=\S+\s+up\b[^\n]*>\"\$tmp/up\.log\" 2>&1", shown)
    assert '>"$tmp/tailscaled.log" 2>&1 &' in shown
    assert 'jq -er .key > "$tmp/auth.key"' in shown
    assert not re.search(r"(^|\s)key=", shown)


def test_atlantis_probe_picks_online_node() -> None:
    """The mesh IP comes from the node with tag:atlantis-<server> that is online."""
    shown = run_just("--show", "padc-atlantis-probe")
    lines = [line for line in shown.splitlines() if line.strip().startswith("mesh_ip=")]
    assert len(lines) == 1
    assert "headscale nodes list -o json" in lines[0]
    assert '--arg tag "tag:atlantis-$server"' in lines[0]
    assert "select(.online == true)" in lines[0]
    assert "index($tag)" in lines[0]


def test_atlantis_probe_curl_bypasses_proxies() -> None:
    """Every curl of padc-atlantis-probe either goes through the mesh SOCKS proxy or uses --noproxy '*'."""
    shown = run_just("--show", "padc-atlantis-probe")
    curls = [line for line in shown.splitlines() if re.search(r"(?:^|[\s\"(])curl\s+-", line)]
    assert len(curls) >= 3
    for line in curls:
        assert '--socks5-hostname "$proxy"' in line or "--noproxy '*'" in line, line
    assert "--resolve $host:443:127.0.0.1 https://$host$path" in shown


def test_atlantis_probe_names_host_per_server() -> None:
    """The recipe checks the server first and maps nonprod to dev and prod to prod, as local.atlantis_servers does."""
    shown = run_just("--show", "padc-atlantis-probe")
    assert "set -euo pipefail" in shown
    assert "set -x" not in shown
    assert "server={{ quote(server) }}" in shown
    assert "{{ server }}" not in shown
    assert shown.index("server={{ quote(server) }}") < shown.index('case "$server" in')
    assert "nonprod) zone_env=dev ;;" in shown
    assert "prod) zone_env=prod ;;" in shown
    assert f'host="atlantis.$zone_env.{ZONE_VARIABLE}"' in shown
    servers = (HUB_DIR / "atlantis.tf").read_text()
    assert 'nonprod = { envs = ["dev", "stage"], command = "atlantis", zone_env = "dev" }' in servers
    assert 'prod    = { envs = ["prod"], command = "atlantis-prod", zone_env = "prod" }' in servers


def test_atlantis_probe_checks_six_things() -> None:
    """The probe checks the public path, the closed ports outside the mesh, the UI and port 22 in the mesh."""
    shown = run_just("--show", "padc-atlantis-probe")
    assert "public_check 1 GET / 404" in shown
    assert "public_check 2 GET /events 404" in shown
    assert "public_status POST /events" in shown
    assert '[ "$code" -ge 400 ] && [ "$code" -le 499 ] && [ "$code" != 404 ]' in shown
    assert "atlantis_public_ips" in shown
    assert "mesh_login_server" in shown
    assert '--hostname="probe-atlantis-$server"' in shown
    assert "--expiration 10m" in shown
    assert '"http://$mesh_ip:4141/"' in shown
    assert "grep -qi atlantis" in shown
    assert shown.index('"http://$mesh_ip:4141/"') < shown.index('atlantis_port_blocked "atlantis-$server:22"')
    assert re.search(r"trap '?cleanup'? EXIT", shown)
    assert "headscale nodes delete --identifier" in shown
    assert shown.rstrip().endswith('exit "$status"')


def test_probe_names_login_server_and_hostname() -> None:
    """The probe joins the hub tailnet as probe-<env> and accepts the advertised routes."""
    shown = mesh_session_source()
    assert "--login-server=" in shown
    assert "--accept-routes" in shown
    assert '--hostname="probe-$env"' in shown
    assert "mesh_login_server" in shown
    assert "--expiration 10m" in shown
    assert "--reusable" not in shown


def test_probe_proves_four_things_through_socks() -> None:
    """The probe reaches the API through the mesh and fails on port 22, 10250 and the mesh IP."""
    shown = run_just("--show", "_padc-mesh-probe-checks")
    assert '--proxy-url="socks5://$proxy"' in shown
    assert "kubectl get nodes -o wide" in shown
    assert 'proxy="$MESH_PROXY"' in shown
    assert '--socks5-hostname "$proxy"' in shown
    assert "/version" in shown
    assert "mesh_router_private_ip" in shown
    for port in ("22", "10250"):
        assert f":{port}" in shown or f" {port}" in shown
    assert 'port_blocked "$router_ip" 22' in shown
    assert 'port_blocked "$node_ip" 10250' in shown
    assert 'port_blocked "$mesh_ip" 22' in shown


def test_probe_checks_skip_ssh_config() -> None:
    """The checks call ssh with -F none, so the sandbox of a controller-run cannot break them."""
    calls = re.findall(r"\bssh -[^\n]*", run_just("--show", "_padc-mesh-probe-checks"))
    assert calls
    assert all(call.startswith("ssh -F none ") for call in calls)


def test_env_roots_output_router_private_ip() -> None:
    """Each env root exposes the router private IP, so the probe can test port 22 on it."""
    for env in ENVIRONMENTS:
        outputs = (OVHCLOUD_DIR / "lakehouse" / "envs" / env / "outputs.tf").read_text()
        assert 'output "mesh_router_private_ip"' in outputs
        assert "one(module.mesh_router[*].private_ip)" in outputs


def test_probe_checks_open_path_before_blocked_ones() -> None:
    """A granted control dial on the API port comes before every blocked check, and failure exits non-zero."""
    shown = run_just("--show", "_padc-mesh-probe-checks")
    control = shown.index('dial "$api_host" 443')
    assert control < shown.index('port_blocked "$router_ip" 22')
    assert control < shown.index('port_blocked "$node_ip" 10250')
    assert control < shown.index('port_blocked "$mesh_ip" 22')
    assert '"$dial_granted" != yes' in shown
    assert re.search(r"control failed.*\n\s*exit 1", shown)
    assert shown.rstrip().endswith('exit "$status"')


def test_probe_blocked_needs_a_socks_answer() -> None:
    """Only curl exit 97, 28 or 7 with a SOCKS5 failure reply counts as blocked, other failures are errors."""
    shown = run_just("--show", "_padc-mesh-probe-checks")
    assert '"$dial_rc" = 97' in shown
    assert '"$dial_rc" = 28' in shown
    assert '"$dial_rc" = 7' in shown
    assert "SOCKS5 connect to .* failed" in shown
    assert re.search(r"error \(curl exit.*\n\s*status=1", shown)


def test_mesh_recipes_quote_env_first() -> None:
    """Both mesh recipes bind env with quote() and check it before any other use."""
    for recipe in ("padc-mesh-key", "padc-mesh-probe"):
        shown = run_just("--show", recipe)
        assert "env={{ quote(env) }}" in shown
        assert "{{ env }}" not in shown
        assert shown.index("env={{ quote(env) }}") < shown.index('case "$env" in')


def test_mesh_key_stops_after_the_plan() -> None:
    """padc-mesh-key plans the hub and asks for a review, so the apply stays a separate step."""
    shown = run_just("--show", "padc-mesh-key")
    assert "just padc-hub-plan" in shown
    assert "just padc-hub-apply" not in shown.replace("then run: just padc-hub-apply", "")
    assert "review the plan, then run: just padc-hub-apply" in shown


def test_atlantis_mesh_key_recipe() -> None:
    """padc-atlantis-mesh-key makes a tagged key per server and keeps it out of argv."""
    shown = run_just("--show", "padc-atlantis-mesh-key")
    assert "set -euo pipefail" in shown
    assert "set -x" not in shown
    assert "umask 077" in shown
    assert "server={{ quote(server) }}" in shown
    assert "{{ server }}" not in shown
    assert shown.index("server={{ quote(server) }}") < shown.index('case "$server" in nonprod|prod) ;;')
    assert (
        'sudo headscale preauthkeys create --reusable --expiration 2160h --tags "tag:atlantis-$server" -o json'
        " | jq -er .key)" in shown
    )
    assert 'f="$cfg/ovhcloud-padc-atlantis-$server.key"' in shown
    assert re.search(r"printf 'ATLANTIS_%s_MESH_AUTH_KEY=%s\\n' .*> \"\$f\.new\" && mv \"\$f\.new\" \"\$f\"", shown)
    for line in shown.splitlines():
        if "$key" in line:
            assert line.strip().startswith("printf "), line
    assert "just padc-hub-plan" in shown
    assert "review the plan, then run: just padc-hub-apply" in shown


def atlantis_mesh_block() -> str:
    """Return the terraform_data.atlantis_mesh block of atlantis.tf."""
    text = (HUB_DIR / "atlantis.tf").read_text()
    block = re.search(r'resource "terraform_data" "atlantis_mesh" \{.*?\n\}', text, re.DOTALL)
    assert block
    return block[0]


def test_atlantis_mesh_triggers_skip_key() -> None:
    """A new mesh key leaves a logged-in VM alone: only the VM and the commands replace the join."""
    triggers = re.search(
        r"triggers_replace\s*=\s*sha256\(join\(\"\", \[\n(.*?)\n  \]\)\)", atlantis_mesh_block(), re.DOTALL
    )
    assert triggers
    entries = {line.strip().rstrip(",") for line in triggers[1].splitlines() if line.strip()}
    assert entries == {
        "ovh_cloud_instance.atlantis[each.key].id",
        'sha256(join("\\n", local.atlantis_mesh_commands[each.key]))',
        'sha256(join("\\n", local.atlantis_upload_prepare_commands["${each.key}/mesh"]))',
    }


def test_atlantis_mesh_needs_key_message() -> None:
    """A missing mesh key file fails the plan and names the recipe that makes it."""
    block = atlantis_mesh_block()
    assert re.search(r"condition\s*=\s*fileexists\(local\.atlantis_mesh_key_files\[each\.key\]\)", block)
    assert (
        'error_message = "Atlantis ${each.key} needs a mesh key. Run just padc-atlantis-mesh-key ${each.key}."' in block
    )
    assert re.search(r"depends_on\s*=\s*\[terraform_data\.headscale_files\]", block)


def test_probe_closes_direct_path_first() -> None:
    """The probe runs the direct check, without the proxy, before the control dial."""
    shown = run_just("--show", "_padc-mesh-probe-checks")
    direct = [line for line in shown.splitlines() if "--noproxy" in line and "/version" in line]
    assert len(direct) == 1
    assert "--socks5" not in direct[0]
    assert shown.index(direct[0]) < shown.index('dial "$api_host" 443')
    assert "API reachable without the mesh: break-glass still open" in shown
    lines = [line.strip() for line in shown.splitlines()]
    assert lines.count("check_direct") == 1
    assert lines.index("status=0") < lines.index("check_direct") < lines.index("check_control")


def test_probe_checks_router_routes_in_status() -> None:
    """The router peer must hold the subnet and the API /32 in PrimaryRoutes before the control dial."""
    shown = run_just("--show", "_padc-mesh-probe-checks")
    status = [line for line in shown.splitlines() if "status --json" in line]
    assert len(status) == 1
    assert '--socket="$sock"' in status[0]
    assert "PrimaryRoutes" in status[0]
    assert '"tag:router-$env"' in status[0]
    assert shown.index(status[0]) < shown.index('dial "$api_host" 443')


def test_probe_control_failure_names_operators() -> None:
    """A failed control dial tells the operator that probe belongs in TF_VAR_operators."""
    shown = run_just("--show", "_padc-mesh-probe-checks")
    assert "probe (the ACL holds probe@) is in TF_VAR_operators" in shown


def test_router_keys_refuse_an_empty_key() -> None:
    """router-keys.tf validates that no key is empty, so a missing key line never reaches OKMS."""
    keys = (HUB_DIR / "router-keys.tf").read_text()
    assert re.search(r"validation\s*\{[^}]*length\(k\) > 0", keys)


def test_headscale_vm_cannot_be_destroyed() -> None:
    """The Headscale VM holds the node database, so prevent_destroy guards it."""
    mesh = (HUB_DIR / "mesh.tf").read_text()
    instance = re.search(r'resource "ovh_cloud_instance" "headscale" \{.*?\n\}', mesh, re.DOTALL)
    assert instance
    assert re.search(r"prevent_destroy\s*=\s*true", instance[0])
    assert "try(local.headscale_image_ids[0], null)" in instance[0]
    assert "try(local.headscale_flavor_ids[0], null)" in instance[0]


def test_headscale_files_follow_the_vm() -> None:
    """A replaced Headscale VM triggers a new copy of the config, the policy and the records."""
    code = (HUB_DIR / "headscale.tf").read_text()
    assert re.search(r"triggers_replace\s*=\s*sha256\(join\(\"\", \[ovh_cloud_instance\.headscale\.id,", code)


def test_headscale_files_sync_firewall() -> None:
    """headscale_files reinstalls and reloads the nftables ruleset when it changes."""
    code = (HUB_DIR / "headscale.tf").read_text()
    files = re.search(r'resource "terraform_data" "headscale_files" \{.*?\n\}', code, re.DOTALL)
    assert files
    block = files[0]
    triggers = re.search(r"triggers_replace\s*=\s*sha256\(join\(\"\", \[([^\]]*)\]", block)
    assert triggers
    assert "local.headscale_nftables" in triggers[1]
    assert re.search(
        r'provisioner "file" \{\s*content\s*=\s*local\.headscale_nftables\s*destination\s*=\s*"/tmp/nftables\.conf"',
        block,
    )
    inline = re.search(r"inline\s*=\s*\[(.*?)\n\s*\]", block, re.DOTALL)
    assert inline
    lines = [line.strip().strip(",").strip('"') for line in inline[1].splitlines() if line.strip()]
    wait = lines.index("sudo cloud-init status --wait")
    install = lines.index("sudo install -m 0644 -o root -g root /tmp/nftables.conf /etc/nftables.conf")
    reload = lines.index("sudo nft -f /etc/nftables.conf")
    assert wait < install < reload
    assert any(line.startswith("rm -f ") and "/tmp/nftables.conf" in line for line in lines)  # noqa: S108


def test_security_groups_default_to_null() -> None:
    """Each VM sets security_group_ids to null when the switch is off, never to []."""
    pad_c = OVHCLOUD_DIR / "lakehouse"
    files = [
        pad_c / "hub" / "mesh.tf",
        pad_c / "hub" / "atlantis.tf",
        pad_c / "modules" / "mesh-router" / "main.tf",
    ]
    for path in files:
        lines = [line for line in path.read_text().splitlines() if line.strip().startswith("security_group_ids")]
        assert len(lines) == 1, path
        assert lines[0].rstrip().endswith(": null"), path
        assert "[]" not in lines[0], path


CURL_8_GRANTED = "* Opened SOCKS connection from 127.0.0.1 port 1 to api.example port 443 (via 127.0.0.1 port 1055)"
CURL_8_REFUSED = "* cannot complete SOCKS5 connection to 10.0.0.5. (1)"
CURL_7_GRANTED = "* SOCKS5 request granted."
CURL_7_REFUSED = "* SOCKS5 connect to 10.0.0.5:22 (remotely resolved) failed: general failure"


def run_probe_dial(tmp_path: Path, curl_stderr: str, curl_rc: int) -> dict[str, str]:
    """Run the dial function of padc-mesh-probe with a fake curl and return its result variables."""
    shown = run_just("--show", "_padc-mesh-probe-checks")
    match = re.search(r"^\s*dial\(\) \{\n.*?^\s*\}$", shown, re.MULTILINE | re.DOTALL)
    assert match, "no dial function in padc-mesh-probe"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_curl = fake_bin / "curl"
    fake_curl.write_text(f"#!/bin/sh\nprintf '%s\\n' '{curl_stderr}' >&2\nexit {curl_rc}\n")
    fake_curl.chmod(0o700)
    script = f'{match.group(0)}\nproxy=localhost:1055\ndial host 443\necho "$dial_granted $dial_socks_reply $dial_rc"\n'
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(  # noqa: S603
        [bash, "-c", script],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"},
    )
    granted, socks_reply, rc = result.stdout.split()
    return {"granted": granted, "socks_reply": socks_reply, "rc": rc}


@pytest.mark.parametrize(
    ("stderr", "rc", "granted", "socks_reply"),
    [
        (CURL_8_GRANTED, 0, "yes", "no"),
        (CURL_7_GRANTED, 0, "yes", "no"),
        (CURL_8_REFUSED, 97, "no", "yes"),
        (CURL_7_REFUSED, 7, "no", "yes"),
        ("* Failed to connect to localhost port 1055", 7, "no", "no"),
    ],
)
def test_probe_dial_reads_curl_messages(tmp_path: Path, stderr: str, rc: int, granted: str, socks_reply: str) -> None:
    """The dial function reads a SOCKS grant and a SOCKS refusal from curl 7 and curl 8."""
    result = run_probe_dial(tmp_path, stderr, rc)
    assert result == {"granted": granted, "socks_reply": socks_reply, "rc": str(rc)}


MESH_TIMEOUT_HINT = '"Connections through the mesh time out" in docs/11-operator-mesh.md'


def run_probe_functions(tmp_path: Path, curl_rc: int, call: str) -> subprocess.CompletedProcess[str]:
    """Run the dial and check functions of padc-mesh-probe with a fake curl that logs each call."""
    shown = run_just("--show", "_padc-mesh-probe-checks")
    functions = re.findall(
        r"^\s*(?:dial|check_direct|check_version|check_control)\(\) \{\n.*?^\s*\}$", shown, re.MULTILINE | re.DOTALL
    )
    assert len(functions) == 4, "padc-mesh-probe lacks dial, check_direct, check_version or check_control"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    calls = tmp_path / "calls"
    fake_curl = fake_bin / "curl"
    fake_curl.write_text(f"#!/bin/sh\necho call >> '{calls}'\nexit {curl_rc}\n")
    fake_curl.chmod(0o700)
    body = "\n".join(functions)
    script = f'{body}\nproxy=localhost:1055\nserver=https://api.example\napi_host=api.example\nstatus=0\n{call}\necho "status=$status"\n'
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(  # noqa: S603
        [bash, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"},
    )
    result.stdout += f"calls={len(calls.read_text().splitlines()) if calls.exists() else 0}\n"
    return result


def test_probe_open_direct_path_sets_status(tmp_path: Path) -> None:
    """A direct /version call that succeeds sets status 1 and lets the other checks run."""
    result = run_probe_functions(tmp_path, 0, "check_direct")
    assert result.returncode == 0, result.stderr
    assert "status=1" in result.stdout
    assert "API reachable without the mesh: break-glass still open" in result.stderr


def test_probe_closed_direct_path_passes(tmp_path: Path) -> None:
    """A direct /version call that fails keeps status 0."""
    result = run_probe_functions(tmp_path, 28, "check_direct")
    assert "status=0" in result.stdout
    assert "API unreachable without the mesh (expected)" in result.stdout


def test_probe_version_fails_on_first_timeout(tmp_path: Path) -> None:
    """A timed-out /version call sets status 1 after one try and names the runbook."""
    result = run_probe_functions(tmp_path, 97, "check_version")
    assert result.returncode == 0, result.stderr
    assert "status=1" in result.stdout
    assert "calls=1" in result.stdout
    assert MESH_TIMEOUT_HINT in result.stderr


def test_probe_version_passes_on_success(tmp_path: Path) -> None:
    """A /version call that succeeds keeps status 0 after one call."""
    result = run_probe_functions(tmp_path, 0, "check_version")
    assert "status=0" in result.stdout
    assert "calls=1" in result.stdout
    assert result.stderr == ""


def test_probe_control_exits_on_first_timeout(tmp_path: Path) -> None:
    """A control dial without a SOCKS grant exits 1 after one try and names the runbook."""
    result = run_probe_functions(tmp_path, 97, "check_control")
    assert result.returncode == 1
    assert "calls=1" in result.stdout
    assert "status=" not in result.stdout
    assert "control failed" in result.stderr
    assert MESH_TIMEOUT_HINT in result.stderr


def test_atlantis_tailscale_pin_matches_router() -> None:
    """The tailscale version and sha256 of the Atlantis VM equal those of the mesh router."""
    router = (HUB_DIR.parent / "modules" / "mesh-router" / "main.tf").read_text()
    atlantis = (HUB_DIR / "atlantis.tf").read_text()
    for key in ("tailscale_version", "tailscale_sha256"):
        pattern = rf'{key}\s*=\s*"([^"]+)"'
        atlantis_match = re.search(pattern, atlantis)
        router_match = re.search(pattern, router)
        assert atlantis_match, key
        assert router_match, key
        assert atlantis_match[1] == router_match[1], key
