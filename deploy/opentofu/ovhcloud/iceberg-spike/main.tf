# SPDX-License-Identifier: MPL-2.0
# Bucket and S3 user of the Iceberg spike (#94). The user may only touch this bucket.
resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  iceberg_bucket = "srdp-hhs-iceberg-spike-${random_id.suffix.hex}"
}

resource "ovh_cloud_project_user" "iceberg" {
  service_name = var.service_name
  description  = "srdp-hhs Iceberg spike (Lakekeeper and DuckDB)"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "iceberg" {
  service_name = ovh_cloud_project_user.iceberg.service_name
  user_id      = ovh_cloud_project_user.iceberg.id
}

resource "ovh_cloud_storage_object_bucket" "iceberg" {
  service_name  = var.service_name
  name          = local.iceberg_bucket
  region        = var.storage_region
  owner_user_id = ovh_cloud_project_user.iceberg.id
}

resource "ovh_cloud_project_user_s3_policy" "iceberg" {
  service_name = ovh_cloud_project_user.iceberg.service_name
  user_id      = ovh_cloud_project_user.iceberg.id
  policy = jsonencode({
    Statement = [{
      Sid    = "IcebergSpikeBucketOnly"
      Effect = "Allow"
      Action = [
        "s3:GetObject",
        "s3:PutObject",
        "s3:DeleteObject",
        "s3:ListBucket",
        "s3:GetBucketLocation",
        "s3:ListMultipartUploadParts",
        "s3:ListBucketMultipartUploads",
        "s3:AbortMultipartUpload",
        "s3:GetObjectTagging",
        "s3:PutObjectTagging",
      ]
      Resource = [
        "arn:aws:s3:::${local.iceberg_bucket}",
        "arn:aws:s3:::${local.iceberg_bucket}/*",
      ]
    }]
  })
}
