variable "integration_service_name" {
  description = "ID of the Public Cloud project platform-demo, which holds the integration cluster of dev (ADR 0023). Set it as TF_VAR_integration_service_name in ~/.config/platform/ovhcloud-dev.secrets."
  type        = string
}

variable "state_bucket" {
  description = "State bucket of dev, which holds the pad C and pad D states. padc-bootstrap writes it as TF_VAR_state_bucket."
  type        = string
}

variable "state_s3_region" {
  description = "S3 region of the state bucket. The ops-lb-* recipes read it from ~/.config/platform/ovhcloud-<env>-backend.hcl."
  type        = string
}

variable "state_s3_endpoint" {
  description = "S3 endpoint of the state bucket. The ops-lb-* recipes read it from ~/.config/platform/ovhcloud-<env>-backend.hcl."
  type        = string
}
