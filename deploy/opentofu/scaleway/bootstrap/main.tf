locals {
  region       = "nl-ams"
  state_bucket = "srdp-hhs-tfstate-${random_id.suffix.hex}"
}

resource "random_id" "suffix" {
  byte_length = 4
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

resource "scaleway_object_bucket" "state" {
  name          = local.state_bucket
  project_id    = var.project_id
  force_destroy = true

  versioning {
    enabled = true
  }
}

# The IAM policies of the DuckLake keys hold for the whole Project.
# A bucket policy shuts out every principal that it does not name, so only tofu reads the state.
resource "scaleway_object_bucket_policy" "state" {
  bucket     = scaleway_object_bucket.state.name
  project_id = var.project_id
  policy = jsonencode({
    Version = "2023-04-17"
    Statement = [{
      Sid       = "TofuStateOnly"
      Effect    = "Allow"
      Principal = { SCW = "application_id:${data.scaleway_iam_api_key.tofu.application_id}" }
      Action    = ["s3:*"]
      Resource  = [scaleway_object_bucket.state.name, "${scaleway_object_bucket.state.name}/*"]
    }]
  })
}
