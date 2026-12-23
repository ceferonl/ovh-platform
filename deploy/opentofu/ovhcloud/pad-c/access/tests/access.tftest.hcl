mock_provider "ovh" {
  mock_data "ovh_cloud_project" {
    defaults = {
      iam = {
        urn          = "urn:v1:eu:resource:publicCloudProject:project"
        id           = "project"
        display_name = "project"
        tags         = {}
      }
    }
  }

  mock_resource "ovh_okms" {
    defaults = {
      iam = {
        urn          = "urn:v1:eu:resource:okms:okms-id"
        id           = "okms-id"
        display_name = "okms"
        tags         = {}
      }
    }
  }
}

variables {
  service_name = "project"
  env          = "dev"
  vrack_id     = "pn-0000"
}

run "plan_reads_and_refreshes_only" {
  assert {
    condition = (
      ovh_iam_policy.plan.allow == toset([
        "publicCloudProject:apiovh:kube/kubeconfig/create",
        "publicCloudProject:apiovh:user/s3Credentials/secret/display",
      ])
      && ovh_iam_policy.plan.permissions_groups == toset(["urn:v1:eu:permissionsGroup:ovh:globalReadOnly"])
      && ovh_iam_policy.plan.resources == toset([
        "urn:v1:eu:resource:publicCloudProject:project",
        "urn:v1:eu:resource:vrack:pn-0000",
      ])
    )
    error_message = "The plan policy must hold read access plus the two refresh actions on the project and the vRack."
  }

  assert {
    condition = (
      ovh_iam_policy.apply.allow == toset([
        "publicCloudProject:apiovh:*",
        "vrack:apiovh:get",
        "vrack:apiovh:task/get",
        "vrack:apiovh:cloudProject/get",
        "vrack:apiovh:cloudProject/attach",
        "vrack:apiovh:cloudProject/detach",
      ])
      && ovh_iam_policy.apply.resources == ovh_iam_policy.plan.resources
    )
    error_message = "The apply policy must change only the project and attach it to or detach it from the vRack."
  }

  assert {
    condition     = output.vrack_id == "pn-0000" && ovh_me_api_oauth2_client.plan.flow == "CLIENT_CREDENTIALS"
    error_message = "The root must expose the vRack and use client credentials."
  }
}

run "okms_actions_are_scoped" {
  assert {
    condition = (
      ovh_okms.this.region == "eu-west-rbx"
      && ovh_okms.this.display_name == "srdp-hhs-dev"
      && ovh_iam_policy.okms_apply.resources == toset(["urn:v1:eu:resource:okms:okms-id"])
      && ovh_iam_policy.okms_apply.allow == toset(["okms:apiovh:secret/*", "okms:apiovh:resource/get"])
      && !contains(ovh_iam_policy.okms_apply.allow, "okms:apiovh:*")
    )
    error_message = "The apply account may manage secrets of its own OKMS only, never okms:apiovh:*."
  }

  assert {
    condition = (
      ovh_iam_policy.okms_plan.resources == toset(["urn:v1:eu:resource:okms:okms-id"])
      && ovh_iam_policy.okms_plan.allow == toset([
        "okms:apiovh:resource/get",
        "okms:apiovh:secret/get",
        "okms:apiovh:secret/version/getData",
      ])
      && ovh_iam_policy.okms_plan.identities == toset([ovh_me_api_oauth2_client.plan.identity])
    )
    error_message = "The plan account may only read its own OKMS and its secrets."
  }
}

run "no_state_user_without_bucket" {
  assert {
    condition     = length(ovh_cloud_project_user.plan_state) == 0 && output.plan_s3_access_key_id == null
    error_message = "Without state_bucket the plan account gets no S3 user."
  }
}

run "state_policy_locks_only_tflock" {
  variables {
    state_bucket = "srdp-hhs-tfstate-0a1b2c3d"
  }

  assert {
    condition = jsondecode(ovh_cloud_project_user_s3_policy.plan_state[0].policy).Statement == [
      {
        Sid      = "ReadState"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = ["arn:aws:s3:::srdp-hhs-tfstate-0a1b2c3d/pad-c/dev.tfstate"]
      },
      {
        Sid      = "FindBucket"
        Effect   = "Allow"
        Action   = ["s3:ListBucket", "s3:GetBucketLocation"]
        Resource = ["arn:aws:s3:::srdp-hhs-tfstate-0a1b2c3d"]
      },
      {
        Sid      = "HoldLock"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = ["arn:aws:s3:::srdp-hhs-tfstate-0a1b2c3d/pad-c/dev.tfstate.tflock"]
      },
    ]
    error_message = "The plan account may write only the lock object of its own state."
  }
}

run "env_must_be_known" {
  command = plan

  variables {
    env = "test"
  }

  expect_failures = [var.env]
}

run "vrack_id_must_be_a_vrack" {
  command = plan

  variables {
    vrack_id = "vrack-1"
  }

  expect_failures = [var.vrack_id]
}
