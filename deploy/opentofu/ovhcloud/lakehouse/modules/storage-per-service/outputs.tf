# SPDX-License-Identifier: MPL-2.0
output "s3_host" {
  description = "S3 endpoint without scheme, for ducklakeStorage.s3.endpoint."
  value       = "s3.${lower(var.storage_region)}.io.cloud.ovh.net"
}

output "s3_region" {
  description = "S3 region, for ducklakeStorage.s3.region."
  value       = lower(var.storage_region)
}

output "bucket" {
  description = "Bucket of the lake data files, for ducklakeStorage.s3.bucket."
  value       = ovh_cloud_storage_object_bucket.lake.name
}

output "services" {
  description = "Layers and write right of each service."
  value       = local.services
}

output "service_keys" {
  description = "key-id and secret of each service, for the Secret srdp-ducklake-s3-<service>."
  value = {
    for name, key in ovh_cloud_project_user_s3_credential.service :
    name => { "key-id" = key.access_key_id, secret = key.secret_access_key }
  }
  sensitive = true
}

output "owner_access_key_id" {
  description = "Access key ID of the bucket owner."
  value       = ovh_cloud_project_user_s3_credential.owner.access_key_id
  sensitive   = true
}

output "owner_secret_access_key" {
  description = "Secret access key of the bucket owner."
  value       = ovh_cloud_project_user_s3_credential.owner.secret_access_key
  sensitive   = true
}
