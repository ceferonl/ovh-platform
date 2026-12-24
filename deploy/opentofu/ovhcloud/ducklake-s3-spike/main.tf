# SPDX-License-Identifier: MPL-2.0
# Bucket and one S3 user for the DuckLake on S3 spike (#368).
# The user may only touch its own bucket.
resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  bucket = "srdp-hhs-ducklake-s3-spike-${random_id.suffix.hex}"
}

resource "ovh_cloud_project_user" "spike" {
  service_name = var.service_name
  description  = "srdp-hhs DuckLake S3 spike"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "spike" {
  service_name = ovh_cloud_project_user.spike.service_name
  user_id      = ovh_cloud_project_user.spike.id
}

resource "ovh_cloud_storage_object_bucket" "spike" {
  service_name  = var.service_name
  name          = local.bucket
  region        = var.storage_region
  owner_user_id = ovh_cloud_project_user.spike.id
}

resource "ovh_cloud_project_user_s3_policy" "spike" {
  service_name = ovh_cloud_project_user.spike.service_name
  user_id      = ovh_cloud_project_user.spike.id
  policy = jsonencode({
    Statement = [{
      Sid    = "DuckLakeS3SpikeBucketOnly"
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
        "s3:PutLifecycleConfiguration",
        "s3:GetLifecycleConfiguration",
      ]
      Resource = [
        "arn:aws:s3:::${local.bucket}",
        "arn:aws:s3:::${local.bucket}/*",
      ]
    }]
  })
}
