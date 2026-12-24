# SPDX-License-Identifier: MPL-2.0
output "bucket" {
  description = "Bucket of the DuckLake S3 spike."
  value       = ovh_cloud_storage_object_bucket.spike.name
}

output "s3_endpoint" {
  description = "S3 endpoint URL of the bucket."
  value       = "https://s3.${lower(var.storage_region)}.io.cloud.ovh.net"
}

output "s3_region" {
  description = "S3 region of the bucket."
  value       = lower(var.storage_region)
}

output "access_key_id" {
  description = "Access key of the spike user, which owns the bucket."
  value       = ovh_cloud_project_user_s3_credential.spike.access_key_id
  sensitive   = true
}

output "secret_access_key" {
  description = "Secret key of the spike user."
  value       = ovh_cloud_project_user_s3_credential.spike.secret_access_key
  sensitive   = true
}
