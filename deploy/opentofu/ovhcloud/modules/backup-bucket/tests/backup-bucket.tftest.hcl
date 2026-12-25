mock_provider "ovh" {}

# Two users with their own IDs, so that a swapped owner shows.
override_resource {
  target = ovh_cloud_project_user.owner
  values = {
    id = "1001"
  }
}

override_resource {
  target = ovh_cloud_project_user.writer
  values = {
    id = "1002"
  }
}

variables {
  service_name   = "demo"
  storage_region = "DE"
  bucket_name    = "platform-example-1a2b3c4d"
  description    = "platform example"
}

run "bucket_keeps_old_versions" {
  command = apply

  assert {
    condition     = ovh_cloud_storage_object_bucket.this.versioning.status == "ENABLED"
    error_message = "The bucket must have versioning."
  }

  assert {
    condition     = ovh_cloud_storage_object_bucket.this.owner_user_id == ovh_cloud_project_user.owner.id
    error_message = "The owner user must own the bucket."
  }

  assert {
    condition     = ovh_cloud_storage_object_bucket.this.owner_user_id != ovh_cloud_project_user.writer.id
    error_message = "The writer must not own the bucket."
  }

  assert {
    condition     = ovh_cloud_project_user_s3_policy.writer.user_id == ovh_cloud_project_user.writer.id && ovh_cloud_project_user_s3_policy.owner.user_id == ovh_cloud_project_user.owner.id
    error_message = "Each policy must belong to its own user."
  }

  assert {
    condition = toset(flatten([for s in jsondecode(ovh_cloud_project_user_s3_policy.writer.policy).Statement : s.Action])) == toset([
      "s3:PutObject",
      "s3:ListBucket",
      "s3:GetBucketLocation",
    ])
    error_message = "The writer may only put, list and get the bucket location."
  }

  assert {
    condition = toset(flatten([for s in jsondecode(ovh_cloud_project_user_s3_policy.owner.policy).Statement : s.Action])) == toset([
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
    ])
    error_message = "The owner must have the actions to read, restore and empty the bucket."
  }

  assert {
    condition = alltrue([
      for policy in [ovh_cloud_project_user_s3_policy.owner.policy, ovh_cloud_project_user_s3_policy.writer.policy] :
      toset(flatten([for s in jsondecode(policy).Statement : s.Resource])) == toset([
        "arn:aws:s3:::platform-example-1a2b3c4d",
        "arn:aws:s3:::platform-example-1a2b3c4d/*",
      ])
    ])
    error_message = "Both S3 policies must name only the own bucket."
  }

  assert {
    condition = alltrue([
      for policy in [ovh_cloud_project_user_s3_policy.owner.policy, ovh_cloud_project_user_s3_policy.writer.policy] :
      alltrue([for a in flatten([for s in jsondecode(policy).Statement : s.Action]) : !strcontains(a, "*")])
    ])
    error_message = "The S3 policies must not hold a wildcard action."
  }

  assert {
    condition     = ovh_cloud_storage_object_bucket_lifecycle.this.bucket_id == "DE_platform-example-1a2b3c4d"
    error_message = "The lifecycle must belong to the bucket."
  }

  assert {
    condition     = length(ovh_cloud_storage_object_bucket_lifecycle.this.rules) == 2 && alltrue([for r in ovh_cloud_storage_object_bucket_lifecycle.this.rules : r.status == "ENABLED"])
    error_message = "The lifecycle must have two enabled rules."
  }

  assert {
    condition = one([
      for r in ovh_cloud_storage_object_bucket_lifecycle.this.rules : [r.expiration.days, r.noncurrent_version_expiration.noncurrent_days] if r.id == "expire-backups"
    ]) == [14, 14]
    error_message = "A backup and its old versions must expire after 14 days by default."
  }

  assert {
    condition = one([
      for r in ovh_cloud_storage_object_bucket_lifecycle.this.rules : r.expiration.expired_object_delete_marker if r.id == "expired-delete-markers"
    ]) == true
    error_message = "A delete marker without versions must go."
  }
}

run "retention_sets_both_periods" {
  command = plan

  variables {
    retention_days = 30
  }

  assert {
    condition = one([
      for r in ovh_cloud_storage_object_bucket_lifecycle.this.rules : [r.expiration.days, r.noncurrent_version_expiration.noncurrent_days] if r.id == "expire-backups"
    ]) == [30, 30]
    error_message = "retention_days must set both periods."
  }
}

run "retention_below_one_day_is_refused" {
  command = plan

  variables {
    retention_days = 0
  }

  expect_failures = [var.retention_days]
}
