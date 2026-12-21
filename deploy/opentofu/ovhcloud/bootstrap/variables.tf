variable "storage_region" {
  description = "Object Storage region in upper case, such as GRA."
  type        = string
  default     = "GRA"
}

variable "service_name" {
  description = "ID of the OVHcloud Public Cloud project, set as TF_VAR_service_name in secrets.sh."
  type        = string
}
