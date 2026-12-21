resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  state_bucket = "srdp-hhs-tfstate-${random_id.suffix.hex}"
}

resource "ovh_cloud_project_user" "state" {
  service_name = var.service_name
  description  = "srdp-hhs OpenTofu state"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "state" {
  service_name = ovh_cloud_project_user.state.service_name
  user_id      = ovh_cloud_project_user.state.id
}

resource "ovh_cloud_storage_object_bucket" "state" {
  service_name  = var.service_name
  name          = local.state_bucket
  region        = var.storage_region
  owner_user_id = ovh_cloud_project_user.state.id

  versioning = {
    status = "ENABLED"
  }
}

resource "ovh_cloud_project_user_s3_policy" "state" {
  service_name = ovh_cloud_project_user.state.service_name
  user_id      = ovh_cloud_project_user.state.id
  policy = jsonencode({
    Statement = [{
      Sid    = "StateBucketOnly"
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
        "arn:aws:s3:::${local.state_bucket}",
        "arn:aws:s3:::${local.state_bucket}/*",
      ]
    }]
  })
}
