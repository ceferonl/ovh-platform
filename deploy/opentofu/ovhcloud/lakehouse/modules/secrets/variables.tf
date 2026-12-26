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
