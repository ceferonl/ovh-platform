mock_provider "ovh" {}

variables {
  postgres = {
    admin_user     = "avnadmin"
    admin_password = "mock-pw"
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
    public_ip       = "192.0.2.10"
    subnet_cidr     = "10.10.0.0/20"
    ops_lb_ip       = "10.10.15.253"
  }
}

run "writes_one_path_per_secret" {
  command = plan
  assert {
    condition = toset(keys(output.secrets)) == toset([
      "srdp/srdp-postgres", "srdp/postgres-ca", "srdp/srdp-ducklake-s3-writer", "srdp/srdp-ducklake-s3-reader",
      "srdp/srdp-chart-values",
    ])
    error_message = "The module must output exactly the five OpenTofu secrets on srdp/<secret>."
  }
}

run "postgres_keys" {
  command = plan
  assert {
    condition     = output.secrets["srdp/srdp-postgres"] == { password = "mock-pw", username = "avnadmin", host = "pg.example.test" }
    error_message = "srdp-postgres must hold password, username and host."
  }
}

run "postgres_ca_key" {
  command = plan
  assert {
    condition     = output.secrets["srdp/postgres-ca"] == { "ca.crt" = "mock-ca" }
    error_message = "postgres-ca must hold the ca.crt key."
  }
}

run "s3_keys" {
  command = plan
  assert {
    condition     = output.secrets["srdp/srdp-ducklake-s3-writer"] == { "key-id" = "mock-w-id", secret = "mock-w-secret" }
    error_message = "The writer secret must hold key-id and secret."
  }
  assert {
    condition     = output.secrets["srdp/srdp-ducklake-s3-reader"] == { "key-id" = "mock-r-id", secret = "mock-r-secret" }
    error_message = "The reader secret must hold key-id and secret."
  }
}

run "chart_values_keys" {
  command = plan
  assert {
    condition = output.secrets["srdp/srdp-chart-values"] == {
      "postgres-host"   = "pg.example.test"
      "postgres-port"   = 20184
      "s3-host"         = "s3.gra.io.cloud.ovh.net"
      "s3-region"       = "gra"
      "ducklake-bucket" = "mock-bucket"
      "public-ip"       = "192.0.2.10"
      "subnet-cidr"     = "10.10.0.0/20"
      "ops-lb-ip"       = "10.10.15.253"
    }
    error_message = "srdp-chart-values must hold the eight chart value keys."
  }
}

run "ops_lb_source_cidr_when_set" {
  command = plan

  variables {
    chart_values = {
      postgres_host      = "pg.example.test"
      postgres_port      = 20184
      s3_host            = "s3.gra.io.cloud.ovh.net"
      s3_region          = "gra"
      ducklake_bucket    = "mock-bucket"
      public_ip          = "192.0.2.10"
      subnet_cidr        = "10.10.0.0/20"
      ops_lb_ip          = "10.10.15.253"
      ops_lb_source_cidr = "10.10.12.0/22"
    }
  }

  assert {
    condition     = output.secrets["srdp/srdp-chart-values"]["ops-lb-source-cidr"] == "10.10.12.0/22"
    error_message = "srdp-chart-values must hold ops-lb-source-cidr when the field is set."
  }
}

run "no_ops_lb_source_cidr_by_default" {
  command = plan

  assert {
    condition     = !contains(keys(output.secrets["srdp/srdp-chart-values"]), "ops-lb-source-cidr")
    error_message = "srdp-chart-values must not hold ops-lb-source-cidr when the field is unset."
  }
}

run "no_s3_paths_without_keys" {
  command = plan

  variables {
    ducklake_s3 = null
  }

  assert {
    condition = toset(keys(output.secrets)) == toset([
      "srdp/srdp-postgres", "srdp/postgres-ca", "srdp/srdp-chart-values",
    ])
    error_message = "Without ducklake_s3 the module must output no writer or reader path."
  }
}
