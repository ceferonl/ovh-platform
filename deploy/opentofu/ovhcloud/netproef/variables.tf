variable "stage" {
  description = "Trial stage: 0 network, 1 VM, 2 load balancer, 3 gateway, 4 DHCP. A lower stage removes the resources of the higher stages."
  type        = number
  default     = 0

  validation {
    condition     = contains([0, 1, 2, 3, 4], var.stage)
    error_message = "stage must be 0, 1, 2, 3 or 4."
  }
}

variable "service_name" {
  description = "ID of the Public Cloud project srdp-hhs-demo."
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
  description = "Private IPv4 address of the dev node behind the trial load balancer."
  type        = string
}

variable "traefik_host" {
  description = "Host header for the requests to the public Traefik of dev."
  type        = string
}
