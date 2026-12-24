resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  ducklake_bucket = "platform-lakehouse-${random_id.suffix.hex}"
  ducklake_paths  = [local.ducklake_bucket, "${local.ducklake_bucket}/*"]
  s3_host         = "s3.${var.region}.scw.cloud"
}

data "scaleway_iam_api_key" "tofu" {
  access_key = var.tofu_access_key

  lifecycle {
    postcondition {
      condition     = self.application_id != null && self.application_id != ""
      error_message = "The tofu access key must belong to an IAM application, because the bucket policy names an application_id."
    }
  }
}

resource "scaleway_object_bucket" "ducklake" {
  name          = local.ducklake_bucket
  project_id    = var.project_id
  force_destroy = true
}

resource "scaleway_iam_application" "ducklake_writer" {
  name        = "platform-lakehouse-ducklake-writer"
  description = "Platform DuckLake writer (Dagster)"
}

resource "scaleway_iam_application" "ducklake_reader" {
  name        = "platform-lakehouse-ducklake-reader"
  description = "Platform DuckLake reader (apps)"
}

resource "scaleway_iam_policy" "ducklake_writer" {
  name           = "platform-lakehouse-ducklake-writer"
  application_id = scaleway_iam_application.ducklake_writer.id

  rule {
    project_ids          = [var.project_id]
    permission_set_names = ["ObjectStorageFullAccess"]
  }
}

resource "scaleway_iam_policy" "ducklake_reader" {
  name           = "platform-lakehouse-ducklake-reader"
  application_id = scaleway_iam_application.ducklake_reader.id

  rule {
    project_ids          = [var.project_id]
    permission_set_names = ["ObjectStorageReadOnly"]
  }
}

resource "scaleway_iam_api_key" "ducklake_writer" {
  application_id     = scaleway_iam_application.ducklake_writer.id
  default_project_id = var.project_id
  description        = "key-id and secret in the Secret srdp-ducklake-s3-writer"

  # Scaleway gives a key without a date an expiry of its own. Without this, every apply replaces the key.
  lifecycle {
    ignore_changes = [expires_at]
  }
}

resource "scaleway_iam_api_key" "ducklake_reader" {
  application_id     = scaleway_iam_application.ducklake_reader.id
  default_project_id = var.project_id
  description        = "key-id and secret in the Secret srdp-ducklake-s3-reader"

  # Scaleway gives a key without a date an expiry of its own. Without this, every apply replaces the key.
  lifecycle {
    ignore_changes = [expires_at]
  }
}

# An action succeeds only when the IAM policy and this bucket policy both allow it.
# The bucket policy shuts out every principal that it does not name, so it also names tofu.
resource "scaleway_object_bucket_policy" "ducklake" {
  bucket     = scaleway_object_bucket.ducklake.name
  project_id = var.project_id
  policy = jsonencode({
    Version = "2023-04-17"
    Statement = [
      {
        Sid       = "DuckLakeReadWrite"
        Effect    = "Allow"
        Principal = { SCW = "application_id:${scaleway_iam_application.ducklake_writer.id}" }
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
        Resource = local.ducklake_paths
      },
      {
        Sid       = "DuckLakeReadOnly"
        Effect    = "Allow"
        Principal = { SCW = "application_id:${scaleway_iam_application.ducklake_reader.id}" }
        Action    = ["s3:GetObject", "s3:ListBucket", "s3:GetBucketLocation"]
        Resource  = local.ducklake_paths
      },
      {
        Sid       = "TofuManage"
        Effect    = "Allow"
        Principal = { SCW = "application_id:${data.scaleway_iam_api_key.tofu.application_id}" }
        Action    = ["s3:*"]
        Resource  = local.ducklake_paths
      },
    ]
  })
}
