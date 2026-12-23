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

variable "mesh_router" {
  description = "Create the mesh router of this environment and publish its routes to the Secret Manager. Set TF_VAR_mesh_router=true."
  type        = bool
  default     = false

  validation {
    condition     = !var.mesh_router || (var.okms_id != null && var.mesh_login_server != null)
    error_message = "mesh_router needs okms_id and mesh_login_server."
  }
}

variable "okms_id" {
  description = "ID of the Secret Manager of the environment. padc-access writes it as TF_VAR_okms_id."
  type        = string
  default     = null
}

variable "mesh_login_server" {
  description = "URL of the Headscale server, for example https://mesh.hhs.example.org. Set TF_VAR_mesh_login_server."
  type        = string
  default     = null
}

variable "integration_api" {
  description = "Read integration/api-address from the Secret Manager and route it through the mesh router. Set it once pad D has published the address."
  type        = bool
  default     = false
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
