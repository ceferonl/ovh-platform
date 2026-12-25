# SPDX-License-Identifier: MPL-2.0
variable "service_name" {
  description = "ID of the Public Cloud project."
  type        = string
}

variable "storage_region" {
  description = "Object Storage region of the bucket, in upper case."
  type        = string
}

variable "bucket_name" {
  description = "Name of the bucket."
  type        = string
}

variable "description" {
  description = "Description of the owner user; the writer user gets the suffix writer."
  type        = string
}

variable "retention_days" {
  description = "Days after which a backup and an old version of an object are deleted."
  type        = number
  default     = 14

  validation {
    condition     = var.retention_days >= 1
    error_message = "retention_days must be 1 or more."
  }
}
