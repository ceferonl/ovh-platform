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
      id            = "okms-0000"
      rest_endpoint = "https://eu-west-rbx.okms.ovh.net"
      iam = {
        urn          = "urn:v1:eu:resource:okms:okms-0000"
        id           = "okms-0000"
        display_name = "okms"
        tags         = {}
      }
    }
  }

  mock_resource "ovh_me_identity_user" {
    defaults = {
      urn = "urn:v1:eu:identity:user:xx1-ovh/platform-dev-eso"
    }
  }

  mock_data "ovh_me" {
    defaults = {
      email          = "admin@example.invalid"
      ovh_subsidiary = "IE"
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

run "eso_reads_only" {
  assert {
    condition = (
      ovh_iam_policy.eso_read.allow == toset([
        "okms:apikms:secret/get",
        "okms:apikms:secret/version/getData",
      ])
      && ovh_iam_policy.eso_read.resources == toset(["urn:v1:eu:resource:okms:okms-0000"])
      && ovh_iam_policy.eso_read.identities == toset(["urn:v1:eu:identity:user:xx1-ovh/platform-dev-eso"])
    )
    error_message = "The ESO user may only read secrets of the OKMS domain."
  }
}

run "okms_orders_on_account_subsidiary" {
  assert {
    condition     = ovh_okms.this.ovh_subsidiary == "IE"
    error_message = "The OKMS domain must be ordered on the subsidiary of the account."
  }
}

run "eso_user_has_no_group_role" {
  assert {
    condition = (
      ovh_me_identity_group.eso.role == "NONE"
      && ovh_me_identity_user.eso.group == ovh_me_identity_group.eso.name
      && ovh_me_identity_user.eso.group == "platform-dev-eso"
    )
    error_message = "The ESO user must sit in its own group with role NONE, not in DEFAULT."
  }
}

run "apply_writes_only_secrets" {
  assert {
    condition = (
      [for action in ovh_iam_policy.apply_secrets.allow : action if strcontains(action, "delete")] == ["okms:apiovh:secret/delete"]
      && length(ovh_iam_policy.apply_secrets.allow) == 12
      && !anytrue([for action in ovh_iam_policy.apply_secrets.allow : strcontains(action, "*")])
      && ovh_iam_policy.apply_secrets.resources == toset(["urn:v1:eu:resource:okms:okms-0000"])
    )
    error_message = "The apply secrets policy must hold no wildcard action, only the secret delete action of the OVHcloud API, and cover only the OKMS domain."
  }
}

run "only_dev_deletes_secrets" {
  variables {
    env = "stage"
  }

  assert {
    condition = (
      !anytrue([for action in ovh_iam_policy.apply_secrets.allow : strcontains(action, "delete")])
      && length(ovh_iam_policy.apply_secrets.allow) == 11
    )
    error_message = "Only dev has a Kafka root, so in another environment the apply account must not delete a secret, and keeps its other actions."
  }
}

run "plan_reads_okms_secrets_only" {
  assert {
    condition = (
      ovh_iam_policy.okms_plan.allow == toset([
        "okms:apikms:secret/get",
        "okms:apikms:secret/version/getData",
        "okms:apiovh:secret/get",
        "okms:apiovh:secret/version/getData",
      ])
      && ovh_iam_policy.okms_plan.resources == toset(["urn:v1:eu:resource:okms:okms-0000"])
      && ovh_iam_policy.okms_plan.identities == toset([ovh_me_api_oauth2_client.plan.identity])
    )
    error_message = "The plan account may only read the secrets of its own OKMS domain."
  }

  assert {
    condition = alltrue([for action in [
      "okms:apikms:secret/get",
      "okms:apikms:secret/create",
      "okms:apikms:secret/version/getData",
      "okms:apikms:secret/version/create",
      "okms:apikms:secret/updateMetadata",
      "okms:apiovh:secret/get",
      "okms:apiovh:secret/create",
      "okms:apiovh:secret/edit",
      "okms:apiovh:secret/version/getData",
      "okms:apiovh:secret/version/create",
      "okms:apiovh:secret/updateMetadata",
    ] : contains(ovh_iam_policy.apply_secrets.allow, action)])
    error_message = "The apply account must be able to create and version mesh/routes, also through the OVHcloud API that ovh_okms_secret calls."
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
    state_bucket = "platform-tfstate-0a1b2c3d"
  }

  assert {
    condition = jsondecode(ovh_cloud_project_user_s3_policy.plan_state[0].policy).Statement == [
      {
        Sid    = "ReadState"
        Effect = "Allow"
        Action = ["s3:GetObject"]
        Resource = [
          "arn:aws:s3:::platform-tfstate-0a1b2c3d/lakehouse/dev.tfstate",
          "arn:aws:s3:::platform-tfstate-0a1b2c3d/integration/dev.tfstate",
          "arn:aws:s3:::platform-tfstate-0a1b2c3d/integration/dev-kafka.tfstate",
        ]
      },
      {
        Sid      = "FindBucket"
        Effect   = "Allow"
        Action   = ["s3:ListBucket", "s3:GetBucketLocation"]
        Resource = ["arn:aws:s3:::platform-tfstate-0a1b2c3d"]
      },
      {
        Sid    = "HoldLock"
        Effect = "Allow"
        Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = [
          "arn:aws:s3:::platform-tfstate-0a1b2c3d/lakehouse/dev.tfstate.tflock",
          "arn:aws:s3:::platform-tfstate-0a1b2c3d/integration/dev.tfstate.tflock",
          "arn:aws:s3:::platform-tfstate-0a1b2c3d/integration/dev-kafka.tfstate.tflock",
        ]
      },
    ]
    error_message = "The plan account may write only the lock object of its own state."
  }
}

run "demo_policies_for_dev" {
  variables {
    integration_service_name = "demo-project"
  }

  assert {
    condition = (
      ovh_iam_policy.apply_integration[0].resources == toset(["urn:v1:eu:resource:publicCloudProject:demo-project"])
      && ovh_iam_policy.apply_integration[0].identities == toset([ovh_me_api_oauth2_client.apply.identity])
      && ovh_iam_policy.apply_integration[0].allow == toset([
        "publicCloudProject:apiovh:network/create",
        "publicCloudProject:apiovh:network/get",
        "publicCloudProject:apiovh:network/edit",
        "publicCloudProject:apiovh:network/delete",
        "publicCloudProject:apiovh:network/subnet/create",
        "publicCloudProject:apiovh:network/subnet/get",
        "publicCloudProject:apiovh:network/subnet/edit",
        "publicCloudProject:apiovh:network/subnet/delete",
        "publicCloudProject:apiovh:gateway/create",
        "publicCloudProject:apiovh:gateway/get",
        "publicCloudProject:apiovh:gateway/edit",
        "publicCloudProject:apiovh:gateway/delete",
        "publicCloudProject:apiovh:kube/create",
        "publicCloudProject:apiovh:kube/get",
        "publicCloudProject:apiovh:kube/edit",
        "publicCloudProject:apiovh:kube/delete",
        "publicCloudProject:apiovh:kube/kubeconfig/create",
        "publicCloudProject:apiovh:kube/update",
        "publicCloudProject:apiovh:kube/customization/edit",
        "publicCloudProject:apiovh:kube/updateLoadBalancersSubnetId",
        "publicCloudProject:apiovh:kube/nodepool/create",
        "publicCloudProject:apiovh:kube/nodepool/get",
        "publicCloudProject:apiovh:kube/nodepool/edit",
        "publicCloudProject:apiovh:kube/nodepool/delete",
        "publicCloudProject:apiovh:kube/ipRestrictions/get",
        "publicCloudProject:apiovh:kube/ipRestrictions/edit",
        "publicCloudProject:apiovh:database/kafka/create",
        "publicCloudProject:apiovh:database/kafka/get",
        "publicCloudProject:apiovh:database/kafka/node/get",
        "publicCloudProject:apiovh:database/kafka/advancedConfiguration/get",
        "publicCloudProject:apiovh:database/kafka/advancedConfiguration/edit",
        "publicCloudProject:apiovh:database/kafka/edit",
        "publicCloudProject:apiovh:database/kafka/delete",
        "publicCloudProject:apiovh:database/availability/get",
        "publicCloudProject:apiovh:database/kafka/user/create",
        "publicCloudProject:apiovh:database/kafka/user/get",
        "publicCloudProject:apiovh:database/kafka/user/credentials/reset",
        "publicCloudProject:apiovh:database/kafka/user/delete",
        "publicCloudProject:apiovh:database/kafka/topic/create",
        "publicCloudProject:apiovh:database/kafka/topic/get",
        "publicCloudProject:apiovh:database/kafka/topic/update",
        "publicCloudProject:apiovh:database/kafka/topic/delete",
        "publicCloudProject:apiovh:database/kafka/topicAcl/create",
        "publicCloudProject:apiovh:database/kafka/topicAcl/get",
        "publicCloudProject:apiovh:database/kafka/topicAcl/delete",
        "publicCloudProject:apiovh:database/kafka/user/access/get",
        "publicCloudProject:apiovh:database/kafka/certificates/get",
      ])
      && ovh_iam_policy.apply_integration[0].permissions_groups == null
    )
    error_message = "The apply account may only change the network, gateway and integration cluster in platform-demo."
  }

  assert {
    condition = (
      !contains(ovh_iam_policy.apply_integration[0].allow, "publicCloudProject:apiovh:*")
      && !anytrue([for action in ovh_iam_policy.apply_integration[0].allow : startswith(action, "vrack:")])
    )
    error_message = "The apply policy in platform-demo must hold no project wildcard and no vRack action."
  }

  assert {
    condition = (
      ovh_iam_policy.plan_integration[0].resources == toset(["urn:v1:eu:resource:publicCloudProject:demo-project"])
      && ovh_iam_policy.plan_integration[0].identities == toset([ovh_me_api_oauth2_client.plan.identity])
      && ovh_iam_policy.plan_integration[0].permissions_groups == toset(["urn:v1:eu:permissionsGroup:ovh:globalReadOnly"])
      && ovh_iam_policy.plan_integration[0].allow == toset([
        "publicCloudProject:apiovh:kube/kubeconfig/create",
        "publicCloudProject:apiovh:database/kafka/user/access/get",
        "publicCloudProject:apiovh:database/kafka/certificates/get",
      ])
    )
    error_message = "The plan account may only read platform-demo and fetch the kubeconfig and read the Kafka user access and certificates of the integration cluster."
  }

  assert {
    condition = (
      !contains(ovh_iam_policy.plan.resources, "urn:v1:eu:resource:publicCloudProject:demo-project")
      && !contains(ovh_iam_policy.apply.resources, "urn:v1:eu:resource:publicCloudProject:demo-project")
    )
    error_message = "The policies of the dev project must not cover platform-demo."
  }
}

run "no_demo_policy_without_project" {
  variables {
    env = "stage"
  }

  assert {
    condition     = length(ovh_iam_policy.apply_integration) == 0 && length(ovh_iam_policy.plan_integration) == 0
    error_message = "Without integration_service_name the root makes no policy for a second project."
  }
}

run "ops_lb_policy_lists_actions" {
  variables {
    integration_service_name = "demo-project"
    ops_lb_access            = true
  }

  assert {
    condition = (
      ovh_iam_policy.apply_ops_lb[0].name == "platform-dev-apply-ops-lb"
      && ovh_iam_policy.apply_ops_lb[0].resources == toset(["urn:v1:eu:resource:publicCloudProject:demo-project"])
      && ovh_iam_policy.apply_ops_lb[0].identities == toset([ovh_me_api_oauth2_client.apply.identity])
      && ovh_iam_policy.apply_ops_lb[0].allow == toset([
        "publicCloudProject:apiovh:loadbalancer/create",
        "publicCloudProject:apiovh:loadbalancer/get",
        "publicCloudProject:apiovh:loadbalancer/edit",
        "publicCloudProject:apiovh:loadbalancer/delete",
        "publicCloudProject:apiovh:loadbalancer/listener/create",
        "publicCloudProject:apiovh:loadbalancer/listener/get",
        "publicCloudProject:apiovh:loadbalancer/listener/edit",
        "publicCloudProject:apiovh:loadbalancer/listener/delete",
        "publicCloudProject:apiovh:loadbalancer/pool/create",
        "publicCloudProject:apiovh:loadbalancer/pool/get",
        "publicCloudProject:apiovh:loadbalancer/pool/edit",
        "publicCloudProject:apiovh:loadbalancer/pool/delete",
        "publicCloudProject:apiovh:loadbalancer/pool/member/create",
        "publicCloudProject:apiovh:loadbalancer/pool/member/get",
        "publicCloudProject:apiovh:loadbalancer/pool/member/edit",
        "publicCloudProject:apiovh:loadbalancer/pool/member/delete",
      ])
      && ovh_iam_policy.apply_ops_lb[0].permissions_groups == null
    )
    error_message = "The ops LB policy may only manage load balancers, listeners, pools and members in platform-demo, for the apply account."
  }
}

run "ops_lb_policy_has_no_wildcard" {
  variables {
    integration_service_name = "demo-project"
    ops_lb_access            = true
  }

  assert {
    condition = (
      !anytrue([for action in ovh_iam_policy.apply_ops_lb[0].allow : strcontains(action, "*")])
      && !anytrue([for action in ovh_iam_policy.apply_ops_lb[0].allow : startswith(action, "vrack:")])
    )
    error_message = "The ops LB policy must hold no wildcard and no vRack action."
  }
}

run "no_ops_lb_policy_by_default" {
  variables {
    integration_service_name = "demo-project"
  }

  assert {
    condition = (
      length(ovh_iam_policy.apply_ops_lb) == 0
      && length(ovh_iam_policy.plan_integration) == 1
      && length(ovh_iam_policy.apply_integration) == 1
    )
    error_message = "Without ops_lb_access the root makes no ops LB policy and keeps the integration policies."
  }
}

run "ops_lb_access_needs_demo_project" {
  command = plan

  variables {
    ops_lb_access = true
  }

  expect_failures = [var.ops_lb_access]
}

run "demo_project_only_for_dev" {
  command = plan

  variables {
    env                      = "prod"
    integration_service_name = "x"
  }

  expect_failures = [var.integration_service_name]
}

run "demo_project_not_empty" {
  command = plan

  variables {
    integration_service_name = ""
  }

  expect_failures = [var.integration_service_name]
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
