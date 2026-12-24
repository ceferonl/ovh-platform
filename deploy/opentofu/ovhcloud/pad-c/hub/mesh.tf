# SPDX-License-Identifier: MPL-2.0

variable "hub_service_name" {
  description = "ID of the OVHcloud Public Cloud project of the hub."
  type        = string
}

variable "hub_region" {
  description = "OVHcloud region of the Headscale VM."
  type        = string
  default     = "GRA11"
}

variable "operator_ssh_cidr" {
  description = "CIDR range from which the operator reaches the Headscale VM over SSH."
  type        = string

  validation {
    condition     = can(regex("/", var.operator_ssh_cidr)) && can(cidrnetmask(var.operator_ssh_cidr))
    error_message = "operator_ssh_cidr must be a valid CIDR with a / prefix, for example 203.0.113.7/32."
  }
}

variable "security_groups_enabled" {
  description = "Create the OVHcloud security groups for the hub VMs. Off by default: the account refuses them, and nftables on each VM is the firewall (#276, #281)."
  type        = bool
  default     = false
}

variable "operator_ssh_public_key" {
  description = "OpenSSH public key of the operator, injected for the user debian."
  type        = string
}

variable "operator_ssh_private_key_file" {
  description = "Private key file that matches operator_ssh_public_key. The provisioner reads it to copy the Headscale files."
  type        = string
  default     = "~/.config/srdp-hhs/padc-hub-ssh"
}

variable "operators" {
  description = "Headscale user names of the operators, without the trailing @."
  type        = list(string)
}

variable "environments" {
  description = "Environments that the mesh serves. routed is true once `just padc-secrets <env>` wrote mesh/routes to its OKMS."
  type = map(object({
    service_name = string
    okms_id      = string
    routed       = optional(bool, false)
  }))

  validation {
    condition     = alltrue([for env in keys(var.environments) : contains(["dev", "stage", "prod"], env)])
    error_message = "environments keys must be dev, stage or prod."
  }
}

locals {
  # Debian package from the Headscale GitHub release, pinned by version and sha256.
  headscale_version = "0.29.9"
  headscale_sha256  = "cfda760efbbc2d619e02a4054a9eca5ac52797acb7120a0845d43535e816e0b5"

  mesh_hostname = "mesh.hhs.${var.parent_zone}"

  headscale_nftables = templatefile("${path.module}/../templates/nftables.conf.tftpl", {
    rules = [
      { comment = "Headscale control and DERP over HTTPS, ACME TLS-ALPN-01", protocol = "tcp", port = 443, sources = ["0.0.0.0/0"] },
      { comment = "STUN of the embedded DERP server", protocol = "udp", port = 3478, sources = ["0.0.0.0/0"] },
      { comment = "SSH of the operator", protocol = "tcp", port = 22, sources = [var.operator_ssh_cidr] },
    ]
    interface_rules = []
  })

  cloud_init = templatefile("${path.module}/templates/cloud-init.yaml.tftpl", {
    headscale_version = local.headscale_version
    headscale_sha256  = local.headscale_sha256
    nftables_ruleset  = local.headscale_nftables
  })

  headscale_image_ids  = [for i in data.ovh_cloud_instance_images.hub.images : i.id if i.name == "Debian 12" && i.region == var.hub_region]
  headscale_flavor_ids = [for f in data.ovh_cloud_instance_flavors.hub.flavors : f.id if f.name == "d2-2" && f.region == var.hub_region]

  mesh_public_ip = one([
    for a in flatten([for n in ovh_cloud_instance.headscale.current_state.networks : n.addresses]) : a.ip if a.version == 4
  ])
}

data "ovh_cloud_instance_images" "hub" {
  service_name = var.hub_service_name
  region       = var.hub_region
}

data "ovh_cloud_instance_flavors" "hub" {
  service_name = var.hub_service_name
  region       = var.hub_region
}

resource "ovh_cloud_security_group" "headscale" {
  count = var.security_groups_enabled ? 1 : 0

  service_name = var.hub_service_name
  region       = var.hub_region
  name         = "srdp-hhs-headscale"
  description  = "Headscale: HTTPS and STUN from anywhere, SSH from the operator only."

  rule = [
    {
      description      = "Headscale control and DERP over HTTPS, ACME TLS-ALPN-01"
      direction        = "INGRESS"
      ethernet_type    = "IPV4"
      protocol         = "TCP"
      port_range_min   = 443
      port_range_max   = 443
      remote_ip_prefix = "0.0.0.0/0"
    },
    {
      description      = "STUN of the embedded DERP server"
      direction        = "INGRESS"
      ethernet_type    = "IPV4"
      protocol         = "UDP"
      port_range_min   = 3478
      port_range_max   = 3478
      remote_ip_prefix = "0.0.0.0/0"
    },
    {
      description      = "SSH of the operator"
      direction        = "INGRESS"
      ethernet_type    = "IPV4"
      protocol         = "TCP"
      port_range_min   = 22
      port_range_max   = 22
      remote_ip_prefix = var.operator_ssh_cidr
    },
    {
      description      = "Outbound IPv4"
      direction        = "EGRESS"
      ethernet_type    = "IPV4"
      remote_ip_prefix = "0.0.0.0/0"
    },
  ]
}

moved {
  from = ovh_cloud_security_group.headscale
  to   = ovh_cloud_security_group.headscale[0]
}

resource "ovh_cloud_ssh_key" "operator" {
  service_name = var.hub_service_name
  name         = "srdp-hhs-hub-operator"
  public_key   = var.operator_ssh_public_key
}

# The VM holds the SQLite database with every node, so no change may rebuild it.
# The provider updates user_data and image_id in place and documents a reinstall
# for both. OVHcloud publishes each
# Debian 12 build under a new image ID, and the SSH key only matters at create.
resource "ovh_cloud_instance" "headscale" {
  service_name = var.hub_service_name
  region       = var.hub_region
  name         = "srdp-hhs-headscale"
  flavor_id    = try(local.headscale_flavor_ids[0], null)
  image_id     = try(local.headscale_image_ids[0], null)
  ssh_key_name = ovh_cloud_ssh_key.operator.name
  # null gives the group default, [] would accept no inbound traffic at all.
  security_group_ids = var.security_groups_enabled ? [ovh_cloud_security_group.headscale[0].id] : null
  user_data          = base64encode(local.cloud_init)

  networks = [{
    auto_assign_public_ip = true
  }]

  lifecycle {
    prevent_destroy = true
    ignore_changes  = [user_data, image_id, ssh_key_name]

    precondition {
      condition     = length(local.headscale_image_ids) > 0 && length(local.headscale_flavor_ids) > 0
      error_message = "Debian 12 or flavor d2-2 was not found in the hub region."
    }
  }
}

resource "ovh_domain_zone_record" "mesh" {
  zone      = data.ovh_domain_zone.parent.name
  subdomain = "mesh.hhs"
  fieldtype = "A"
  target    = local.mesh_public_ip
  ttl       = 300
}
