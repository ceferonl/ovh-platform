locals {
  # Static tarball from pkgs.tailscale.com, pinned by version and sha256.
  tailscale_version = "1.106.6"
  tailscale_sha256  = "c5913f5e0ffe507759df6bdc318c6668b808dd798dd48ccdb085403c3b702eb7"

  nftables = templatefile("${path.module}/../../templates/nftables.conf.tftpl", {
    rules           = []
    interface_rules = []
  })

  cloud_init = templatefile("${path.module}/templates/cloud-init.yaml.tftpl", {
    tailscale_version = local.tailscale_version
    tailscale_sha256  = local.tailscale_sha256
    login_server      = var.login_server
    auth_key          = var.auth_key
    routes            = join(",", var.routes)
    hostname          = var.name
    nftables_ruleset  = local.nftables
  })
}

data "ovh_cloud_instance_images" "this" {
  service_name = var.service_name
  region       = var.region
}

data "ovh_cloud_instance_flavors" "this" {
  service_name = var.service_name
  region       = var.region
}

locals {
  image_ids  = [for i in data.ovh_cloud_instance_images.this.images : i.id if i.name == "Debian 12" && i.region == var.region]
  flavor_ids = [for f in data.ovh_cloud_instance_flavors.this.flavors : f.id if f.name == var.flavor && f.region == var.region]
}

# No ingress rule, so the router accepts no inbound connection. The mesh uses outbound connections only.
# nftables on the VM also refuses inbound traffic, and mesh-join.sh starts tailscaled only after the ruleset.
resource "ovh_cloud_security_group" "this" {
  count = var.security_groups_enabled ? 1 : 0

  service_name = var.service_name
  region       = var.region
  name         = var.name
  description  = "Mesh router: no ingress, egress IPv4 only."

  rule = [{
    description      = "Outbound IPv4"
    direction        = "EGRESS"
    ethernet_type    = "IPV4"
    remote_ip_prefix = "0.0.0.0/0"
  }]
}

moved {
  from = ovh_cloud_security_group.this
  to   = ovh_cloud_security_group.this[0]
}

# The provider updates user_data in place, and OVHcloud then keeps the old VM and its
# configuration. A new hash of the cloud-init replaces this resource, and that
# replaces the router VM.
resource "terraform_data" "cloud_init" {
  triggers_replace = sha256(local.cloud_init)
}

# The only interface is private. The gateway of the network gives the outbound path.
resource "ovh_cloud_instance" "this" {
  service_name = var.service_name
  region       = var.region
  name         = var.name
  flavor_id    = try(local.flavor_ids[0], null)
  image_id     = try(local.image_ids[0], null)
  # null gives the group default, [] would accept no inbound traffic at all.
  security_group_ids = var.security_groups_enabled ? [ovh_cloud_security_group.this[0].id] : null
  user_data          = base64encode(local.cloud_init)

  networks = [{
    network_id            = var.network_id
    subnet_id             = var.subnet_id
    auto_assign_public_ip = false
  }]

  lifecycle {
    replace_triggered_by = [terraform_data.cloud_init]
    ignore_changes       = [networks[0].auto_assign_public_ip]

    precondition {
      condition     = length(local.image_ids) > 0 && length(local.flavor_ids) > 0
      error_message = "Debian 12 or the flavor was not found in the region."
    }
  }
}
