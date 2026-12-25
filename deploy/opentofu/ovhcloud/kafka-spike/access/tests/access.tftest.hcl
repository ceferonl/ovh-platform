mock_provider "ovh" {
  mock_resource "ovh_me_api_oauth2_client" {
    defaults = {
      identity = "urn:v1:eu:identity:credential:xx1-ovh/oauth2-kafka-spike"
    }
  }
}

variables {
  service_name = "demo"
}

run "policy_is_demo_only" {
  command = plan

  assert {
    condition     = ovh_iam_policy.demo_project.resources == toset(["urn:v1:eu:resource:publicCloudProject:demo"])
    error_message = "The policy must name only the demo project."
  }

  assert {
    condition     = ovh_iam_policy.demo_project.allow == toset(["publicCloudProject:apiovh:*"])
    error_message = "The policy must allow only the project API."
  }

  assert {
    condition     = ovh_me_api_oauth2_client.kafka_spike.name == "platform-kafka-spike"
    error_message = "The client must carry the spike name."
  }
}
