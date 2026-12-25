# SPDX-License-Identifier: MPL-2.0
variable "service_name" {
  description = "ID of the Public Cloud project platform-demo."
  type        = string
}

variable "client_cidr" {
  description = "Own public address of the operator as a /32, allowed on every database."
  type        = string

  validation {
    condition     = endswith(var.client_cidr, "/32")
    error_message = "client_cidr must end in /32."
  }
}

variable "kafka_version" {
  description = "Managed Kafka version."
  type        = string
  default     = "4.2"

  validation {
    condition     = contains(["4.2", "4.3"], var.kafka_version)
    error_message = "kafka_version must be 4.2 or 4.3."
  }
}

variable "kafka_flavor" {
  description = "Node flavor of the Kafka cluster."
  type        = string
  default     = "b3-8"

  validation {
    condition     = contains(["b3-8", "b3-16"], var.kafka_flavor)
    error_message = "kafka_flavor must be b3-8 or b3-16."
  }
}

variable "phase3" {
  description = "Create managed PostgreSQL and managed Kafka Connect."
  type        = bool
  default     = true
}

variable "fallback_vm" {
  description = "Create the fallback VM that runs the Postgres source for Kafka Connect."
  type        = bool
  default     = false

  validation {
    condition     = !var.fallback_vm || var.phase3
    error_message = "fallback_vm needs phase3, because the VM allows the Connect egress addresses."
  }
}

variable "connect_egress_extra" {
  description = "Extra outbound IPv4 addresses of managed Kafka Connect, without prefix."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for ip in var.connect_egress_extra : can(regex("^([0-9]{1,3}\\.){3}[0-9]{1,3}$", ip))])
    error_message = "Every connect_egress_extra element must be an IPv4 address without prefix."
  }
}
