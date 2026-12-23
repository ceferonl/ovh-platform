mock_provider "ovh" {
  mock_data "ovh_cloud_project" {
    defaults = {
      iam = {
        urn          = "urn:v1:eu:resource:publicCloudProject:demo"
        id           = "demo"
        display_name = "demo"
        tags         = {}
      }
    }
  }

  mock_resource "ovh_me_api_oauth2_client" {
    defaults = {
      identity = "urn:v1:eu:identity:credential:xx1-ovh/oauth2-netproef"
    }
  }
}

variables {
  service_name  = "demo"
  demo_vrack_id = "pn-1"
  dev_vrack_id  = "pn-2"
}

run "vrack_urns_follow_the_ids" {
  command = plan

  assert {
    condition     = ovh_iam_policy.dev_vrack.resources == toset(["urn:v1:eu:resource:vrack:pn-2"])
    error_message = "The dev policy must name only the dev vRack."
  }

  assert {
    condition     = ovh_iam_policy.demo_vrack.resources == toset(["urn:v1:eu:resource:vrack:pn-1"])
    error_message = "The demo policy must name only the demo vRack."
  }
}

run "same_vrack_is_rejected" {
  command = plan

  variables {
    dev_vrack_id = "pn-1"
  }

  expect_failures = [var.dev_vrack_id]
}
