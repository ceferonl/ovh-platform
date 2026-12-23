variable "service_name" {
  description = "ID of the OVHcloud Public Cloud project."
  type        = string
}

variable "region" {
  description = "OVHcloud region of the subnet, for example RBX-A."
  type        = string
}

variable "name" {
  description = "Name of the load balancer and description of its Floating IP."
  type        = string
}

variable "network_id" {
  description = "OpenStack ID of the private network, from the network module."
  type        = string
}

variable "subnet_id" {
  description = "ID of the subnet of the nodes, from the network module. The subnet must have a gateway with an external IP."
  type        = string
}

variable "flavor" {
  description = "Flavor of the Octavia load balancer: SMALL, MEDIUM, LARGE or XL. A change recreates the load balancer and keeps the Floating IP."
  type        = string
  default     = "SMALL"

  validation {
    condition     = contains(["SMALL", "MEDIUM", "LARGE", "XL"], var.flavor)
    error_message = "flavor must be SMALL, MEDIUM, LARGE or XL."
  }
}

variable "node_addresses" {
  description = "Private IPv4 addresses of the nodes on the subnet. Each node becomes a member on the NodePorts of the public Traefik."
  type        = list(string)

  validation {
    condition     = alltrue([for a in var.node_addresses : can(regex("^(\\d{1,3}\\.){3}\\d{1,3}$", a)) && can(cidrhost("${a}/32", 0))])
    error_message = "Every node_addresses value must be an IPv4 address, for example 10.10.1.225."
  }
}
