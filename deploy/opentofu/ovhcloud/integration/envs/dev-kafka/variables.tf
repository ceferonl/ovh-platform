# SPDX-License-Identifier: MPL-2.0
variable "integration_service_name" {
  description = "ID of the Public Cloud project platform-demo, which holds the integration cluster and the managed Kafka of dev. Set it as TF_VAR_integration_service_name in ~/.config/platform/ovhcloud-dev.secrets."
  type        = string
}

variable "okms_id" {
  description = "ID of the Secret Manager of the data platform. The padd-* recipes set it from OKMS_ID."
  type        = string
}

variable "integration_okms_id" {
  description = "ID of the Secret Manager of the integration layer. The padd-* recipes set it from INTEGRATION_OKMS_ID."
  type        = string
}

variable "state_bucket" {
  description = "State bucket of the project, which holds the pad D state. padc-bootstrap writes it as TF_VAR_state_bucket."
  type        = string
}

variable "state_s3_region" {
  description = "S3 region of the state bucket. The padd-* recipes read it from ~/.config/platform/ovhcloud-<env>-backend.hcl."
  type        = string
}

variable "state_s3_endpoint" {
  description = "S3 endpoint of the state bucket. The padd-* recipes read it from ~/.config/platform/ovhcloud-<env>-backend.hcl."
  type        = string
}

variable "kafka_version" {
  description = "Managed Kafka version."
  type        = string
  default     = "4.3"

  validation {
    condition     = contains(["4.2", "4.3"], var.kafka_version)
    error_message = "kafka_version must be 4.2 or 4.3."
  }
}

variable "kafka_flavor" {
  description = "Node flavor of the Kafka cluster."
  type        = string
  default     = "b3-8"

  validation {
    condition     = contains(["b3-8", "b3-16"], var.kafka_flavor)
    error_message = "kafka_flavor must be b3-8 or b3-16."
  }
}
