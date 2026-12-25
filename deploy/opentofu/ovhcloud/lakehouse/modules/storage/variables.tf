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
