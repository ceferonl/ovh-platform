variable "okms_id" {
  type        = string
  description = "ID of the Secret Manager (OKMS) of the environment."

  validation {
    condition     = try(length(trimspace(var.okms_id)) > 0, false)
    error_message = "okms_id must name the Secret Manager of the environment. Set TF_VAR_okms_id with just padc-access <env>."
  }
}

variable "postgres" {
  type = object({
    admin_user     = string
    admin_password = string
    host           = string
    ca_certificate = string
  })
  sensitive   = true
  description = "Managed Postgres admin login, host and CA certificate, from the postgres module outputs of the environment."
}

variable "ducklake_s3" {
  type = object({
    writer_access_key_id     = string
    writer_secret_access_key = string
    reader_access_key_id     = string
    reader_secret_access_key = string
  })
  sensitive   = true
  description = "S3 access keys of the DuckLake writer and reader, from the object storage outputs of the environment."
}

variable "chart_values" {
  type = object({
    postgres_host   = string
    postgres_port   = number
    s3_host         = string
    s3_region       = string
    ducklake_bucket = string
  })
  description = "Non-secret chart values: Postgres host and port, S3 host and region, and the DuckLake bucket, from the root outputs of the environment."
}
