output "state_bucket" {
  description = "Bucket that holds the state of the main stack."
  value       = ovh_cloud_storage_object_bucket.state.name
}

output "s3_endpoint" {
  description = "S3 endpoint URL for backend.hcl."
  value       = "https://s3.${lower(var.storage_region)}.io.cloud.ovh.net"
}

output "s3_region" {
  description = "S3 region for backend.hcl."
  value       = lower(var.storage_region)
}

output "state_access_key_id" {
  description = "Access key of the state user, AWS_ACCESS_KEY_ID in secrets.sh."
  value       = ovh_cloud_project_user_s3_credential.state.access_key_id
  sensitive   = true
}

output "state_secret_access_key" {
  description = "Secret key of the state user, AWS_SECRET_ACCESS_KEY in secrets.sh."
  value       = ovh_cloud_project_user_s3_credential.state.secret_access_key
  sensitive   = true
}
