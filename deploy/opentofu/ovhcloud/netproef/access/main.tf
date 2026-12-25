# The admin account has no read right on platform-demo, so the URNs follow the EU format
# instead of the ovh_cloud_project data source.
locals {
  urn_prefix       = "urn:v1:eu:"
  demo_project_urn = "${local.urn_prefix}resource:publicCloudProject:${var.service_name}"
}

resource "ovh_me_api_oauth2_client" "netproef" {
  name        = "platform-netproef"
  description = "Temporary client of the network trial #274"
  flow        = "CLIENT_CREDENTIALS"
}

# The action prefix matches only its own resource type.
resource "ovh_iam_policy" "demo_project" {
  name        = "platform-netproef-demo"
  description = "Network trial #274: change the project platform-demo"
  identities  = [ovh_me_api_oauth2_client.netproef.identity]
  resources   = [local.demo_project_urn]
  allow       = ["publicCloudProject:apiovh:*"]
}
