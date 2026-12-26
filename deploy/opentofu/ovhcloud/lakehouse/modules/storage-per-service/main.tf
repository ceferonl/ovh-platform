# SPDX-License-Identifier: MPL-2.0
# One bucket with an owner user, and one S3 user per service that may only touch its own layers.
# The key of the owner goes to no service. Only just recipes of the operator read it.
resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  bucket     = "${var.name_prefix}-lakehouse-${random_id.suffix.hex}"
  bucket_arn = "arn:aws:s3:::${local.bucket}"

  all_layers = ["main", "bronze", "silver", "gold", "platinum", "quarantine"]
  services = {
    "hr"          = { layers = local.all_layers, write = true }
    "cbs-example" = { layers = ["main"], write = true }
    "api"         = { layers = ["main", "gold", "platinum"], write = false }
    "duckdb-ui"   = { layers = local.all_layers, write = false }
    "streamlit"   = { layers = ["platinum"], write = false }
    "marimo"      = { layers = ["main"], write = false }
  }

  read_actions = ["s3:GetObject"]
  write_actions = [
    "s3:GetObject",
    "s3:PutObject",
    "s3:DeleteObject",
    "s3:ListMultipartUploadParts",
    "s3:AbortMultipartUpload",
  ]
}

resource "ovh_cloud_project_user" "owner" {
  service_name = var.service_name
  description  = "${var.name_prefix} lake owner"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "owner" {
  service_name = ovh_cloud_project_user.owner.service_name
  user_id      = ovh_cloud_project_user.owner.id
}

resource "ovh_cloud_storage_object_bucket" "lake" {
  service_name  = var.service_name
  name          = local.bucket
  region        = var.storage_region
  owner_user_id = ovh_cloud_project_user.owner.id
}

resource "ovh_cloud_project_user_s3_policy" "owner" {
  service_name = ovh_cloud_project_user.owner.service_name
  user_id      = ovh_cloud_project_user.owner.id
  policy = jsonencode({
    Statement = [{
      Sid    = "LakeOwner"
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
      Resource = [local.bucket_arn, "${local.bucket_arn}/*"]
    }]
  })
}

resource "ovh_cloud_project_user" "service" {
  for_each     = local.services
  service_name = var.service_name
  description  = "${var.name_prefix} lake ${each.key}"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "service" {
  for_each     = local.services
  service_name = var.service_name
  user_id      = ovh_cloud_project_user.service[each.key].id
}

resource "ovh_cloud_project_user_s3_policy" "service" {
  for_each     = local.services
  service_name = var.service_name
  user_id      = ovh_cloud_project_user.service[each.key].id
  policy = jsonencode({
    Statement = [
      {
        Sid      = "LayerObjects"
        Effect   = "Allow"
        Action   = each.value.write ? local.write_actions : local.read_actions
        Resource = [for layer in each.value.layers : "${local.bucket_arn}/${var.lake_prefix}/${layer}/*"]
      },
      {
        Sid      = "LayerList"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = [local.bucket_arn]
        Condition = {
          StringLike = {
            # The exact value "<lake_prefix>/" is for the init container that waits for the lake.
            "s3:prefix" = concat(["${var.lake_prefix}/"], flatten([
              for layer in each.value.layers : ["${var.lake_prefix}/${layer}/", "${var.lake_prefix}/${layer}/*"]
            ]))
          }
        }
      },
      {
        Sid      = "LayerLocation"
        Effect   = "Allow"
        Action   = ["s3:GetBucketLocation"]
        Resource = [local.bucket_arn]
      },
    ]
  })
}
