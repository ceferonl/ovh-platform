"""Check the pad C hub OpenTofu root offline, without credentials."""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OVHCLOUD_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud"
HUB_DIR = OVHCLOUD_DIR / "pad-c" / "hub"

ENV_ZONES = {
    "prod": "hhs.platform.cefero.nl",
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
    assert len(ns_blocks) == 2
    assert all(target.endswith("}.") for target in ns_blocks), ns_blocks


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
