variable "region" {
  description = "Scaleway region of the stack."
  type        = string
  default     = "nl-ams"
}

variable "zone" {
  description = "Scaleway zone of the zonal resources: nodes, Public Gateway and load balancer IP."
  type        = string
  default     = "nl-ams-1"
}

variable "project_id" {
  description = "ID of the Scaleway Project, set as TF_VAR_project_id from SCW_DEFAULT_PROJECT_ID."
  type        = string
}

variable "operator_cidr" {
  description = "Public IP of the operator as a /32, the only address besides the Public Gateway that reaches the Kubernetes API. Null drops the operator rule; just scaleway-down passes null when it cannot read the IP."
  type        = string
  default     = null

  validation {
    condition     = var.operator_cidr == null || can(cidrhost(var.operator_cidr, 0))
    error_message = "operator_cidr must be a CIDR, the public IP of the operator followed by /32."
  }
}

variable "tofu_access_key" {
  description = "Access key of the IAM application that runs tofu, set as TF_VAR_tofu_access_key from SCW_ACCESS_KEY."
  type        = string
}

variable "git_url" {
  description = "Repository that Flux reads. It is public, so Flux needs no deploy key."
  type        = string
  default     = "https://github.com/ceferonl/polder.git"
}

variable "git_branch" {
  description = "Branch that Flux reads, set by just scaleway-up to the current branch."
  type        = string
}

variable "kube_version" {
  description = "Kubernetes version of the Kapsule cluster, such as 1.34.1. Null takes the latest that Kapsule offers."
  type        = string
  default     = null
}

variable "node_type" {
  description = "Instance type of the nodes, x86_64 because the Marquez image has no arm64 build. Without a verified identity the quota is 0 for PRO2-S and 5 for DEV1-L."
  type        = string
  default     = "DEV1-L"
}

variable "integration_enabled" {
  description = "Prepares the stack for the integration layer: more nodes and logical WAL on the database, set as TF_VAR_integration_enabled."
  type        = bool
  default     = false
}

variable "integration_node_count" {
  description = "Number of nodes with the integration layer, set as TF_VAR_integration_node_count. Three brokers need a node each, and the DEV1-L quota is 5."
  type        = number
  default     = 5

  validation {
    condition     = var.integration_node_count >= 3 && var.integration_node_count <= 5
    error_message = "integration_node_count must be from 3 to 5."
  }
}

variable "postgres_engine" {
  description = "Engine of the Managed Database for PostgreSQL."
  type        = string
  default     = "PostgreSQL-17"
}

variable "postgres_node_type" {
  description = "Node type of the Managed Database for PostgreSQL."
  type        = string
  default     = "DB-DEV-S"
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
