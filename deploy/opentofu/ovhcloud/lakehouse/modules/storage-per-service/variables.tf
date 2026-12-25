# SPDX-License-Identifier: MPL-2.0
variable "service_name" {
  description = "ID of the OVHcloud Public Cloud project."
  type        = string
}

variable "storage_region" {
  description = "Object Storage region in upper case, such as GRA."
  type        = string
}

variable "name_prefix" {
  description = "Prefix for the bucket name and the user descriptions, for example platform-stage."
  type        = string
}

variable "lake_prefix" {
  description = "Prefix of the lake in the bucket, without slashes, for example dev."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]*$", var.lake_prefix))
    error_message = "lake_prefix must be lower case letters, digits and hyphens, and must not start with a hyphen."
  }
}
