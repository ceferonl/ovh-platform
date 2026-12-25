mock_provider "ovh" {}

mock_provider "random" {
  mock_resource "random_id" {
    defaults = {
      hex = "1a2b3c4d"
    }
  }
}

variables {
  service_name = "demo"
}

run "bucket_of_the_platform" {
  command = apply

  assert {
    condition     = var.storage_region == "DE"
    error_message = "The default region must be DE."
  }

  assert {
    condition     = var.retention_days == 14
    error_message = "The default retention must be 14 days."
  }

  assert {
    condition     = output.bucket == "platform-backup-1a2b3c4d"
    error_message = "The bucket must carry the backup prefix."
  }

  assert {
    condition     = output.s3_host == "s3.de.io.cloud.ovh.net" && output.s3_region == "de"
    error_message = "The S3 host and region must follow the storage region."
  }
}

run "region_with_compute_is_refused" {
  command = plan

  variables {
    storage_region = "GRA"
  }

  expect_failures = [var.storage_region]
}

run "region_outside_eu_is_refused" {
  command = plan

  variables {
    storage_region = "UK"
  }

  expect_failures = [var.storage_region]
}
