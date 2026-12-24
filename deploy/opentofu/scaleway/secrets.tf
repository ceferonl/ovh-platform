resource "scaleway_iam_application" "eso" {
  name        = "platform-lakehouse-eso"
  description = "Platform External Secrets, reads Secret Manager"
}

resource "scaleway_iam_policy" "eso" {
  name           = "platform-lakehouse-eso"
  application_id = scaleway_iam_application.eso.id

  rule {
    project_ids          = [var.project_id]
    permission_set_names = ["SecretManagerSecretAccess", "SecretManagerReadOnly"]
  }
}

resource "scaleway_iam_api_key" "eso" {
  application_id     = scaleway_iam_application.eso.id
  default_project_id = var.project_id
  description        = "access-key and secret-key in the Secret external-secrets/scaleway-eso-key"

  # Scaleway gives a key without a date an expiry of its own. Without this, every apply replaces the key.
  lifecycle {
    ignore_changes = [expires_at]
  }
}

# One Secret Manager secret per Kubernetes Secret, with the same name and keys.
locals {
  secret_data = {
    "srdp-postgres" = {
      password = random_password.postgres.result
      username = scaleway_rdb_instance.postgres.user_name
      host     = local.postgres_host
    }
    "postgres-ca" = {
      "ca.crt" = scaleway_rdb_instance.postgres.certificate
    }
    "srdp-ducklake-s3-writer" = {
      "key-id" = scaleway_iam_api_key.ducklake_writer.access_key
      secret   = scaleway_iam_api_key.ducklake_writer.secret_key
    }
    "srdp-ducklake-s3-reader" = {
      "key-id" = scaleway_iam_api_key.ducklake_reader.access_key
      secret   = scaleway_iam_api_key.ducklake_reader.secret_key
    }
    "srdp-chart-values" = {
      "postgres-host"   = local.postgres_host
      "postgres-port"   = local.postgres_endpoint.port
      "s3-host"         = local.s3_host
      "s3-region"       = var.region
      "ducklake-bucket" = scaleway_object_bucket.ducklake.name
    }
  }
}

resource "scaleway_secret" "this" {
  for_each = local.secret_data

  name        = each.key
  project_id  = var.project_id
  description = "Kubernetes Secret ${each.key} of the platform, read by External Secrets"
}

resource "scaleway_secret_version" "this" {
  for_each = local.secret_data

  secret_id = scaleway_secret.this[each.key].id
  data      = jsonencode(each.value)
}
