# SPDX-License-Identifier: MPL-2.0
# Backup bucket with versioning, an owner, a writer and a retention period (#422).
# The writer cannot delete a version, so an overwritten backup stays.
# The writer does not own the bucket, because an owner can do more than its policy allows.
locals {
  resources = [
    "arn:aws:s3:::${var.bucket_name}",
    "arn:aws:s3:::${var.bucket_name}/*",
  ]
}

resource "ovh_cloud_project_user" "owner" {
  service_name = var.service_name
  description  = var.description
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user" "writer" {
  service_name = var.service_name
  description  = "${var.description} writer"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "owner" {
  service_name = ovh_cloud_project_user.owner.service_name
  user_id      = ovh_cloud_project_user.owner.id
}

resource "ovh_cloud_project_user_s3_credential" "writer" {
  service_name = ovh_cloud_project_user.writer.service_name
  user_id      = ovh_cloud_project_user.writer.id
}

resource "ovh_cloud_storage_object_bucket" "this" {
  service_name  = var.service_name
  name          = var.bucket_name
  region        = var.storage_region
  owner_user_id = ovh_cloud_project_user.owner.id

  versioning = {
    status = "ENABLED"
  }
}

resource "ovh_cloud_storage_object_bucket_lifecycle" "this" {
  service_name = var.service_name
  bucket_id    = "${ovh_cloud_storage_object_bucket.this.region}_${ovh_cloud_storage_object_bucket.this.name}"

  rules = [
    {
      id     = "expire-backups"
      status = "ENABLED"

      expiration = {
        days = var.retention_days
      }

      noncurrent_version_expiration = {
        noncurrent_days = var.retention_days
      }
    },
    # OVHcloud does not accept this setting in a rule with days.
    {
      id     = "expired-delete-markers"
      status = "ENABLED"

      expiration = {
        expired_object_delete_marker = true
      }
    },
  ]
}

resource "ovh_cloud_project_user_s3_policy" "owner" {
  service_name = ovh_cloud_project_user.owner.service_name
  user_id      = ovh_cloud_project_user.owner.id
  policy = jsonencode({
    Statement = [{
      Sid    = "OwnBucketOnly"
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
        "s3:GetObjectVersion",
        "s3:ListBucketVersions",
        "s3:DeleteObjectVersion",
      ]
      Resource = local.resources
    }]
  })
}

resource "ovh_cloud_project_user_s3_policy" "writer" {
  service_name = ovh_cloud_project_user.writer.service_name
  user_id      = ovh_cloud_project_user.writer.id
  policy = jsonencode({
    Statement = [{
      Sid    = "WriteBackupsOnly"
      Effect = "Allow"
      Action = [
        "s3:PutObject",
        "s3:ListBucket",
        "s3:GetBucketLocation",
      ]
      Resource = local.resources
    }]
  })
}
