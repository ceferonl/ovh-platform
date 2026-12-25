# SPDX-License-Identifier: MPL-2.0
output "bucket" {
  description = "Name of the backup bucket."
  value       = module.backup_bucket.bucket
}

output "s3_host" {
  description = "S3 host name of the bucket, without a scheme."
  value       = module.backup_bucket.s3_host
}

output "s3_region" {
  description = "S3 region of the bucket."
  value       = module.backup_bucket.s3_region
}

output "access_key_id" {
  description = "Access key of the user that owns the bucket."
  value       = module.backup_bucket.access_key_id
  sensitive   = true
}

output "secret_access_key" {
  description = "Secret key of the user that owns the bucket."
  value       = module.backup_bucket.secret_access_key
  sensitive   = true
}

output "writer_access_key_id" {
  description = "Access key of the user that only writes backups."
  value       = module.backup_bucket.writer_access_key_id
  sensitive   = true
}

output "writer_secret_access_key" {
  description = "Secret key of the user that only writes backups."
  value       = module.backup_bucket.writer_secret_access_key
  sensitive   = true
}
