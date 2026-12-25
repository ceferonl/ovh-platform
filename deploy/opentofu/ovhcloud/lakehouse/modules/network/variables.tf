variable "service_name" {
  description = "ID of the OVHcloud Public Cloud project."
  type        = string
}

variable "region" {
  description = "OVHcloud region of the private network, for example RBX-A."
  type        = string
}

variable "vrack_id" {
  description = "ID of the vRack that the project joins."
  type        = string
}

variable "vlan_id" {
  description = "VLAN ID of the private network."
  type        = number
}

variable "name" {
  description = "Name prefix for the network, the subnet and the gateway."
  type        = string
}

# MKS uses 10.2.0.0/16 and 10.3.0.0/16 inside the cluster.
# A CIDR overlaps such a range when both addresses match after masking with the shorter prefix.
variable "subnet_cidr" {
  description = "CIDR of the subnet for the MKS nodes. Must stay outside 10.2.0.0/16 and 10.3.0.0/16."
  type        = string

  validation {
    condition     = can(cidrnetmask(var.subnet_cidr))
    error_message = "subnet_cidr must be a valid IPv4 CIDR."
  }

  validation {
    condition = try(alltrue([
      for mks in ["10.2.0.0/16", "10.3.0.0/16"] :
      cidrhost("${cidrhost(var.subnet_cidr, 0)}/${min(tonumber(split("/", var.subnet_cidr)[1]), 16)}", 0)
      != cidrhost("${cidrhost(mks, 0)}/${min(tonumber(split("/", var.subnet_cidr)[1]), 16)}", 0)
    ]), true)
    error_message = "subnet_cidr must not overlap 10.2.0.0/16 or 10.3.0.0/16, which MKS uses internally."
  }
}

variable "integration_subnet_cidr" {
  description = "CIDR that the integration cluster (#104) uses for its own subnet. Null when none is reserved. This module creates no resource for it."
  type        = string
  default     = null

  validation {
    condition     = var.integration_subnet_cidr == null || can(cidrnetmask(var.integration_subnet_cidr))
    error_message = "integration_subnet_cidr must be a valid IPv4 CIDR."
  }

  validation {
    condition = var.integration_subnet_cidr == null || try(alltrue([
      for mks in ["10.2.0.0/16", "10.3.0.0/16"] :
      cidrhost("${cidrhost(var.integration_subnet_cidr, 0)}/${min(tonumber(split("/", var.integration_subnet_cidr)[1]), 16)}", 0)
      != cidrhost("${cidrhost(mks, 0)}/${min(tonumber(split("/", var.integration_subnet_cidr)[1]), 16)}", 0)
    ]), true)
    error_message = "integration_subnet_cidr must not overlap 10.2.0.0/16 or 10.3.0.0/16, which MKS uses internally."
  }

  validation {
    condition = var.integration_subnet_cidr == null || try(
      cidrhost("${cidrhost(var.integration_subnet_cidr, 0)}/${min(tonumber(split("/", var.integration_subnet_cidr)[1]), tonumber(split("/", var.subnet_cidr)[1]))}", 0)
      != cidrhost("${cidrhost(var.subnet_cidr, 0)}/${min(tonumber(split("/", var.integration_subnet_cidr)[1]), tonumber(split("/", var.subnet_cidr)[1]))}", 0),
      true
    )
    error_message = "integration_subnet_cidr must not overlap subnet_cidr."
  }
}

variable "allocation_pool" {
  description = "Address pool that DHCP of this subnet hands out. Null keeps the provider default, the whole subnet."
  type = object({
    start = string
    end   = string
  })
  default = null
}
