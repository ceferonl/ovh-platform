locals {
  paths = {
    "srdp-postgres"           = "srdp/srdp-postgres"
    "postgres-ca"             = "srdp/postgres-ca"
    "srdp-ducklake-s3-writer" = "srdp/srdp-ducklake-s3-writer"
    "srdp-ducklake-s3-reader" = "srdp/srdp-ducklake-s3-reader"
    "srdp-chart-values"       = "srdp/srdp-chart-values"
  }

  data = {
    "srdp-postgres" = {
      password = var.postgres.admin_password
      username = var.postgres.admin_user
      host     = var.postgres.host
    }
    "postgres-ca" = {
      "ca.crt" = var.postgres.ca_certificate
    }
    "srdp-ducklake-s3-writer" = {
      "key-id" = var.ducklake_s3.writer_access_key_id
      secret   = var.ducklake_s3.writer_secret_access_key
    }
    "srdp-ducklake-s3-reader" = {
      "key-id" = var.ducklake_s3.reader_access_key_id
      secret   = var.ducklake_s3.reader_secret_access_key
    }
    "srdp-chart-values" = { for key, value in {
      "postgres-host"      = var.chart_values.postgres_host
      "postgres-port"      = var.chart_values.postgres_port
      "s3-host"            = var.chart_values.s3_host
      "s3-region"          = var.chart_values.s3_region
      "ducklake-bucket"    = var.chart_values.ducklake_bucket
      "public-ip"          = var.chart_values.public_ip
      "subnet-cidr"        = var.chart_values.subnet_cidr
      "ops-lb-ip"          = var.chart_values.ops_lb_ip
      "ops-lb-source-cidr" = var.chart_values.ops_lb_source_cidr
    } : key => value if value != null }
  }
}
