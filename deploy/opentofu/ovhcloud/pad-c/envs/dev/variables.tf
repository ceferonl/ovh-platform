variable "service_name" {
  description = "ID of the Public Cloud project. Set it as TF_VAR_service_name in secrets.sh."
  type        = string
}

variable "vrack_id" {
  description = "ID of the vRack that the project joins. Set it as TF_VAR_vrack_id in secrets.sh."
  type        = string
}

variable "break_glass_cidr" {
  description = "CIDR that may always reach the Kubernetes API, for example 203.0.113.7/32."
  type        = string
}

variable "atlantis_cidr" {
  description = "CIDR of the Atlantis host. Null leaves it out of the API allow-list."
  type        = string
  default     = null
}
