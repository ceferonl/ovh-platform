# SPDX-License-Identifier: MPL-2.0
locals {
  prefix = "srdp-hhs-kafka-profile-spike"
}

# Public nodes and no private network, because the project gateway is already in use.
resource "ovh_cloud_project_kube" "spike" {
  service_name = var.service_name
  region       = var.region
  name         = "${local.prefix}-cluster"
  version      = var.kube_version
  plan         = "standard"
}

resource "ovh_cloud_project_kube_nodepool" "spike" {
  service_name  = var.service_name
  kube_id       = ovh_cloud_project_kube.spike.id
  name          = "${local.prefix}-pool"
  flavor_name   = "b3-8"
  desired_nodes = 3
  min_nodes     = 3
  max_nodes     = 3
  autoscale     = false
}

resource "ovh_cloud_project_kube_iprestrictions" "spike" {
  service_name = var.service_name
  kube_id      = ovh_cloud_project_kube.spike.id
  ips          = [var.client_cidr]
}
