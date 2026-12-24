resource "scaleway_vpc" "srdp" {
  name = "platform-lakehouse"
}

resource "scaleway_vpc_private_network" "srdp" {
  name   = "platform-lakehouse"
  vpc_id = scaleway_vpc.srdp.id
}

resource "scaleway_vpc_public_gateway_ip" "srdp" {
  zone = var.zone
}

resource "scaleway_vpc_public_gateway" "srdp" {
  name  = "platform-lakehouse"
  type  = "VPC-GW-S"
  zone  = var.zone
  ip_id = scaleway_vpc_public_gateway_ip.srdp.id
}

# The nodes have no public IP, so they reach the internet through this gateway.
resource "scaleway_vpc_gateway_network" "srdp" {
  gateway_id         = scaleway_vpc_public_gateway.srdp.id
  private_network_id = scaleway_vpc_private_network.srdp.id
  zone               = var.zone
  enable_masquerade  = true

  ipam_config {
    push_default_route = true
  }
}
