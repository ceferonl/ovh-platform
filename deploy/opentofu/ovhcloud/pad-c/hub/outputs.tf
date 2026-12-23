# SPDX-License-Identifier: MPL-2.0

output "parent_name_servers" {
  description = "Name servers of the parent zone. Set them as its delegation when another party hosts the domain above it."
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

output "mesh_public_ip" {
  description = "Public IPv4 address of the Headscale VM."
  value       = local.mesh_public_ip
}

output "mesh_login_server" {
  description = "Headscale URL for tailscale up --login-server and for mesh_login_server in envs/<env>."
  value       = "https://${local.mesh_hostname}"
}

output "atlantis_public_ips" {
  description = "Public IPv4 address per Atlantis server. Set them as TF_VAR_atlantis_cidr in each environment."
  value       = local.atlantis_public_ips
}
