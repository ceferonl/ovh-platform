"""Check the pad C hub OpenTofu root offline, without credentials."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
OVHCLOUD_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud"
HUB_DIR = OVHCLOUD_DIR / "pad-c" / "hub"

PLACEHOLDER = re.compile(r"CHANGE_ME_[A-Z0-9_]+")
ENV_ZONES = {
    "prod": "prod.hhs.platform.cefero.nl",
    "stage": "stage.hhs.platform.cefero.nl",
    "dev": "dev.hhs.platform.cefero.nl",
}


def test_hub_zones_match_spec() -> None:
    """The hub orders platform.cefero.nl and one zone per HHs environment."""
    dns = (HUB_DIR / "dns.tf").read_text()
    assert 'parent_zone = "platform.cefero.nl"' in dns
    env_zones = dict(re.findall(r'^\s*(dev|stage|prod)\s*=\s*"([^"]+)"', dns, re.MULTILINE))
    assert env_zones == ENV_ZONES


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
    assert re.search(r"zone\s*=\s*ovh_domain_zone\.parent\.name", records[0])
    assert "setproduct(keys(local.env_zones), local.ns_indexes)" in records[0]
    assert re.search(r'subdomain\s*=\s*"\$\{each\.value\.env\}\.hhs"', records[0])


def test_delegation_keys_are_static() -> None:
    """NS records iterate over fixed indexes, never over name_servers of a new zone."""
    dns = (HUB_DIR / "dns.tf").read_text()
    assert "for_each = toset(ovh_domain_zone" not in dns
    assert re.search(r"ns_indexes\s*=\s*\[0,\s*1\]", dns)


def test_zone_order_uses_catalog_price() -> None:
    """Zone duration and pricing mode come from the catalog, with the stub template."""
    dns = (HUB_DIR / "dns.tf").read_text()
    assert 'data "ovh_order_cart_product_plan" "zone"' in dns
    assert "selected_price[0].duration" in dns
    assert '"P1M"' not in dns
    assert 'value = "stub"' in dns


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
}


def test_dns_key_actions_are_records_only() -> None:
    """The DNS keys may read the zone and manage records, and nothing else."""
    keys = (HUB_DIR / "keys.tf").read_text()
    actions = re.search(r"dns_record_actions\s*=\s*\[([^\]]*)\]", keys, re.DOTALL)
    assert actions
    assert set(re.findall(r'"([^"]+)"', actions[1])) == DNS_RECORD_ACTIONS


def test_dns_key_policy_is_own_zone_only() -> None:
    """Each policy names one resource: the zone of its own environment."""
    keys = (HUB_DIR / "keys.tf").read_text()
    policy = re.search(r'resource "ovh_iam_policy" "dns" \{.*?\n\}', keys, re.DOTALL)
    assert policy
    assert re.search(r"resources\s*=\s*\[ovh_domain_zone\.env\[each\.key\]\.urn\]", policy[0])
    assert "ovh_domain_zone.parent" not in policy[0]
    assert "for_each = local.env_zones" in policy[0]


def test_dns_key_identity_is_its_client() -> None:
    """Each policy binds only the OAuth2 client of its own environment."""
    keys = (HUB_DIR / "keys.tf").read_text()
    assert re.search(r"identities\s*=\s*\[ovh_me_api_oauth2_client\.dns\[each\.key\]\.identity\]", keys)


HUB_VARIABLES = {"OVH_ENDPOINT", "OVH_CLIENT_ID", "OVH_CLIENT_SECRET"}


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
    """The hub operator file needs only the three provider variables, as CHANGE_ME_ values."""
    text = (HUB_DIR / "secrets.sh.example").read_text()
    exports = dict(re.findall(r'^export (\w+)="([^"]*)"$', text, re.MULTILINE))
    assert set(exports) == HUB_VARIABLES
    assert all(PLACEHOLDER.fullmatch(value) for value in exports.values()), exports


def test_hub_plan_state_is_private() -> None:
    """padc-hub-plan keeps state and plan in ~/.config/srdp-hhs with umask 077."""
    shown = run_just("--show", "padc-hub-plan")
    assert "umask 077 && cd deploy/opentofu/ovhcloud/pad-c/hub" in shown
    assert "$HOME/.config/srdp-hhs/ovhcloud-padc-hub.tfstate" in shown
    assert "$HOME/.config/srdp-hhs/ovhcloud-hub.secrets" in shown
    assert '-out="$HOME/.config/srdp-hhs/ovhcloud-padc-hub.tfplan"' in shown


def test_hub_apply_uses_saved_plan() -> None:
    """padc-hub-apply applies only the reviewed plan file, without a prompt."""
    shown = run_just("--show", "padc-hub-apply")
    assert 'tofu apply -input=false "$HOME/.config/srdp-hhs/ovhcloud-padc-hub.tfplan"' in shown
    assert "-auto-approve" not in shown


def test_dns_keys_go_to_secrets_file() -> None:
    """padc-hub-apply writes the DNS keys to a mode 600 file, never to stdout."""
    shown = run_just("--show", "padc-hub-apply")
    assert "$HOME/.config/srdp-hhs/ovhcloud-padc-dns.secrets" in shown
    assert "chmod 600" in shown
    assert all(f"DNS_{env}_CLIENT_SECRET=" in shown for env in ("DEV", "STAGE", "PROD"))


def test_hub_has_no_destroy_recipe() -> None:
    """Zones and delegation stay when an environment goes (spec C14)."""
    assert "padc-hub-destroy" not in run_just("--summary")


def test_key_check_covers_every_other_zone() -> None:
    """The dev key must be refused in the stage, prod and parent zones."""
    shown = run_just("--show", "padc-dns-key-check")
    refused = re.findall(r"^\s*attempt (\S+) \S+ 403$", shown, re.MULTILINE)
    assert refused == [ENV_ZONES["stage"], ENV_ZONES["prod"], "platform.cefero.nl"]


def test_key_check_keeps_secrets_out_of_argv() -> None:
    """padc-dns-key-check passes the credentials through curl --config, not as arguments."""
    shown = run_just("--show", "padc-dns-key-check")
    assert "--config <(printf" in shown
    argv_credential = r"(-H|--header|-u|--user|-d|--data\S*)\s+[\"']?(Authorization|client_secret|client_id)[^\n]*\$"
    assert not re.search(argv_credential, shown)
    assert "set -x" not in shown
