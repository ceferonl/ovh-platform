output "client_id" {
  description = "Client ID of the trial client."
  value       = ovh_me_api_oauth2_client.netproef.client_id
}

output "client_secret" {
  description = "Client secret of the trial client."
  value       = ovh_me_api_oauth2_client.netproef.client_secret
  sensitive   = true
}
