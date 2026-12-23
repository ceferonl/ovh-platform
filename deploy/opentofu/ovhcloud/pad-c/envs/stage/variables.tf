variable "service_name" {
  description = "ID of the Public Cloud project. Set it as TF_VAR_service_name in ~/.config/srdp-hhs/ovhcloud-<env>.secrets."
  type        = string
}

variable "vrack_id" {
  description = "ID of the existing vRack of the project. The operator writes it as TF_VAR_vrack_id in ~/.config/srdp-hhs/ovhcloud-<env>.secrets, and padc-access writes it again."
  type        = string
}

variable "break_glass_cidr" {
  description = "CIDR that may reach the Kubernetes API, for example 203.0.113.7/32. An empty value (TF_VAR_break_glass_cidr=) removes it from the allow-list."
  type        = string
}

variable "atlantis_cidr" {
  description = "CIDR of the Atlantis host. Null leaves it out of the API allow-list."
  type        = string
  default     = null
}

variable "postgres_allow_integration_subnet" {
  description = "Allow the integration subnet to reach the database. Set it to true when the integration cluster joins (#104)."
  type        = bool
  default     = false
}

variable "eso_okms_token" {
  description = "Token with which External Secrets reads OVHcloud Secret Manager. padc-access writes it as TF_VAR_eso_okms_token in ~/.config/srdp-hhs/ovhcloud-<env>.secrets."
  type        = string
  sensitive   = true
}

variable "git_url" {
  description = "Repository that Flux reads. It is public, so Flux needs no deploy key."
  type        = string
  default     = "https://github.com/ceferonl/srdp-hhs-demo.git"
}

variable "git_branch" {
  description = "Branch that Flux reads."
  type        = string
  default     = "main"
}
