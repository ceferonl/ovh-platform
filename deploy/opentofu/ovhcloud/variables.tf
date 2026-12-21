variable "service_name" {
  description = "ID of the Public Cloud project. Set it as TF_VAR_service_name in secrets.sh."
  type        = string
}

variable "kube_region" {
  description = "Public Cloud region of the MKS cluster, such as GRA11."
  type        = string
  default     = "GRA11"
}

variable "kube_plan" {
  description = "MKS plan, free or standard."
  type        = string
  default     = "free"
}

variable "kube_version" {
  description = "Kubernetes minor version, such as 1.32. Null takes the latest that MKS offers."
  type        = string
  default     = null
}

variable "node_flavor" {
  description = "Public Cloud flavor of the nodes, such as b3-8."
  type        = string
  default     = "b3-8"
}

variable "storage_region" {
  description = "Object Storage region in upper case, such as GRA."
  type        = string
  default     = "GRA"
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
  description = "How often Flux reads the repository and reconciles the leaf."
  type        = string
  default     = "2m"
}
