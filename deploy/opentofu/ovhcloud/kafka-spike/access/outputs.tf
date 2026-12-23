output "client_id" {
  description = "Client ID of the spike client."
  value       = ovh_me_api_oauth2_client.kafka_spike.client_id
}

output "client_secret" {
  description = "Client secret of the spike client."
  value       = ovh_me_api_oauth2_client.kafka_spike.client_secret
  sensitive   = true
}
