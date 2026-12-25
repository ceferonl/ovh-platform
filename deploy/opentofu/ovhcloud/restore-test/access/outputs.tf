# SPDX-License-Identifier: MPL-2.0
output "client_id" {
  description = "Client ID of the restore test client."
  value       = ovh_me_api_oauth2_client.restore_test.client_id
}

output "client_secret" {
  description = "Client secret of the restore test client."
  value       = ovh_me_api_oauth2_client.restore_test.client_secret
  sensitive   = true
}
