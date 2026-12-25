# SPDX-License-Identifier: MPL-2.0
output "bucket" {
  description = "Name of the backup bucket."
  value       = ovh_cloud_storage_object_bucket.this.name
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
  description = "Access key of the user that owns the bucket."
  value       = ovh_cloud_project_user_s3_credential.owner.access_key_id
  sensitive   = true
}

output "secret_access_key" {
  description = "Secret key of the user that owns the bucket."
  value       = ovh_cloud_project_user_s3_credential.owner.secret_access_key
  sensitive   = true
}

output "writer_access_key_id" {
  description = "Access key of the user that only writes backups."
  value       = ovh_cloud_project_user_s3_credential.writer.access_key_id
  sensitive   = true
}

output "writer_secret_access_key" {
  description = "Secret key of the user that only writes backups."
  value       = ovh_cloud_project_user_s3_credential.writer.secret_access_key
  sensitive   = true
}
