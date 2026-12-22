# SPDX-License-Identifier: MPL-2.0
output "bucket" {
  description = "Bucket of the Iceberg spike."
  value       = ovh_cloud_storage_object_bucket.iceberg.name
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
  description = "Access key of the spike user, ICEBERG_SPIKE_S3_ACCESS_KEY_ID in iceberg-spike.secrets."
  value       = ovh_cloud_project_user_s3_credential.iceberg.access_key_id
  sensitive   = true
}

output "secret_access_key" {
  description = "Secret key of the spike user, ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY in iceberg-spike.secrets."
  value       = ovh_cloud_project_user_s3_credential.iceberg.secret_access_key
  sensitive   = true
}
