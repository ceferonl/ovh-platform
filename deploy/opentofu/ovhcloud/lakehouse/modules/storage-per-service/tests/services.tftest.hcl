# SPDX-License-Identifier: MPL-2.0
mock_provider "ovh" {}
mock_provider "random" {}

override_resource {
  target = random_id.suffix
  values = {
    hex = "0a1b2c3d"
  }
}

# The mock gives all resources of one type the same id, so the owner needs its own.
override_resource {
  target = ovh_cloud_project_user.owner
  values = {
    id = "owner-user"
  }
}

variables {
  service_name   = "mock-project"
  storage_region = "RBX"
  name_prefix    = "platform-dev"
  lake_prefix    = "dev"
}

run "services_and_layers" {
  command = apply

  assert {
    condition = jsonencode(output.services) == jsonencode({
      "hr"          = { layers = ["main", "bronze", "silver", "gold", "platinum", "quarantine"], write = true }
      "cbs-example" = { layers = ["main"], write = true }
      "api"         = { layers = ["main", "gold", "platinum"], write = false }
      "duckdb-ui"   = { layers = ["main", "bronze", "silver", "gold", "platinum", "quarantine"], write = false }
      "streamlit"   = { layers = ["platinum"], write = false }
      "marimo"      = { layers = ["main"], write = false }
    })
    error_message = "Each service must have exactly its own layers and write right."
  }
}

run "cbs_example_only_reaches_main" {
  command = apply

  assert {
    condition = jsonencode([
      for s in jsondecode(ovh_cloud_project_user_s3_policy.service["cbs-example"].policy).Statement :
      s.Resource if s.Sid == "LayerObjects"
    ]) == jsonencode([["arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d/dev/main/*"]])
    error_message = "cbs-example must only reach objects in dev/main."
  }

  assert {
    condition = jsonencode([
      for s in jsondecode(ovh_cloud_project_user_s3_policy.service["cbs-example"].policy).Statement :
      s.Condition.StringLike["s3:prefix"] if s.Sid == "LayerList"
    ]) == jsonencode([["dev/", "dev/main/", "dev/main/*"]])
    error_message = "cbs-example must only list dev/ itself and dev/main."
  }
}

run "reader_gets_only_get_object" {
  command = apply

  assert {
    condition = alltrue([
      for name in ["api", "duckdb-ui", "streamlit", "marimo"] : jsonencode([
        for s in jsondecode(ovh_cloud_project_user_s3_policy.service[name].policy).Statement :
        s.Action if s.Sid == "LayerObjects"
      ]) == jsonencode([["s3:GetObject"]])
    ])
    error_message = "A reader must only get objects."
  }
}

run "writer_gets_object_actions" {
  command = apply

  assert {
    condition = alltrue([
      for name in ["hr", "cbs-example"] : jsonencode([
        for s in jsondecode(ovh_cloud_project_user_s3_policy.service[name].policy).Statement :
        s.Action if s.Sid == "LayerObjects"
        ]) == jsonencode([[
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject",
          "s3:ListMultipartUploadParts",
          "s3:AbortMultipartUpload",
      ]])
    ])
    error_message = "A writer must get the five object actions."
  }
}

run "owner_is_no_service" {
  command = apply

  assert {
    condition     = ovh_cloud_storage_object_bucket.lake.owner_user_id == ovh_cloud_project_user.owner.id
    error_message = "The owner user must own the bucket."
  }

  assert {
    condition = alltrue([
      for user in ovh_cloud_project_user.service : user.id != ovh_cloud_storage_object_bucket.lake.owner_user_id
    ])
    error_message = "No service user may own the bucket."
  }
}

run "one_key_per_service" {
  command = apply

  assert {
    condition     = toset(keys(output.service_keys)) == toset(keys(output.services))
    error_message = "Each service must have one key."
  }

  assert {
    condition = alltrue([
      for key in values(output.service_keys) : toset(keys(key)) == toset(["key-id", "secret"])
    ])
    error_message = "Each key must have the fields key-id and secret."
  }
}

run "rejects_empty_lake_prefix" {
  command = plan

  variables {
    lake_prefix = ""
  }

  expect_failures = [var.lake_prefix]
}
