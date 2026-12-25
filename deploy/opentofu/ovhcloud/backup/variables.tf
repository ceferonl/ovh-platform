# SPDX-License-Identifier: MPL-2.0
variable "service_name" {
  description = "ID of the Public Cloud project platform-demo."
  type        = string
}

# Not storage_region, because secrets.sh sets one value for this root and the root of the cluster.
variable "backup_region" {
  description = "Object Storage region of the backup bucket, in upper case and outside GRA, where the cluster runs. It needs no compute quota."
  type        = string
  default     = "DE"

  validation {
    condition     = contains(["DE", "RBX", "SBG", "WAW"], var.backup_region)
    error_message = "backup_region must be DE, RBX, SBG or WAW."
  }
}

variable "retention_days" {
  description = "Days after which a backup and an old version of an object are deleted."
  type        = number
  default     = 14
}
