mock_provider "ovh" {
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

run "rollback_is_off_by_default" {
  command = plan

  assert {
    condition     = length(ovh_iam_policy.dev_vrack_rollback) == 0
    error_message = "The rollback policy must not exist by default."
  }

  assert {
    condition     = ovh_iam_policy.demo_project.resources == toset(["urn:v1:eu:resource:publicCloudProject:demo"])
    error_message = "The project policy must name only the demo project."
  }
}

run "rollback_adds_detach_only" {
  command = plan

  variables {
    rollback = true
  }

  assert {
    condition     = ovh_iam_policy.dev_vrack_rollback[0].allow == toset(["vrack:apiovh:cloudProject/detach"]) && ovh_iam_policy.dev_vrack_rollback[0].resources == toset(["urn:v1:eu:resource:vrack:pn-2"])
    error_message = "The rollback policy adds only detach on the dev vRack."
  }
}
