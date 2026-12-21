output "kubeconfig" {
  description = "Kubeconfig of the MKS cluster, written by just prod-use-kubeconfig."
  value       = ovh_cloud_project_kube.srdp.kubeconfig
  sensitive   = true
}

output "kubernetes_version" {
  description = "Kubernetes version of the MKS cluster."
  value       = ovh_cloud_project_kube.srdp.version
}

output "s3_host" {
  description = "S3 endpoint without scheme, for ducklakeStorage.s3.endpoint."
  value       = "s3.${lower(var.storage_region)}.io.cloud.ovh.net"
}

output "s3_region" {
  description = "S3 region, for ducklakeStorage.s3.region."
  value       = lower(var.storage_region)
}

output "ducklake_bucket" {
  description = "Bucket of the DuckLake data files, for ducklakeStorage.s3.bucket."
  value       = ovh_cloud_storage_object_bucket.ducklake.name
}

output "ducklake_writer_access_key_id" {
  description = "key-id in the Secret srdp-ducklake-s3-writer."
  value       = ovh_cloud_project_user_s3_credential.ducklake_writer.access_key_id
  sensitive   = true
}

output "ducklake_writer_secret_access_key" {
  description = "secret in the Secret srdp-ducklake-s3-writer."
  value       = ovh_cloud_project_user_s3_credential.ducklake_writer.secret_access_key
  sensitive   = true
}

output "ducklake_reader_access_key_id" {
  description = "key-id in the Secret srdp-ducklake-s3-reader."
  value       = ovh_cloud_project_user_s3_credential.ducklake_reader.access_key_id
  sensitive   = true
}

output "ducklake_reader_secret_access_key" {
  description = "secret in the Secret srdp-ducklake-s3-reader."
  value       = ovh_cloud_project_user_s3_credential.ducklake_reader.secret_access_key
  sensitive   = true
}
