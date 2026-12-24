# The cloud controller gives the Traefik Service this IP, through the annotation with LB_IP_ID.
resource "scaleway_lb_ip" "traefik" {
  zone = var.zone
}

locals {
  domain = "${replace(scaleway_lb_ip.traefik.ip_address, ".", "-")}.sslip.io"
}
