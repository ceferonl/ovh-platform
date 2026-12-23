locals {
  urn_prefix     = regex("^urn:v1:[a-z]+:", data.ovh_cloud_project.demo.iam.urn)
  demo_vrack_urn = "${local.urn_prefix}resource:vrack:${var.demo_vrack_id}"
  dev_vrack_urn  = "${local.urn_prefix}resource:vrack:${var.dev_vrack_id}"
}

data "ovh_cloud_project" "demo" {
  service_name = var.service_name
}

resource "ovh_me_api_oauth2_client" "netproef" {
  name        = "srdp-hhs-netproef"
  description = "Temporary client of the network trial #265"
  flow        = "CLIENT_CREDENTIALS"
}

# Each action prefix matches only its own resource type.
resource "ovh_iam_policy" "demo_project" {
  name        = "srdp-hhs-netproef-demo"
  description = "Network trial #265: change the project srdp-hhs-demo"
  identities  = [ovh_me_api_oauth2_client.netproef.identity]
  resources   = [data.ovh_cloud_project.demo.iam.urn]
  allow       = ["publicCloudProject:apiovh:*"]
}

resource "ovh_iam_policy" "demo_vrack" {
  name        = "srdp-hhs-netproef-vrack-demo"
  description = "Network trial #265: move srdp-hhs-demo out of its own vRack and back"
  identities  = [ovh_me_api_oauth2_client.netproef.identity]
  resources   = [local.demo_vrack_urn]
  allow = [
    "vrack:apiovh:get",
    "vrack:apiovh:task/get",
    "vrack:apiovh:cloudProject/get",
    "vrack:apiovh:cloudProject/attach",
    "vrack:apiovh:cloudProject/detach",
  ]
}

# No detach on the vRack of dev, so this client can never take dev off its network.
resource "ovh_iam_policy" "dev_vrack" {
  name        = "srdp-hhs-netproef-vrack-dev"
  description = "Network trial #265: attach srdp-hhs-demo to the vRack of dev"
  identities  = [ovh_me_api_oauth2_client.netproef.identity]
  resources   = [local.dev_vrack_urn]
  allow = [
    "vrack:apiovh:get",
    "vrack:apiovh:task/get",
    "vrack:apiovh:cloudProject/get",
    "vrack:apiovh:cloudProject/attach",
  ]
}
