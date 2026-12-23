locals {
  name   = "srdp-hhs-netproef"
  region = "RBX-A"

  # Address plan of #265: dev uses 10.10.0.1 as gateway and hands out 10.10.0.2-10.10.15.254.
  subnet_cidr = "10.10.0.0/20"
  gateway_ip  = "10.10.15.1"
  pool        = { start = "10.10.15.10", end = "10.10.15.60" }
  vm_ip       = "10.10.15.10"
  lb_vip      = "10.10.15.20"
  # Host numbers 3841 and 3851-3900 of the /20 are 10.10.15.1 and 10.10.15.11-10.10.15.60.
  arp_targets = concat([local.gateway_ip], [for n in range(3851, 3901) : cidrhost(local.subnet_cidr, n)])

  probe_user_data = templatefile("${path.module}/cloud-init.yaml.tftpl", {
    postgres_ip    = var.postgres_ip
    postgres_port  = var.postgres_port
    target_node_ip = var.target_node_ip
    node_port      = local.traefik_node_port
    traefik_host   = var.traefik_host
    lb_vip         = local.lb_vip
    vm_ip          = local.vm_ip
    arp_targets    = join(" ", local.arp_targets)
  })

  traefik_node_port = 30080
  flavor_name       = "d2-2"
  image_name        = "Ubuntu 24.04"
}

resource "ovh_cloud_network_private_vrack" "netproef" {
  service_name = var.service_name
  region       = local.region
  name         = local.name
  vlan_id      = 10
}

resource "ovh_cloud_network_private_vrack_subnet" "netproef" {
  service_name     = var.service_name
  region           = local.region
  network_id       = ovh_cloud_network_private_vrack.netproef.id
  name             = local.name
  cidr             = local.subnet_cidr
  gateway_ip       = local.gateway_ip
  dhcp_enabled     = var.stage >= 4
  allocation_pools = [local.pool]
}

data "ovh_cloud_instance_flavors" "region" {
  count = var.stage >= 1 ? 1 : 0

  service_name = var.service_name
  region       = local.region
}

data "ovh_cloud_instance_images" "region" {
  count = var.stage >= 1 ? 1 : 0

  service_name = var.service_name
  region       = local.region
}

resource "ovh_cloud_instance" "probe" {
  count = var.stage >= 1 ? 1 : 0

  service_name = var.service_name
  region       = local.region
  name         = "${local.name}-probe"
  flavor_id    = one([for f in data.ovh_cloud_instance_flavors.region[0].flavors : f.id if f.name == local.flavor_name])
  image_id     = one([for i in data.ovh_cloud_instance_images.region[0].images : i.id if i.name == local.image_name])

  user_data = base64encode(local.probe_user_data)

  # One private interface with a pinned address, and no public interface.
  networks = [
    {
      network_id = ovh_cloud_network_private_vrack.netproef.id
      subnet_id  = ovh_cloud_network_private_vrack_subnet.netproef.id
      ip         = local.vm_ip
    },
  ]
}

# Reads the serial console of the probe, which writes the NETPROEF lines.
resource "ovh_cloud_project_user" "console" {
  count = var.stage >= 1 ? 1 : 0

  service_name = var.service_name
  description  = "${local.name} console reader"
  role_names   = ["compute_operator"]
}

resource "ovh_cloud_loadbalancer" "netproef" {
  count = var.stage >= 2 ? 1 : 0

  service_name = var.service_name
  region       = local.region
  name         = local.name
  flavor_name  = "SMALL"

  network = {
    id        = ovh_cloud_network_private_vrack.netproef.id
    subnet_id = ovh_cloud_network_private_vrack_subnet.netproef.id
    ip        = local.lb_vip
  }
}

resource "ovh_cloud_loadbalancer_pool" "traefik" {
  count = var.stage >= 2 ? 1 : 0

  service_name    = var.service_name
  loadbalancer_id = ovh_cloud_loadbalancer.netproef[0].id
  name            = "traefik"
  protocol        = "HTTP"
  algorithm       = "ROUND_ROBIN"
}

resource "ovh_cloud_loadbalancer_listener" "http" {
  count = var.stage >= 2 ? 1 : 0

  service_name    = var.service_name
  loadbalancer_id = ovh_cloud_loadbalancer.netproef[0].id
  name            = "http"
  protocol        = "HTTP"
  protocol_port   = 80
  default_pool_id = ovh_cloud_loadbalancer_pool.traefik[0].id
}

resource "ovh_cloud_loadbalancer_pool_member" "dev_node" {
  count = var.stage >= 2 ? 1 : 0

  service_name    = var.service_name
  loadbalancer_id = ovh_cloud_loadbalancer.netproef[0].id
  pool_id         = ovh_cloud_loadbalancer_pool.traefik[0].id
  name            = "dev-node"
  address         = var.target_node_ip
  protocol_port   = local.traefik_node_port
  subnet_id       = ovh_cloud_network_private_vrack_subnet.netproef.id
}

resource "ovh_cloud_gateway" "netproef" {
  count = var.stage >= 3 ? 1 : 0

  service_name = var.service_name
  region       = local.region
  name         = local.name
  subnet_ids   = [ovh_cloud_network_private_vrack_subnet.netproef.id]

  external_gateway = {
    enabled = true
    model   = "S"
  }
}
