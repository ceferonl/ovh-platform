# SPDX-License-Identifier: MPL-2.0
variable "service_name" {
  description = "ID of the Public Cloud project srdp-hhs-demo."
  type        = string
}

variable "region" {
  description = "OVHcloud region of the MKS cluster, such as GRA9."
  type        = string
}

variable "client_cidr" {
  description = "Own public address of the operator as a /32, allowed on the Kubernetes API."
  type        = string

  validation {
    condition     = endswith(var.client_cidr, "/32")
    error_message = "client_cidr must end in /32."
  }
}

variable "kube_version" {
  description = "Kubernetes minor version, such as 1.33. Null takes the provider default."
  type        = string
  default     = null
}
