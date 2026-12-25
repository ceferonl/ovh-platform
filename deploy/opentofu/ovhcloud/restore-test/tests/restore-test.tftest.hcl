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

run "bucket_is_own_only" {
  command = apply

  assert {
    condition     = var.storage_region == "DE"
    error_message = "The default region must be DE."
  }

  assert {
    condition     = startswith(ovh_cloud_storage_object_bucket.restore_test.name, "srdp-hhs-restore-test-")
    error_message = "The bucket must carry the restore test prefix."
  }

  assert {
    condition = toset(flatten([for s in jsondecode(ovh_cloud_project_user_s3_policy.restore_test.policy).Statement : s.Resource])) == toset([
      "arn:aws:s3:::${ovh_cloud_storage_object_bucket.restore_test.name}",
      "arn:aws:s3:::${ovh_cloud_storage_object_bucket.restore_test.name}/*",
    ])
    error_message = "The S3 policy must name only the own bucket."
  }

  assert {
    condition = alltrue([
      for a in flatten([for s in jsondecode(ovh_cloud_project_user_s3_policy.restore_test.policy).Statement : s.Action]) : !strcontains(a, "*")
    ])
    error_message = "The S3 policy must not hold a wildcard action."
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
