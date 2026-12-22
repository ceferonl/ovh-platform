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

  mock_data "ovh_me" {
    defaults = {
      ovh_subsidiary = "NL"
    }
  }

  mock_data "ovh_order_cart_product_plan" {
    defaults = {
      selected_price = [{
        capacities       = ["renew"]
        description      = "vRack"
        duration         = "P1M"
        interval         = 1
        maximum_quantity = 1
        maximum_repeat   = 1
        minimum_quantity = 1
        minimum_repeat   = 1
        price            = []
        price_in_ucents  = 0
        pricing_mode     = "default"
        pricing_type     = "rental"
      }]
    }
  }

  mock_resource "ovh_vrack" {
    defaults = {
      urn          = "urn:v1:eu:resource:vrack:pn-0000"
      service_name = "pn-0000"
    }
  }
}

variables {
  service_name = "project"
  env          = "dev"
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
