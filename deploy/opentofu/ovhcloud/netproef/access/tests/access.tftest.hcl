mock_provider "ovh" {
  mock_resource "ovh_me_api_oauth2_client" {
    defaults = {
      identity = "urn:v1:eu:identity:credential:xx1-ovh/oauth2-netproef"
    }
  }
}

variables {
  service_name = "demo"
}

run "client_gets_only_demo_project" {
  # apply on the mock provider, because the client identity is unknown in a plan.
  command = apply

  assert {
    condition     = ovh_iam_policy.demo_project.resources == toset(["urn:v1:eu:resource:publicCloudProject:demo"])
    error_message = "The project policy must name only the demo project."
  }

  assert {
    condition     = ovh_iam_policy.demo_project.allow == toset(["publicCloudProject:apiovh:*"]) && ovh_iam_policy.demo_project.identities == toset(["urn:v1:eu:identity:credential:xx1-ovh/oauth2-netproef"])
    error_message = "The policy must grant only project actions to the trial client."
  }
}
