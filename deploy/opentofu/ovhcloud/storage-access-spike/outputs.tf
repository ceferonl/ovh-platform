# SPDX-License-Identifier: MPL-2.0
output "bucket" {
  description = "Bucket of the storage access spike."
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

output "seed_access_key_id" {
  description = "Access key of the seed user, which owns the bucket."
  value       = ovh_cloud_project_user_s3_credential.seed.access_key_id
  sensitive   = true
}

output "seed_secret_access_key" {
  description = "Secret key of the seed user."
  value       = ovh_cloud_project_user_s3_credential.seed.secret_access_key
  sensitive   = true
}

output "layer_keys" {
  description = "S3 keys per layer and generation, keyed as <layer>_<generation>."
  value = {
    for name, credential in ovh_cloud_project_user_s3_credential.layer : name => {
      access_key_id     = credential.access_key_id
      secret_access_key = credential.secret_access_key
    }
  }
  sensitive = true
}
