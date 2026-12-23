variable "service_name" {
  description = "ID of the Public Cloud project srdp-hhs-demo."
  type        = string
}

variable "demo_vrack_id" {
  description = "vRack of srdp-hhs-demo before the trial, such as pn-1234567."
  type        = string

  validation {
    condition     = can(regex("^pn-[0-9]+$", var.demo_vrack_id))
    error_message = "demo_vrack_id must look like pn-1234567."
  }
}

variable "dev_vrack_id" {
  description = "vRack of srdp-hhs-dev, such as pn-1234567."
  type        = string

  validation {
    condition     = can(regex("^pn-[0-9]+$", var.dev_vrack_id))
    error_message = "dev_vrack_id must look like pn-1234567."
  }

  validation {
    condition     = var.dev_vrack_id != var.demo_vrack_id
    error_message = "dev_vrack_id and demo_vrack_id must differ."
  }
}

variable "rollback" {
  description = "Add the detach right on the dev vRack for the rollback. Set it only after a failed trial and a new approval."
  type        = bool
  default     = false
}
