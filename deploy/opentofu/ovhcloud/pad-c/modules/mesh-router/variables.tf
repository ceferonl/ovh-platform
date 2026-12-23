variable "service_name" {
  description = "ID of the OVHcloud Public Cloud project."
  type        = string
}

variable "region" {
  description = "OVHcloud region of the router, for example RBX-A."
  type        = string
}

variable "name" {
  description = "Name of the router instance and its security group."
  type        = string
}

variable "network_id" {
  description = "OpenStack ID of the private network."
  type        = string
}

variable "subnet_id" {
  description = "ID of the subnet that holds the router."
  type        = string
}

variable "routes" {
  description = "CIDRs that the router advertises to the mesh."
  type        = list(string)

  validation {
    condition     = length(var.routes) > 0
    error_message = "routes must not be empty."
  }

  validation {
    condition     = alltrue([for r in var.routes : can(regex("/", r)) && can(cidrnetmask(r))])
    error_message = "Every routes value must be a valid CIDR with a / prefix, for example 10.10.0.0/20."
  }

  validation {
    condition     = alltrue([for r in var.routes : r != "0.0.0.0/0"])
    error_message = "routes must not contain 0.0.0.0/0."
  }
}

variable "tag" {
  description = "Headscale ACL tag of the router, for example tag:router-dev. It must equal the tag of the pre-auth key, which sets the tag at registration."
  type        = string

  validation {
    condition     = can(regex("^tag:router-(dev|stage|prod)$", var.tag))
    error_message = "tag must be tag:router-dev, tag:router-stage or tag:router-prod."
  }
}

variable "login_server" {
  description = "URL of the Headscale server, for example https://mesh.hhs.example.org."
  type        = string
}

variable "auth_key" {
  description = "Headscale pre-auth key that the router uses once to join."
  type        = string
  sensitive   = true
}

variable "flavor" {
  description = "Name of the instance flavor."
  type        = string
  default     = "d2-2"
}
