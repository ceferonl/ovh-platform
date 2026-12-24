# SPDX-License-Identifier: MPL-2.0
# Bucket, one owner and two readers for the Iceberg on S3 spike (#369).
# Each user may only touch the bucket of the spike, and a reader may only read.
resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  bucket = "srdp-iceberg-s3-spike-${random_id.suffix.hex}"
  # One reader per table layout of the spike.
  readers = toset(["default", "hash"])
}

resource "ovh_cloud_project_user" "owner" {
  service_name = var.service_name
  description  = "srdp Iceberg S3 spike (owner)"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "owner" {
  service_name = ovh_cloud_project_user.owner.service_name
  user_id      = ovh_cloud_project_user.owner.id
}

resource "ovh_cloud_storage_object_bucket" "spike" {
  service_name  = var.service_name
  name          = local.bucket
  region        = var.storage_region
  owner_user_id = ovh_cloud_project_user.owner.id
  # tofu deletes the bucket before the key and the policy that emptying it needs.
  depends_on = [
    ovh_cloud_project_user_s3_credential.owner,
    ovh_cloud_project_user_s3_policy.owner,
  ]
}

resource "ovh_cloud_project_user_s3_policy" "owner" {
  service_name = ovh_cloud_project_user.owner.service_name
  user_id      = ovh_cloud_project_user.owner.id
  policy = jsonencode({
    Statement = [{
      Sid    = "IcebergS3SpikeBucketOnly"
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
        "arn:aws:s3:::${local.bucket}",
        "arn:aws:s3:::${local.bucket}/*",
      ]
    }]
  })
}

resource "ovh_cloud_project_user" "reader" {
  for_each     = local.readers
  service_name = var.service_name
  description  = "srdp Iceberg S3 spike (reader ${each.key})"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "reader" {
  for_each     = local.readers
  service_name = var.service_name
  user_id      = ovh_cloud_project_user.reader[each.key].id
}

resource "ovh_cloud_project_user_s3_policy" "reader" {
  for_each     = local.readers
  service_name = var.service_name
  user_id      = ovh_cloud_project_user.reader[each.key].id
  policy = jsonencode({
    Statement = [
      {
        Sid      = "ReaderObjects"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = [for object in var.reader_access[each.key].objects : "arn:aws:s3:::${local.bucket}/${object}"]
      },
      {
        Sid      = "ReaderList"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = ["arn:aws:s3:::${local.bucket}"]
        Condition = {
          StringLike = {
            "s3:prefix" = var.reader_access[each.key].list_prefixes
          }
        }
      },
      {
        Sid      = "ReaderLocation"
        Effect   = "Allow"
        Action   = ["s3:GetBucketLocation"]
        Resource = ["arn:aws:s3:::${local.bucket}"]
      },
    ]
  })
}
