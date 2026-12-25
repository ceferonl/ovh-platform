resource "ovh_vrack_cloudproject" "this" {
  service_name = var.vrack_id
  project_id   = var.service_name
}

# The id of this resource is the OpenStack ID of the network.
resource "ovh_cloud_network_private_vrack" "this" {
  service_name = var.service_name
  region       = var.region
  name         = var.name
  vlan_id      = var.vlan_id

  depends_on = [ovh_vrack_cloudproject.this]
}

# This resource allows more than one subnet per network, because the
# integration cluster (#104) adds a second one.
# The gateway IP is the first host address. DHCP hands it to the nodes as default route.
resource "ovh_cloud_network_private_vrack_subnet" "this" {
  service_name = var.service_name
  region       = var.region
  network_id   = ovh_cloud_network_private_vrack.this.id
  name         = var.name
  cidr         = var.subnet_cidr
  dhcp_enabled = true
  gateway_ip   = cidrhost(var.subnet_cidr, 1)

  allocation_pools = var.allocation_pool == null ? null : [var.allocation_pool]
}

# NAT and one fixed outbound IP, because no node has a public IP.
resource "ovh_cloud_gateway" "this" {
  service_name = var.service_name
  region       = var.region
  name         = var.name
  subnet_ids   = [ovh_cloud_network_private_vrack_subnet.this.id]

  external_gateway = {
    enabled = true
    model   = "S"
  }
}
