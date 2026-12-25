variable "service_name" {
  description = "ID of the Public Cloud project of the environment."
  type        = string
}

variable "env" {
  description = "Environment name: dev, stage or prod."
  type        = string

  validation {
    condition     = contains(["dev", "stage", "prod"], var.env)
    error_message = "env must be dev, stage or prod."
  }
}

variable "state_bucket" {
  description = "Name of the state bucket from the bootstrap. Null leaves out the S3 user of the plan account."
  type        = string
  default     = null
}

variable "vrack_id" {
  description = "Service name of the existing vRack that the project is attached to, such as pn-1234567."
  type        = string

  validation {
    condition     = can(regex("^pn-[0-9]+$", var.vrack_id))
    error_message = "vrack_id must look like pn-1234567."
  }
}

variable "integration_service_name" {
  description = "ID of the project platform-demo, which holds the integration cluster of dev (ADR 0023). Null for stage and prod. Set it as TF_VAR_integration_service_name in ~/.config/platform/ovhcloud-dev.secrets."
  type        = string
  default     = null

  validation {
    condition     = var.integration_service_name == null || (var.env == "dev" && try(length(var.integration_service_name) > 0, false))
    error_message = "integration_service_name may only be set for env dev, and not to an empty string."
  }
}

variable "ops_lb_access" {
  description = "Let the apply account manage the ops load balancer of dev in platform-demo until #278. Needs integration_service_name. Set it as TF_VAR_ops_lb_access=true in ~/.config/platform/ovhcloud-dev.secrets."
  type        = bool
  default     = false
  nullable    = false

  validation {
    condition     = !var.ops_lb_access || var.integration_service_name != null
    error_message = "ops_lb_access needs integration_service_name, the project platform-demo that holds the ops load balancer."
  }
}
