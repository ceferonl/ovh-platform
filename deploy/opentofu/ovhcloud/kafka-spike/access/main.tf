# The admin account has no read right on srdp-hhs-demo, so the URN follows the EU format
# instead of the ovh_cloud_project data source.
locals {
  urn_prefix       = "urn:v1:eu:"
  demo_project_urn = "${local.urn_prefix}resource:publicCloudProject:${var.service_name}"
}

resource "ovh_me_api_oauth2_client" "kafka_spike" {
  name        = "srdp-hhs-kafka-spike"
  description = "Temporary client of the managed Kafka spike #165"
  flow        = "CLIENT_CREDENTIALS"
}

resource "ovh_iam_policy" "demo_project" {
  name        = "srdp-hhs-kafka-spike-demo"
  description = "Managed Kafka spike #165: change the project srdp-hhs-demo"
  identities  = [ovh_me_api_oauth2_client.kafka_spike.identity]
  resources   = [local.demo_project_urn]
  allow       = ["publicCloudProject:apiovh:*"]
}
