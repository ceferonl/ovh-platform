# SPDX-License-Identifier: MPL-2.0
mock_provider "ovh" {}
mock_provider "random" {}

override_resource {
  target = random_id.suffix
  values = {
    hex = "0a1b2c3d"
  }
}

# The mock gives all resources of one type the same values, so each user and each key needs its own.
override_resource {
  target = ovh_cloud_project_user.owner
  values = {
    id = "user-owner"
  }
}

override_resource {
  target = ovh_cloud_project_user_s3_credential.owner
  values = {
    access_key_id     = "id-owner"
    secret_access_key = "secret-owner"
  }
}

override_resource {
  target = ovh_cloud_project_user.service["hr"]
  values = {
    id = "user-hr"
  }
}

override_resource {
  target = ovh_cloud_project_user.service["cbs-example"]
  values = {
    id = "user-cbs-example"
  }
}

override_resource {
  target = ovh_cloud_project_user.service["api"]
  values = {
    id = "user-api"
  }
}

override_resource {
  target = ovh_cloud_project_user.service["duckdb-ui"]
  values = {
    id = "user-duckdb-ui"
  }
}

override_resource {
  target = ovh_cloud_project_user.service["streamlit"]
  values = {
    id = "user-streamlit"
  }
}

override_resource {
  target = ovh_cloud_project_user.service["marimo"]
  values = {
    id = "user-marimo"
  }
}

override_resource {
  target = ovh_cloud_project_user_s3_credential.service["hr"]
  values = {
    access_key_id     = "id-hr"
    secret_access_key = "secret-hr"
  }
}

override_resource {
  target = ovh_cloud_project_user_s3_credential.service["cbs-example"]
  values = {
    access_key_id     = "id-cbs-example"
    secret_access_key = "secret-cbs-example"
  }
}

override_resource {
  target = ovh_cloud_project_user_s3_credential.service["api"]
  values = {
    access_key_id     = "id-api"
    secret_access_key = "secret-api"
  }
}

override_resource {
  target = ovh_cloud_project_user_s3_credential.service["duckdb-ui"]
  values = {
    access_key_id     = "id-duckdb-ui"
    secret_access_key = "secret-duckdb-ui"
  }
}

override_resource {
  target = ovh_cloud_project_user_s3_credential.service["streamlit"]
  values = {
    access_key_id     = "id-streamlit"
    secret_access_key = "secret-streamlit"
  }
}

override_resource {
  target = ovh_cloud_project_user_s3_credential.service["marimo"]
  values = {
    access_key_id     = "id-marimo"
    secret_access_key = "secret-marimo"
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

run "each_service_has_its_own_user_and_key" {
  command = apply

  assert {
    condition = jsonencode({
      for name, key in ovh_cloud_project_user_s3_credential.service : name => key.user_id
      }) == jsonencode({
      "hr"          = "user-hr"
      "cbs-example" = "user-cbs-example"
      "api"         = "user-api"
      "duckdb-ui"   = "user-duckdb-ui"
      "streamlit"   = "user-streamlit"
      "marimo"      = "user-marimo"
    })
    error_message = "Each credential must belong to the user of its own service."
  }

  assert {
    condition = jsonencode({
      for name, policy in ovh_cloud_project_user_s3_policy.service : name => policy.user_id
      }) == jsonencode({
      "hr"          = "user-hr"
      "cbs-example" = "user-cbs-example"
      "api"         = "user-api"
      "duckdb-ui"   = "user-duckdb-ui"
      "streamlit"   = "user-streamlit"
      "marimo"      = "user-marimo"
    })
    error_message = "Each policy must hang on the user of its own service."
  }

  assert {
    condition = jsonencode(output.service_keys) == jsonencode({
      "hr"          = { "key-id" = "id-hr", secret = "secret-hr" }
      "cbs-example" = { "key-id" = "id-cbs-example", secret = "secret-cbs-example" }
      "api"         = { "key-id" = "id-api", secret = "secret-api" }
      "duckdb-ui"   = { "key-id" = "id-duckdb-ui", secret = "secret-duckdb-ui" }
      "streamlit"   = { "key-id" = "id-streamlit", secret = "secret-streamlit" }
      "marimo"      = { "key-id" = "id-marimo", secret = "secret-marimo" }
    })
    error_message = "service_keys must hold the key of each service itself, and never the owner key."
  }

  assert {
    condition = (
      ovh_cloud_project_user_s3_credential.owner.user_id == "user-owner" &&
      ovh_cloud_project_user_s3_policy.owner.user_id == "user-owner" &&
      output.owner_access_key_id == "id-owner" &&
      output.owner_secret_access_key == "secret-owner"
    )
    error_message = "The owner key and the owner policy must belong to the owner user."
  }
}

run "whole_policy_of_a_reader" {
  command = apply

  assert {
    condition = jsonencode(jsondecode(ovh_cloud_project_user_s3_policy.service["api"].policy)) == jsonencode({
      Statement = [
        {
          Sid    = "LayerObjects"
          Effect = "Allow"
          Action = ["s3:GetObject"]
          Resource = [
            "arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d/dev/main/*",
            "arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d/dev/gold/*",
            "arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d/dev/platinum/*",
          ]
        },
        {
          Sid      = "LayerList"
          Effect   = "Allow"
          Action   = ["s3:ListBucket"]
          Resource = ["arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d"]
          Condition = {
            StringLike = {
              "s3:prefix" = [
                "dev/",
                "dev/main/",
                "dev/main/*",
                "dev/gold/",
                "dev/gold/*",
                "dev/platinum/",
                "dev/platinum/*",
              ]
            }
          }
        },
        {
          Sid      = "LayerLocation"
          Effect   = "Allow"
          Action   = ["s3:GetBucketLocation"]
          Resource = ["arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d"]
        },
      ]
    })
    error_message = "The policy of api must be exactly this document."
  }
}

run "whole_policy_of_a_writer" {
  command = apply

  assert {
    condition = jsonencode(jsondecode(ovh_cloud_project_user_s3_policy.service["hr"].policy)) == jsonencode({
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
          Resource = [
            "arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d/dev/main/*",
            "arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d/dev/bronze/*",
            "arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d/dev/silver/*",
            "arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d/dev/gold/*",
            "arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d/dev/platinum/*",
            "arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d/dev/quarantine/*",
          ]
        },
        {
          Sid      = "LayerList"
          Effect   = "Allow"
          Action   = ["s3:ListBucket"]
          Resource = ["arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d"]
          Condition = {
            StringLike = {
              "s3:prefix" = [
                "dev/",
                "dev/main/",
                "dev/main/*",
                "dev/bronze/",
                "dev/bronze/*",
                "dev/silver/",
                "dev/silver/*",
                "dev/gold/",
                "dev/gold/*",
                "dev/platinum/",
                "dev/platinum/*",
                "dev/quarantine/",
                "dev/quarantine/*",
              ]
            }
          }
        },
        {
          Sid      = "LayerLocation"
          Effect   = "Allow"
          Action   = ["s3:GetBucketLocation"]
          Resource = ["arn:aws:s3:::platform-dev-lakehouse-0a1b2c3d"]
        },
      ]
    })
    error_message = "The policy of hr must be exactly this document."
  }
}

run "rejects_empty_lake_prefix" {
  command = plan

  variables {
    lake_prefix = ""
  }

  expect_failures = [var.lake_prefix]
}
