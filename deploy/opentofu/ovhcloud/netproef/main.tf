locals {
  name   = "platform-netproef"
  region = "RBX-A"

  # Address plan of #274: demo has its own subnet on the VLAN of dev.
  subnet_cidr = "10.10.16.0/20"
  gateway_ip  = "10.10.16.1"
  pool        = { start = "10.10.16.10", end = "10.10.16.60" }

  # Stage 3: a port of the demo gateway in the subnet of dev, which uses 10.10.0.1 as gateway and hands out 10.10.0.2-10.10.15.254.
  link_cidr       = "10.10.0.0/20"
  link_gateway_ip = "10.10.15.1"
  link_pool       = { start = "10.10.15.10", end = "10.10.15.60" }

  probe_user_data = templatefile("${path.module}/cloud-init.yaml.tftpl", {
    postgres_ip    = var.postgres_ip
    postgres_port  = var.postgres_port
    target_node_ip = var.target_node_ip
    node_port      = local.traefik_node_port
    traefik_host   = var.traefik_host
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
  dhcp_enabled     = true
  allocation_pools = [local.pool]
}

# The IPAM of dev does not know this port or this pool, so dev can hand out the same addresses while stage 3 stands.
resource "ovh_cloud_network_private_vrack_subnet" "link" {
  count = var.stage >= 3 ? 1 : 0

  service_name     = var.service_name
  region           = local.region
  network_id       = ovh_cloud_network_private_vrack.netproef.id
  name             = "${local.name}-link"
  cidr             = local.link_cidr
  gateway_ip       = local.link_gateway_ip
  dhcp_enabled     = false
  allocation_pools = [local.link_pool]
}

resource "ovh_cloud_gateway" "netproef" {
  count = var.stage >= 1 ? 1 : 0

  service_name = var.service_name
  region       = local.region
  name         = local.name
  subnet_ids   = concat([ovh_cloud_network_private_vrack_subnet.netproef.id], ovh_cloud_network_private_vrack_subnet.link[*].id)

  external_gateway = {
    enabled = true
    model   = "S"
  }
}

data "ovh_cloud_instance_flavors" "region" {
  count = var.stage >= 2 ? 1 : 0

  service_name = var.service_name
  region       = local.region
}

data "ovh_cloud_instance_images" "region" {
  count = var.stage >= 2 ? 1 : 0

  service_name = var.service_name
  region       = local.region
}

resource "ovh_cloud_instance" "probe" {
  count = var.stage >= 2 ? 1 : 0

  service_name = var.service_name
  region       = local.region
  name         = "${local.name}-probe"
  flavor_id    = one([for f in data.ovh_cloud_instance_flavors.region[0].flavors : f.id if f.name == local.flavor_name])
  image_id     = one([for i in data.ovh_cloud_instance_images.region[0].images : i.id if i.name == local.image_name])

  user_data = base64encode(local.probe_user_data)

  # One private interface with an address from DHCP, and no public interface.
  networks = [
    {
      network_id = ovh_cloud_network_private_vrack.netproef.id
      subnet_id  = ovh_cloud_network_private_vrack_subnet.netproef.id
    },
  ]
}

# Reads the serial console of the probe, which writes the NETPROEF lines.
resource "ovh_cloud_project_user" "console" {
  count = var.stage >= 2 ? 1 : 0

  service_name = var.service_name
  description  = "${local.name} console reader"
  role_names   = ["compute_operator"]
}
