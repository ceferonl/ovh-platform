output "state_bucket" {
  description = "Bucket that holds the state of the main stack, bucket in scaleway-backend.hcl."
  value       = scaleway_object_bucket.state.name
}

output "s3_endpoint" {
  description = "S3 endpoint URL, endpoints.s3 in scaleway-backend.hcl."
  value       = "https://s3.${local.region}.scw.cloud"
}

output "region" {
  description = "S3 region, region in scaleway-backend.hcl."
  value       = local.region
}
