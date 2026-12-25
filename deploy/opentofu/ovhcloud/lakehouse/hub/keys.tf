# SPDX-License-Identifier: MPL-2.0

locals {
  # Read the zone and its SOA, and manage its records. external-dns reads
  # the SOA serial before each change. No zone-level management (DNSSEC,
  # reset), so no wildcard action.
  dns_record_actions = [
    "dnsZone:apiovh:get",
    "dnsZone:apiovh:record/get",
    "dnsZone:apiovh:record/create",
    "dnsZone:apiovh:record/edit",
    "dnsZone:apiovh:record/delete",
    "dnsZone:apiovh:refresh",
    "dnsZone:apiovh:soa/get",
  ]
}

resource "ovh_me_api_oauth2_client" "dns" {
  for_each = local.env_zones

  name        = "platform-dns-${each.key}"
  description = "DNS records of ${each.value}, for external-dns and Traefik of ${each.key}."
  flow        = "CLIENT_CREDENTIALS"
}

resource "ovh_iam_policy" "dns" {
  for_each = local.env_zones

  name        = "platform-dns-${each.key}"
  description = "Manage records in ${each.value} only."
  identities  = [ovh_me_api_oauth2_client.dns[each.key].identity]
  resources   = [data.ovh_domain_zone.env[each.key].urn]
  allow       = local.dns_record_actions
}
