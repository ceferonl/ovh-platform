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
  default     = null
  sensitive   = true
  description = "S3 access keys of the DuckLake writer and reader, from the object storage outputs of the environment. Null leaves out both paths, for an environment with a key per service."
}

variable "chart_values" {
  type = object({
    postgres_host      = string
    postgres_port      = number
    s3_host            = string
    s3_region          = string
    ducklake_bucket    = string
    public_ip          = string
    subnet_cidr        = string
    ops_lb_ip          = string
    ops_lb_source_cidr = optional(string)
  })
  description = "Non-secret chart values: Postgres host and port, S3 host and region, the DuckLake bucket, the Floating IP of the public load balancer, the subnet CIDR and the fixed private IP of the operator load balancer, from the root outputs of the environment."
}
