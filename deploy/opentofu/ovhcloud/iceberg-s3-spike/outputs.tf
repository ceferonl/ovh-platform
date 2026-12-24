# SPDX-License-Identifier: MPL-2.0
output "bucket" {
  description = "Bucket of the Iceberg S3 spike."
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

output "owner_access_key_id" {
  description = "Access key of the owner of the bucket."
  value       = ovh_cloud_project_user_s3_credential.owner.access_key_id
  sensitive   = true
}

output "owner_secret_access_key" {
  description = "Secret key of the owner."
  value       = ovh_cloud_project_user_s3_credential.owner.secret_access_key
  sensitive   = true
}

output "reader_keys" {
  description = "S3 keys per reader."
  value = {
    for name, credential in ovh_cloud_project_user_s3_credential.reader : name => {
      access_key_id     = credential.access_key_id
      secret_access_key = credential.secret_access_key
    }
  }
  sensitive = true
}
