# SPDX-License-Identifier: MPL-2.0
variable "service_name" {
  description = "ID of the Public Cloud project srdp-hhs-demo."
  type        = string
}

variable "storage_region" {
  description = "Object Storage region in upper case, without compute quota requirements."
  type        = string
  default     = "DE"

  validation {
    condition     = contains(["DE", "RBX", "SBG", "WAW"], var.storage_region)
    error_message = "storage_region must be DE, RBX, SBG or WAW."
  }
}
