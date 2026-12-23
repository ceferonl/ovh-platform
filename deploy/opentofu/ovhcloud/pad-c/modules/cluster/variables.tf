variable "service_name" {
  description = "ID of the OVHcloud Public Cloud project."
  type        = string
}

variable "region" {
  description = "OVHcloud region of the cluster, for example RBX-A."
  type        = string
}

variable "name" {
  description = "Name of the cluster."
  type        = string
}

variable "kube_version" {
  description = "Kubernetes version, for example 1.31. Null selects the newest version."
  type        = string
  default     = null
}

variable "network_id" {
  description = "OpenStack ID of the private network, from the network module."
  type        = string
}

variable "subnet_id" {
  description = "ID of the subnet for the nodes, from the network module."
  type        = string
}

variable "api_allowed_cidrs" {
  description = "CIDR ranges that may reach the Kubernetes API server."
  type        = list(string)

  validation {
    condition     = length(var.api_allowed_cidrs) > 0
    error_message = "api_allowed_cidrs must not be empty."
  }

  validation {
    condition     = alltrue([for v in var.api_allowed_cidrs : can(regex("/", v)) && can(cidrnetmask(v))])
    error_message = "Every api_allowed_cidrs value must be a valid CIDR with a / prefix, for example 203.0.113.7/32."
  }

  validation {
    condition     = alltrue([for v in var.api_allowed_cidrs : v != "0.0.0.0/0"])
    error_message = "api_allowed_cidrs must not contain 0.0.0.0/0."
  }

  validation {
    condition     = alltrue([for v in var.api_allowed_cidrs : try(tonumber(split("/", v)[1]) >= 24, false)])
    error_message = "Every api_allowed_cidrs prefix must be /24 or longer."
  }

  validation {
    condition     = alltrue([for v in var.api_allowed_cidrs : try(cidrhost(v, 0) == split("/", v)[0], false)])
    error_message = "Every api_allowed_cidrs value must be a network address without host bits, for example 192.0.2.0/24."
  }
}

variable "nodepool" {
  description = "Node pool of the cluster. The autoscaler changes desired_nodes after creation."
  type = object({
    flavor        = string
    min_nodes     = number
    max_nodes     = number
    desired_nodes = number
  })
}
