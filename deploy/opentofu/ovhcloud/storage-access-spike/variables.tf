# SPDX-License-Identifier: MPL-2.0
variable "service_name" {
  description = "ID of the OVHcloud Public Cloud project, set as TF_VAR_service_name in secrets.sh."
  type        = string
}

variable "storage_region" {
  description = "Object Storage region in upper case, such as GRA."
  type        = string
  default     = "GRA"
}

variable "layers" {
  description = "Layers of the lake. Each layer gets one S3 user limited to its own prefix."
  type        = list(string)
  default     = ["bronze", "silver", "gold"]
}

variable "key_generations" {
  description = "Generations of S3 keys per layer user. A second generation lets the spike rotate a key."
  type        = list(string)
  default     = ["1"]
}

variable "list_prefix_condition" {
  description = "Limit s3:ListBucket to the layer prefix with a Condition. Set false if the OVHcloud API rejects a Condition."
  type        = bool
  default     = true
}
