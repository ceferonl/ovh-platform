# SPDX-License-Identifier: MPL-2.0
data "ovh_cloud_instance_flavors" "vm" {
  count = var.fallback_vm ? 1 : 0

  service_name = var.service_name
  region       = local.vm_region
}

data "ovh_cloud_instance_images" "vm" {
  count = var.fallback_vm ? 1 : 0

  service_name = var.service_name
  region       = local.vm_region
}

resource "random_password" "vm_pg" {
  count = var.fallback_vm ? 1 : 0

  length  = 32
  special = false
}

resource "ovh_cloud_instance" "vm" {
  count = var.fallback_vm ? 1 : 0

  service_name = var.service_name
  region       = local.vm_region
  name         = "${local.prefix}-vm"
  flavor_id    = one([for f in data.ovh_cloud_instance_flavors.vm[0].flavors : f.id if f.name == "d2-2"])
  image_id     = one([for i in data.ovh_cloud_instance_images.vm[0].images : i.id if i.name == "Ubuntu 24.04"])

  user_data = base64encode(templatefile("${path.module}/vm-init.yaml.tftpl", {
    client_ip      = split("/", var.client_cidr)[0]
    connect_egress = local.connect_egress
    pg_password    = random_password.vm_pg[0].result
    source_sql     = file("${path.module}/../../../../docs/research/2026-12-23-managed-kafka-ovhcloud/source.sql")
  }))

  networks = [{ auto_assign_public_ip = true }]
}
