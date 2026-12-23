variable "service_name" {
  description = "ID of the Public Cloud project."
  type        = string
}

variable "region" {
  description = "Database region, for example RBX. This is not the network region."
  type        = string
}

variable "name" {
  description = "Name of the cluster. It becomes the description of the database service."
  type        = string
}

variable "network_id" {
  description = "OpenStack ID of the private network."
  type        = string
}

variable "subnet_id" {
  description = "ID of the subnet that holds the database nodes."
  type        = string
}

variable "plan" {
  description = "Service plan: discovery (one node) or production (two nodes)."
  type        = string
}

variable "flavor" {
  description = "Node flavor, for example b3-4."
  type        = string
}

variable "engine_version" {
  description = "PostgreSQL major version."
  type        = string
  default     = "18"
}

variable "allowed_cidrs" {
  description = "Private ranges that may connect to the database."
  type        = list(string)

  validation {
    condition     = length(var.allowed_cidrs) > 0
    error_message = "allowed_cidrs must hold at least one range."
  }

  validation {
    condition     = alltrue([for v in var.allowed_cidrs : strcontains(v, "/") && can(cidrnetmask(v))])
    error_message = "Every value of allowed_cidrs must be a CIDR range with a prefix length, such as 10.10.0.0/20."
  }

  validation {
    condition = alltrue([
      for v in var.allowed_cidrs : try(anytrue([
        for p in ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"] :
        cidrcontains(p, cidrhost(v, 0)) && tonumber(split("/", v)[1]) >= tonumber(split("/", p)[1])
      ]), false)
    ])
    error_message = "Every value of allowed_cidrs must lie within 10.0.0.0/8, 172.16.0.0/12 or 192.168.0.0/16."
  }
}

variable "deletion_protection" {
  description = "Block deletion of the database service."
  type        = bool
  default     = true
}

variable "admin_password_reset" {
  description = "Change this value to rotate the avnadmin password. The provider resets the password whenever it changes."
  type        = string
  default     = "1"

  validation {
    condition     = length(var.admin_password_reset) > 0
    error_message = "admin_password_reset must not be empty."
  }
}
