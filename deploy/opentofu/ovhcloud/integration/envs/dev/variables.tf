variable "integration_service_name" {
  description = "ID of the Public Cloud project srdp-hhs-demo, which holds the integration cluster of dev (ADR 0023). Set it as TF_VAR_integration_service_name in ~/.config/srdp-hhs/ovhcloud-dev.secrets."
  type        = string
}

variable "break_glass_cidr" {
  description = "Single-host CIDR of the operator that may reach the Kubernetes API. An empty value (TF_VAR_break_glass_cidr=) removes it from the allow-list."
  type        = string
}

variable "atlantis_cidr" {
  description = "CIDR of the Atlantis host. Null leaves it out of the API allow-list."
  type        = string
  default     = null
}

variable "okms_id" {
  description = "ID of the Secret Manager of the data platform. The padd-* recipes set it from OKMS_ID."
  type        = string
}

variable "integration_okms_id" {
  description = "ID of the Secret Manager of the integration layer. The padd-* recipes set it from INTEGRATION_OKMS_ID."
  type        = string
}

variable "integration_eso_okms_token" {
  description = "Token with which External Secrets on the integration cluster reads its Secret Manager. padc-access writes it as TF_VAR_integration_eso_okms_token in ~/.config/srdp-hhs/ovhcloud-<env>.secrets."
  type        = string
  sensitive   = true
}

variable "state_bucket" {
  description = "State bucket of the project, which holds the pad C state. padc-bootstrap writes it as TF_VAR_state_bucket."
  type        = string
}

variable "state_s3_region" {
  description = "S3 region of the state bucket. The padd-* recipes read it from ~/.config/srdp-hhs/ovhcloud-<env>-backend.hcl."
  type        = string
}

variable "state_s3_endpoint" {
  description = "S3 endpoint of the state bucket. The padd-* recipes read it from ~/.config/srdp-hhs/ovhcloud-<env>-backend.hcl."
  type        = string
}

variable "kafka_port" {
  description = "Port of the managed Kafka of integration/envs/dev-kafka, which the policy allow-kafka opens."
  type        = number
  default     = 20186

  validation {
    condition     = var.kafka_port >= 1 && var.kafka_port <= 65535 && floor(var.kafka_port) == var.kafka_port
    error_message = "kafka_port must be a whole number between 1 and 65535."
  }
}

variable "git_url" {
  description = "Repository that Flux reads. It is public, so Flux needs no deploy key."
  type        = string
  default     = "https://github.com/ceferonl/srdp-hhs-demo.git"
}

variable "git_branch" {
  description = "Branch that Flux reads."
  type        = string
  default     = "main"
}
