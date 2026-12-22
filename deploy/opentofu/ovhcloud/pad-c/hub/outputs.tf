# SPDX-License-Identifier: MPL-2.0

output "parent_name_servers" {
  description = "Name servers of platform.cefero.nl. Set them as the delegation of platform.cefero.nl at the registrar of cefero.nl."
  value       = sort(data.ovh_domain_zone.parent.name_servers)
}

output "dns_client_ids" {
  description = "OAuth2 client ID of the DNS key per environment, DNS_<ENV>_CLIENT_ID in ovhcloud-padc-dns.secrets."
  value       = { for env, client in ovh_me_api_oauth2_client.dns : env => client.client_id }
}

output "dns_client_secrets" {
  description = "OAuth2 client secret of the DNS key per environment, DNS_<ENV>_CLIENT_SECRET in ovhcloud-padc-dns.secrets."
  value       = { for env, client in ovh_me_api_oauth2_client.dns : env => client.client_secret }
  sensitive   = true
}
