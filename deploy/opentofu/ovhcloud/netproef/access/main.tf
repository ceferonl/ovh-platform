# The admin account has no read right on srdp-hhs-demo, so the URNs follow the EU format
# instead of the ovh_cloud_project data source.
locals {
  urn_prefix       = "urn:v1:eu:"
  demo_project_urn = "${local.urn_prefix}resource:publicCloudProject:${var.service_name}"
  demo_vrack_urn   = "${local.urn_prefix}resource:vrack:${var.demo_vrack_id}"
  dev_vrack_urn    = "${local.urn_prefix}resource:vrack:${var.dev_vrack_id}"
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
  resources   = [local.demo_project_urn]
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

# Only for the rollback after a failed trial, and only after a separate approval:
# detach srdp-hhs-demo from the vRack of dev.
resource "ovh_iam_policy" "dev_vrack_rollback" {
  count = var.rollback ? 1 : 0

  name        = "srdp-hhs-netproef-vrack-dev-rollback"
  description = "Network trial #265: detach srdp-hhs-demo from the vRack of dev after a failed trial"
  identities  = [ovh_me_api_oauth2_client.netproef.identity]
  resources   = [local.dev_vrack_urn]
  allow       = ["vrack:apiovh:cloudProject/detach"]
}
