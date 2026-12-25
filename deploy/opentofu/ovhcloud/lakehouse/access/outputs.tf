output "vrack_id" {
  description = "The vRack of the environment, TF_VAR_vrack_id of the environment root."
  value       = var.vrack_id
}

output "plan_client_id" {
  description = "Client ID of the plan service account."
  value       = ovh_me_api_oauth2_client.plan.client_id
}

output "plan_client_secret" {
  description = "Client secret of the plan service account."
  value       = ovh_me_api_oauth2_client.plan.client_secret
  sensitive   = true
}

output "apply_client_id" {
  description = "Client ID of the apply service account."
  value       = ovh_me_api_oauth2_client.apply.client_id
}

output "apply_client_secret" {
  description = "Client secret of the apply service account."
  value       = ovh_me_api_oauth2_client.apply.client_secret
  sensitive   = true
}

output "plan_s3_access_key_id" {
  description = "S3 access key of the plan account on the state bucket. Null without state_bucket."
  value       = one(ovh_cloud_project_user_s3_credential.plan_state[*].access_key_id)
  sensitive   = true
}

output "plan_s3_secret_access_key" {
  description = "S3 secret key of the plan account on the state bucket. Null without state_bucket."
  value       = one(ovh_cloud_project_user_s3_credential.plan_state[*].secret_access_key)
  sensitive   = true
}

output "okms_id" {
  description = "ID of the OKMS domain of the environment, okmsid of the ClusterSecretStore, TF_VAR_okms_id of the environment root and okms_id of the hub."
  value       = ovh_okms.this.id
}

output "okms_rest_endpoint" {
  description = "REST endpoint of the OKMS domain, server of the ClusterSecretStore."
  value       = ovh_okms.this.rest_endpoint
}

output "okms_swagger_endpoint" {
  description = "Swagger endpoint of the OKMS domain."
  value       = ovh_okms.this.swagger_endpoint
}

output "eso_okms_token" {
  description = "Personal access token of the ESO reader user."
  value       = ovh_me_identity_user_token.eso.token
  sensitive   = true
}

output "integration_okms_id" {
  description = "ID of the OKMS domain of the integration layer, okmsid of its ClusterSecretStore."
  value       = ovh_okms.integration.id
}

output "integration_okms_rest_endpoint" {
  description = "REST endpoint of the integration OKMS domain, server of its ClusterSecretStore."
  value       = ovh_okms.integration.rest_endpoint
}

output "integration_eso_okms_token" {
  description = "Personal access token of the integration ESO reader user."
  value       = ovh_me_identity_user_token.eso_integration.token
  sensitive   = true
}
