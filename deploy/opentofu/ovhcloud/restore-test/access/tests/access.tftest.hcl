mock_provider "ovh" {
  mock_resource "ovh_me_api_oauth2_client" {
    defaults = {
      identity = "urn:v1:eu:identity:credential:xx1-ovh/oauth2-restore-test"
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
    condition     = length(ovh_iam_policy.demo_project.allow) == 46
    error_message = "The policy must allow the 46 actions that ADR 0023 records."
  }

  assert {
    condition = alltrue([
      for a in ["get", "edit"] : contains(ovh_iam_policy.demo_project.allow, "publicCloudProject:apiovh:storage/object/bucket/lifecycle/${a}")
    ])
    error_message = "The policy must allow the lifecycle of a bucket."
  }

  assert {
    condition     = alltrue([for a in ovh_iam_policy.demo_project.allow : !strcontains(a, "*")])
    error_message = "The policy must not hold a wildcard."
  }

  assert {
    condition     = alltrue([for a in ovh_iam_policy.demo_project.allow : !strcontains(lower(a), "vrack") && !startswith(a, "dnsZone:")])
    error_message = "The policy must not allow a vRack or DNS zone action."
  }

  assert {
    condition     = ovh_me_api_oauth2_client.restore_test.name == "srdp-hhs-restore-test"
    error_message = "The client must carry the restore test name."
  }
}
