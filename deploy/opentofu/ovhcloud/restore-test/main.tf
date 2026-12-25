# SPDX-License-Identifier: MPL-2.0
# Backup bucket and one S3 user for the recovery test (#383).
# The user may only touch its own bucket.
resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  bucket = "srdp-hhs-restore-test-${random_id.suffix.hex}"
}

resource "ovh_cloud_project_user" "restore_test" {
  service_name = var.service_name
  description  = "srdp-hhs restore test"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "restore_test" {
  service_name = ovh_cloud_project_user.restore_test.service_name
  user_id      = ovh_cloud_project_user.restore_test.id
}

resource "ovh_cloud_storage_object_bucket" "restore_test" {
  service_name  = var.service_name
  name          = local.bucket
  region        = var.storage_region
  owner_user_id = ovh_cloud_project_user.restore_test.id
}

resource "ovh_cloud_project_user_s3_policy" "restore_test" {
  service_name = ovh_cloud_project_user.restore_test.service_name
  user_id      = ovh_cloud_project_user.restore_test.id
  policy = jsonencode({
    Statement = [{
      Sid    = "RestoreTestBucketOnly"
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
      ]
      Resource = [
        "arn:aws:s3:::${local.bucket}",
        "arn:aws:s3:::${local.bucket}/*",
      ]
    }]
  })
}
