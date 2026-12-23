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
