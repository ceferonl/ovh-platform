variable "resource_group_name" {
  description = "Name of the existing resource group that holds every resource."
  type        = string
}

variable "location" {
  description = "Azure region of every resource."
  type        = string
  default     = "swedencentral"
}

variable "budget_amount" {
  description = "Monthly budget of the resource group, in the billing currency."
  type        = number
  sensitive   = true
}

variable "budget_contact_email" {
  description = "Address that receives the budget alerts."
  type        = string
  sensitive   = true
}

variable "kube_version" {
  description = "Kubernetes version of the AKS cluster, chosen at run time."
  type        = string
}

variable "node_vm_size" {
  description = "VM size of the AKS node pool."
  type        = string
  default     = "Standard_D4s_v6"
}

variable "node_count" {
  description = "Number of nodes in the AKS node pool."
  type        = number
  default     = 2
}

variable "integration_enabled" {
  description = "Add the node pool for Kafka and logical WAL for the integration layer."
  type        = bool
  default     = false
}

variable "postgres_sku_name" {
  description = "SKU of the PostgreSQL Flexible Server, with the tier as prefix."
  type        = string
  default     = "GP_Standard_D2ads_v5"
}

variable "api_authorized_cidrs" {
  description = "CIDR ranges that may reach the Kubernetes API."
  type        = list(string)
}

variable "dns_zone" {
  description = "DNS zone at OVHcloud that holds the records of the test run."
  type        = string
}

variable "dns_subdomain" {
  description = "Subdomain in the DNS zone, for the platform and its wildcard."
  type        = string
}
