# The admin account has no read right on srdp-hhs-demo, so the URNs follow the EU format
# instead of the ovh_cloud_project data source.
locals {
  urn_prefix       = "urn:v1:eu:"
  demo_project_urn = "${local.urn_prefix}resource:publicCloudProject:${var.service_name}"
}

resource "ovh_me_api_oauth2_client" "netproef" {
  name        = "srdp-hhs-netproef"
  description = "Temporary client of the network trial #274"
  flow        = "CLIENT_CREDENTIALS"
}

# The action prefix matches only its own resource type.
resource "ovh_iam_policy" "demo_project" {
  name        = "srdp-hhs-netproef-demo"
  description = "Network trial #274: change the project srdp-hhs-demo"
  identities  = [ovh_me_api_oauth2_client.netproef.identity]
  resources   = [local.demo_project_urn]
  allow       = ["publicCloudProject:apiovh:*"]
}
