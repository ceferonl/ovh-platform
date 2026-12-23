mock_provider "ovh" {}

variables {
  okms_id = "okms-1"
  postgres = {
    admin_user     = "avnadmin"
    admin_password = "mock-password"
    host           = "pg.example.test"
    ca_certificate = "mock-ca"
  }
  ducklake_s3 = {
    writer_access_key_id     = "mock-w-id"
    writer_secret_access_key = "mock-w-secret"
    reader_access_key_id     = "mock-r-id"
    reader_secret_access_key = "mock-r-secret"
  }
  chart_values = {
    postgres_host   = "pg.example.test"
    postgres_port   = 20184
    s3_host         = "s3.gra.io.cloud.ovh.net"
    s3_region       = "gra"
    ducklake_bucket = "mock-bucket"
  }
}

run "writes_one_path_per_secret" {
  command = plan
  assert {
    condition = toset([for s in ovh_okms_secret.this : s.path]) == toset([
      "srdp/srdp-postgres", "srdp/postgres-ca", "srdp/srdp-ducklake-s3-writer", "srdp/srdp-ducklake-s3-reader",
      "srdp/srdp-chart-values",
    ])
    error_message = "The module must write exactly the five OpenTofu secrets on srdp/<secret>."
  }
  assert {
    condition     = alltrue([for s in ovh_okms_secret.this : s.okms_id == "okms-1"])
    error_message = "Every secret must go to the Secret Manager of the environment."
  }
}

run "postgres_keys" {
  command = plan
  assert {
    condition     = jsondecode(ovh_okms_secret.this["srdp-postgres"].version.data) == { password = "mock-password", username = "avnadmin", host = "pg.example.test" }
    error_message = "srdp-postgres must hold password, username and host."
  }
}

run "postgres_ca_key" {
  command = plan
  assert {
    condition     = jsondecode(ovh_okms_secret.this["postgres-ca"].version.data) == { "ca.crt" = "mock-ca" }
    error_message = "postgres-ca must hold the ca.crt key."
  }
}

run "s3_keys" {
  command = plan
  assert {
    condition     = jsondecode(ovh_okms_secret.this["srdp-ducklake-s3-writer"].version.data) == { "key-id" = "mock-w-id", secret = "mock-w-secret" }
    error_message = "The writer secret must hold key-id and secret."
  }
  assert {
    condition     = jsondecode(ovh_okms_secret.this["srdp-ducklake-s3-reader"].version.data) == { "key-id" = "mock-r-id", secret = "mock-r-secret" }
    error_message = "The reader secret must hold key-id and secret."
  }
}

run "chart_values_keys" {
  command = plan
  assert {
    condition = jsondecode(ovh_okms_secret.this["srdp-chart-values"].version.data) == {
      "postgres-host"   = "pg.example.test"
      "postgres-port"   = 20184
      "s3-host"         = "s3.gra.io.cloud.ovh.net"
      "s3-region"       = "gra"
      "ducklake-bucket" = "mock-bucket"
    }
    error_message = "srdp-chart-values must hold the five chart value keys."
  }
}

run "rejects_empty_okms_id" {
  command = plan
  variables {
    okms_id = ""
  }
  expect_failures = [var.okms_id]
}

run "rejects_null_okms_id" {
  command = plan
  variables {
    okms_id = null
  }
  expect_failures = [var.okms_id]
}
