variable "kustomizations" {
  description = "Flux Kustomizations, one per folder of the leaf. Each path is a folder under deploy/gitops/clusters/ovhcloud/<leaf>/."
  type = list(object({
    name            = string
    path            = string
    depends_on      = optional(list(string), [])
    wait            = optional(bool, false)
    substitute_from = optional(list(object({ kind = string, name = string })), [])
  }))

  validation {
    condition     = alltrue([for k in var.kustomizations : can(regex("^deploy/gitops/clusters/ovhcloud/[a-z0-9-]+/[a-z0-9-]+$", k.path))])
    error_message = "Each path must be a folder of a leaf, such as deploy/gitops/clusters/ovhcloud/<leaf>/infra."
  }

  validation {
    condition     = length(distinct([for k in var.kustomizations : k.name])) == length(var.kustomizations)
    error_message = "Each Kustomization name must be unique."
  }

  validation {
    condition     = alltrue(flatten([for k in var.kustomizations : [for d in k.depends_on : contains([for o in var.kustomizations : o.name], d)]]))
    error_message = "Each name in depends_on must be the name of a Kustomization in the list."
  }
}

variable "git_url" {
  description = "Repository that Flux reads."
  type        = string
}

variable "git_branch" {
  description = "Branch that Flux reads."
  type        = string
}

variable "eso_okms_token" {
  description = "Token with which External Secrets reads OVHcloud Secret Manager."
  type        = string
  sensitive   = true
}

variable "flux_version" {
  description = "Version of the flux2 community chart."
  type        = string
  default     = "2.20.0"
}

variable "sync_version" {
  description = "Version of the flux2-sync community chart."
  type        = string
  default     = "1.16.0"
}

variable "sync_interval" {
  description = "How often Flux reads the repository and reconciles each Kustomization."
  type        = string
  default     = "2m"
}
