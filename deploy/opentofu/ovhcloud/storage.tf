resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  ducklake_bucket = "srdp-hhs-lakehouse-${random_id.suffix.hex}"
  ducklake_arns   = ["arn:aws:s3:::${local.ducklake_bucket}", "arn:aws:s3:::${local.ducklake_bucket}/*"]
}

resource "ovh_cloud_project_user" "ducklake_writer" {
  service_name = var.service_name
  description  = "srdp-hhs DuckLake writer (Dagster)"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user" "ducklake_reader" {
  service_name = var.service_name
  description  = "srdp-hhs DuckLake reader (apps)"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "ducklake_writer" {
  service_name = ovh_cloud_project_user.ducklake_writer.service_name
  user_id      = ovh_cloud_project_user.ducklake_writer.id
}

resource "ovh_cloud_project_user_s3_credential" "ducklake_reader" {
  service_name = ovh_cloud_project_user.ducklake_reader.service_name
  user_id      = ovh_cloud_project_user.ducklake_reader.id
}

resource "ovh_cloud_storage_object_bucket" "ducklake" {
  service_name  = var.service_name
  name          = local.ducklake_bucket
  region        = var.storage_region
  owner_user_id = ovh_cloud_project_user.ducklake_writer.id

  versioning = {
    status = "ENABLED"
  }
}

resource "ovh_cloud_project_user_s3_policy" "ducklake_writer" {
  service_name = ovh_cloud_project_user.ducklake_writer.service_name
  user_id      = ovh_cloud_project_user.ducklake_writer.id
  policy = jsonencode({
    Statement = [{
      Sid    = "DuckLakeReadWrite"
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
      Resource = local.ducklake_arns
    }]
  })
}

resource "ovh_cloud_project_user_s3_policy" "ducklake_reader" {
  service_name = ovh_cloud_project_user.ducklake_reader.service_name
  user_id      = ovh_cloud_project_user.ducklake_reader.id
  policy = jsonencode({
    Statement = [{
      Sid      = "DuckLakeReadOnly"
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:ListBucket", "s3:GetBucketLocation"]
      Resource = local.ducklake_arns
    }]
  })
}
