output "vrack_id" {
  description = "The vRack of the environment, TF_VAR_vrack_id of the environment root."
  value       = var.vrack_id
}

output "okms_id" {
  description = "The Secret Manager of the environment, TF_VAR_okms_id of the environment root and the hub."
  value       = ovh_okms.this.id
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
