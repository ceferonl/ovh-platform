variable "stage" {
  description = "Trial stage: 0 network, 1 gateway, 2 VM, 3 port in the subnet of dev. A lower stage removes the resources of the higher stages."
  type        = number
  default     = 0

  validation {
    condition     = contains([0, 1, 2, 3], var.stage)
    error_message = "stage must be 0, 1, 2 or 3."
  }
}

variable "service_name" {
  description = "ID of the Public Cloud project platform-demo."
  type        = string
}

variable "postgres_ip" {
  description = "Private IPv4 address of the managed Postgres of dev."
  type        = string
}

variable "postgres_port" {
  description = "TCP port of the managed Postgres of dev."
  type        = number
}

variable "target_node_ip" {
  description = "Private IPv4 address of a dev node with the Traefik NodePort."
  type        = string
}

variable "traefik_host" {
  description = "Host header for the requests to the public Traefik of dev."
  type        = string
}
