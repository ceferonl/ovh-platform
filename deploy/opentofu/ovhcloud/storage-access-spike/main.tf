# SPDX-License-Identifier: MPL-2.0
# Bucket, seed user and one S3 user per layer for the storage access spike (#164).
# Each layer user may only touch its own prefix in the bucket.
resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  bucket = "platform-storage-access-spike-${random_id.suffix.hex}"
}

resource "ovh_cloud_project_user" "seed" {
  service_name = var.service_name
  description  = "platform storage access spike (seed)"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "seed" {
  service_name = ovh_cloud_project_user.seed.service_name
  user_id      = ovh_cloud_project_user.seed.id
}

resource "ovh_cloud_storage_object_bucket" "spike" {
  service_name  = var.service_name
  name          = local.bucket
  region        = var.storage_region
  owner_user_id = ovh_cloud_project_user.seed.id
}

resource "ovh_cloud_project_user_s3_policy" "seed" {
  service_name = ovh_cloud_project_user.seed.service_name
  user_id      = ovh_cloud_project_user.seed.id
  policy = jsonencode({
    Statement = [{
      Sid    = "StorageAccessSpikeBucketOnly"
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

resource "ovh_cloud_project_user" "layer" {
  for_each     = toset(var.layers)
  service_name = var.service_name
  description  = "platform storage access spike (${each.key})"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "layer" {
  for_each     = { for pair in setproduct(var.layers, var.key_generations) : "${pair[0]}_${pair[1]}" => pair[0] }
  service_name = var.service_name
  user_id      = ovh_cloud_project_user.layer[each.value].id
}

resource "ovh_cloud_project_user_s3_policy" "layer" {
  for_each     = toset(var.layers)
  service_name = var.service_name
  user_id      = ovh_cloud_project_user.layer[each.key].id
  policy = jsonencode({
    Statement = [
      {
        Sid    = "LayerObjects"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject",
          "s3:ListMultipartUploadParts",
          "s3:AbortMultipartUpload",
        ]
        Resource = ["arn:aws:s3:::${local.bucket}/${each.key}/*"]
      },
      merge(
        {
          Sid      = "LayerList"
          Effect   = "Allow"
          Action   = ["s3:ListBucket"]
          Resource = ["arn:aws:s3:::${local.bucket}"]
        },
        var.list_prefix_condition ? {
          Condition = {
            StringLike = {
              "s3:prefix" = ["${each.key}/", "${each.key}/*"]
            }
          }
        } : {},
      ),
      {
        Sid      = "LayerLocation"
        Effect   = "Allow"
        Action   = ["s3:GetBucketLocation"]
        Resource = ["arn:aws:s3:::${local.bucket}"]
      },
    ]
  })
}
