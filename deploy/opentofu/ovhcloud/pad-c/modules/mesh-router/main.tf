locals {
  # Static tarball from pkgs.tailscale.com, pinned by version and sha256.
  tailscale_version = "1.106.6"
  tailscale_sha256  = "c5913f5e0ffe507759df6bdc318c6668b808dd798dd48ccdb085403c3b702eb7"

  cloud_init = templatefile("${path.module}/templates/cloud-init.yaml.tftpl", {
    tailscale_version = local.tailscale_version
    tailscale_sha256  = local.tailscale_sha256
    login_server      = var.login_server
    auth_key          = var.auth_key
    routes            = join(",", var.routes)
    hostname          = var.name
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
resource "ovh_cloud_security_group" "this" {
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

# The only interface is private. The gateway of the network gives the outbound path.
resource "ovh_cloud_instance" "this" {
  service_name       = var.service_name
  region             = var.region
  name               = var.name
  flavor_id          = try(local.flavor_ids[0], null)
  image_id           = try(local.image_ids[0], null)
  security_group_ids = [ovh_cloud_security_group.this.id]
  user_data          = base64encode(local.cloud_init)

  networks = [{
    network_id            = var.network_id
    subnet_id             = var.subnet_id
    auto_assign_public_ip = false
  }]

  lifecycle {
    precondition {
      condition     = length(local.image_ids) > 0 && length(local.flavor_ids) > 0
      error_message = "Debian 12 or the flavor was not found in the region."
    }
  }
}
