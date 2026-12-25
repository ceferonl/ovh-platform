# SPDX-License-Identifier: MPL-2.0
output "bucket" {
  description = "Backup bucket of the recovery test."
  value       = ovh_cloud_storage_object_bucket.restore_test.name
}

output "s3_host" {
  description = "S3 host name of the bucket, without a scheme."
  value       = "s3.${lower(var.storage_region)}.io.cloud.ovh.net"
}

output "s3_region" {
  description = "S3 region of the bucket."
  value       = lower(var.storage_region)
}

output "access_key_id" {
  description = "Access key of the restore test user, which owns the bucket."
  value       = ovh_cloud_project_user_s3_credential.restore_test.access_key_id
  sensitive   = true
}

output "secret_access_key" {
  description = "Secret key of the restore test user."
  value       = ovh_cloud_project_user_s3_credential.restore_test.secret_access_key
  sensitive   = true
}
