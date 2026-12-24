locals {
  name           = "srdp-hhs-${var.env}"
  project_urn    = data.ovh_cloud_project.this.iam.urn
  vrack_urn      = "${regex("^urn:v1:[a-z]+:", local.project_urn)}resource:vrack:${var.vrack_id}"
  state_key      = "pad-c/${var.env}.tfstate"
  padd_state_key = "pad-d/${var.env}.tfstate"

  plan_refresh_actions = [
    "publicCloudProject:apiovh:kube/kubeconfig/create",
    "publicCloudProject:apiovh:user/s3Credentials/secret/display",
  ]
  vrack_apply_actions = [
    "vrack:apiovh:get",
    "vrack:apiovh:task/get",
    "vrack:apiovh:cloudProject/get",
    "vrack:apiovh:cloudProject/attach",
    "vrack:apiovh:cloudProject/detach",
  ]

  integration_project_urn = var.integration_service_name == null ? null : "${regex("^urn:v1:[a-z]+:", local.project_urn)}resource:publicCloudProject:${var.integration_service_name}"
  # The API paths that ovh/ovh v2.27.0 calls for the resources of pad-d/envs/dev in srdp-hhs-demo.
  # The action per path is the iamActions entry of the OVHcloud API schemas /1.0/cloud.json and /v2/publicCloud.json.
  integration_apply_actions = [
    # ovh_cloud_network_private_vrack, ovh/resource_cloud_network_private_vrack.go:
    # POST /v2/publicCloud/project/{id}/network: Create.
    # GET /v2/publicCloud/project/{id}/network/{networkId}: Create, Read, Update, waitForReady, Delete.
    # PUT /v2/publicCloud/project/{id}/network/{networkId}: Update.
    # DELETE /v2/publicCloud/project/{id}/network/{networkId}: Delete.
    "publicCloudProject:apiovh:network/create",
    "publicCloudProject:apiovh:network/get",
    "publicCloudProject:apiovh:network/edit",
    "publicCloudProject:apiovh:network/delete",
    # ovh_cloud_network_private_vrack_subnet, ovh/resource_cloud_network_private_vrack_subnet.go:
    # POST .../network/{networkId}/subnet: Create.
    # GET .../network/{networkId}/subnet/{subnetId}: Create (WaitForAPIv2ResourceStatusReady), Read, Update, Delete.
    # PUT .../network/{networkId}/subnet/{subnetId}: Update.
    # DELETE .../network/{networkId}/subnet/{subnetId}: Delete.
    "publicCloudProject:apiovh:network/subnet/create",
    "publicCloudProject:apiovh:network/subnet/get",
    "publicCloudProject:apiovh:network/subnet/edit",
    "publicCloudProject:apiovh:network/subnet/delete",
    # ovh_cloud_gateway, ovh/resource_cloud_gateway.go:
    # POST /v2/publicCloud/project/{id}/gateway: Create.
    # GET /v2/publicCloud/project/{id}/gateway/{gatewayId}: Create, Read, Update, waitForGatewayReady, Delete.
    # PUT /v2/publicCloud/project/{id}/gateway/{gatewayId}: Update.
    # DELETE /v2/publicCloud/project/{id}/gateway/{gatewayId}: Delete.
    "publicCloudProject:apiovh:gateway/create",
    "publicCloudProject:apiovh:gateway/get",
    "publicCloudProject:apiovh:gateway/edit",
    "publicCloudProject:apiovh:gateway/delete",
    # ovh_cloud_project_kube, ovh/resource_cloud_project_kube.go and resource_cloud_project_kube_helpers.go:
    # resourceCloudProjectKubeCreate POST /cloud/project/{id}/kube,
    # resourceCloudProjectKubeRead and waitForCloudProjectKubeReadyWithDelay GET /cloud/project/{id}/kube/{kubeId},
    # resourceCloudProjectKubeUpdate PUT /cloud/project/{id}/kube/{kubeId} (name),
    # resourceCloudProjectKubeDelete DELETE /cloud/project/{id}/kube/{kubeId},
    # getKubeconfig POST /cloud/project/{id}/kube/{kubeId}/kubeconfig,
    # resourceCloudProjectKubeUpdate POST .../kube/{kubeId}/update (version),
    # PUT .../kube/{kubeId}/customization (kube_proxy, which Read sets from the API),
    # PUT .../kube/{kubeId}/updateLoadBalancersSubnetId (load_balancers_subnet_id, which Read sets from the API).
    "publicCloudProject:apiovh:kube/create",
    "publicCloudProject:apiovh:kube/get",
    "publicCloudProject:apiovh:kube/edit",
    "publicCloudProject:apiovh:kube/delete",
    "publicCloudProject:apiovh:kube/kubeconfig/create",
    "publicCloudProject:apiovh:kube/update",
    "publicCloudProject:apiovh:kube/customization/edit",
    "publicCloudProject:apiovh:kube/updateLoadBalancersSubnetId",
    # ovh_cloud_project_kube_nodepool, ovh/resource_cloud_project_kube_nodepool.go:
    # POST /cloud/project/{id}/kube/{kubeId}/nodepool: resourceCloudProjectKubeNodePoolCreate.
    # GET .../kube/{kubeId}/nodepool/{nodePoolId}: Create (WaitAvailable), Read, Update, the wait functions.
    # PUT .../kube/{kubeId}/nodepool/{nodePoolId}: Update.
    # DELETE .../kube/{kubeId}/nodepool/{nodePoolId}: Delete.
    "publicCloudProject:apiovh:kube/nodepool/create",
    "publicCloudProject:apiovh:kube/nodepool/get",
    "publicCloudProject:apiovh:kube/nodepool/edit",
    "publicCloudProject:apiovh:kube/nodepool/delete",
    # ovh_cloud_project_kube_iprestrictions, ovh/resource_cloud_project_kube_iprestrictions.go:
    # resourceCloudProjectKubeIpRestrictionsRead GET and resourceCloudProjectKubeIpRestrictionsUpdate PUT
    # /cloud/project/{id}/kube/{kubeId}/ipRestrictions; Delete PUTs an empty list; the wait polls kube/get.
    "publicCloudProject:apiovh:kube/ipRestrictions/get",
    "publicCloudProject:apiovh:kube/ipRestrictions/edit",
  ]
  # The API paths that ovh/ovh v2.27.0 calls for the resources of ops-lb/envs/dev in srdp-hhs-demo.
  # The action per path is the iamActions entry of the OVHcloud API schema /v2/publicCloud.json.
  # Create, Update and Delete send their write through cloudLoadbalancerPost, cloudLoadbalancerPut and
  # cloudLoadbalancerDelete in ovh/resource_cloud_loadbalancer_retry.go, which only retry on a busy load balancer.
  ops_lb_apply_actions = [
    # ovh_cloud_loadbalancer, ovh/resource_cloud_loadbalancer.go:
    # POST /v2/publicCloud/project/{id}/loadbalancer: Create.
    # GET /v2/publicCloud/project/{id}/loadbalancer/{loadbalancerId}: Create, Read, Update, waitForLoadbalancerReady, Delete.
    # PUT /v2/publicCloud/project/{id}/loadbalancer/{loadbalancerId}: Update.
    # DELETE /v2/publicCloud/project/{id}/loadbalancer/{loadbalancerId}: Delete.
    "publicCloudProject:apiovh:loadbalancer/create",
    "publicCloudProject:apiovh:loadbalancer/get",
    "publicCloudProject:apiovh:loadbalancer/edit",
    "publicCloudProject:apiovh:loadbalancer/delete",
    # ovh_cloud_loadbalancer_listener, ovh/resource_cloud_loadbalancer_listener.go:
    # POST .../loadbalancer/{loadbalancerId}/listener: Create.
    # GET .../loadbalancer/{loadbalancerId}/listener/{listenerId}: Create, Read, Update, waitForListenerReady, Delete.
    # PUT .../loadbalancer/{loadbalancerId}/listener/{listenerId}: Update.
    # DELETE .../loadbalancer/{loadbalancerId}/listener/{listenerId}: Delete.
    "publicCloudProject:apiovh:loadbalancer/listener/create",
    "publicCloudProject:apiovh:loadbalancer/listener/get",
    "publicCloudProject:apiovh:loadbalancer/listener/edit",
    "publicCloudProject:apiovh:loadbalancer/listener/delete",
    # ovh_cloud_loadbalancer_pool, ovh/resource_cloud_loadbalancer_pool.go:
    # POST .../loadbalancer/{loadbalancerId}/pool: Create.
    # GET .../loadbalancer/{loadbalancerId}/pool/{poolId}: Create, Read, Update, waitForPoolReady, Delete.
    # PUT .../loadbalancer/{loadbalancerId}/pool/{poolId}: Update.
    # DELETE .../loadbalancer/{loadbalancerId}/pool/{poolId}: Delete.
    "publicCloudProject:apiovh:loadbalancer/pool/create",
    "publicCloudProject:apiovh:loadbalancer/pool/get",
    "publicCloudProject:apiovh:loadbalancer/pool/edit",
    "publicCloudProject:apiovh:loadbalancer/pool/delete",
    # ovh_cloud_loadbalancer_pool_member, ovh/resource_cloud_loadbalancer_pool_member.go:
    # POST .../pool/{poolId}/member: Create.
    # GET .../pool/{poolId}/member/{memberId}: Create, Read, Update, waitForMemberReady, Delete.
    # PUT .../pool/{poolId}/member/{memberId}: Update.
    # DELETE .../pool/{poolId}/member/{memberId}: Delete.
    "publicCloudProject:apiovh:loadbalancer/pool/member/create",
    "publicCloudProject:apiovh:loadbalancer/pool/member/get",
    "publicCloudProject:apiovh:loadbalancer/pool/member/edit",
    "publicCloudProject:apiovh:loadbalancer/pool/member/delete",
  ]
}

data "ovh_cloud_project" "this" {
  service_name = var.service_name
}

resource "ovh_me_api_oauth2_client" "plan" {
  name        = "${local.name}-plan"
  description = "OpenTofu plan for ${local.name}"
  flow        = "CLIENT_CREDENTIALS"
}

resource "ovh_me_api_oauth2_client" "apply" {
  name        = "${local.name}-apply"
  description = "OpenTofu apply for ${local.name}"
  flow        = "CLIENT_CREDENTIALS"
}

# Each action prefix matches only its own resource type, so one policy can hold
# the project and the vRack without granting project actions on the vRack.
resource "ovh_iam_policy" "plan" {
  name               = "${local.name}-plan"
  description        = "Read the project and the vRack of ${local.name}"
  identities         = [ovh_me_api_oauth2_client.plan.identity]
  resources          = [local.project_urn, local.vrack_urn]
  permissions_groups = ["urn:v1:eu:permissionsGroup:ovh:globalReadOnly"]
  allow              = local.plan_refresh_actions
}

resource "ovh_iam_policy" "apply" {
  name        = "${local.name}-apply"
  description = "Change the project of ${local.name} and attach it to or detach it from its vRack"
  identities  = [ovh_me_api_oauth2_client.apply.identity]
  resources   = [local.project_urn, local.vrack_urn]
  allow       = concat(["publicCloudProject:apiovh:*"], local.vrack_apply_actions)
}

# srdp-hhs-demo holds the integration cluster of dev (ADR 0023). Only dev sets integration_service_name.
resource "ovh_iam_policy" "plan_integration" {
  count = var.integration_service_name == null ? 0 : 1

  name               = "${local.name}-plan-integration"
  description        = "Read the project srdp-hhs-demo, which holds the integration cluster of dev"
  identities         = [ovh_me_api_oauth2_client.plan.identity]
  resources          = [local.integration_project_urn]
  permissions_groups = ["urn:v1:eu:permissionsGroup:ovh:globalReadOnly"]
  allow              = ["publicCloudProject:apiovh:kube/kubeconfig/create"]
}

resource "ovh_iam_policy" "apply_integration" {
  count = var.integration_service_name == null ? 0 : 1

  name        = "${local.name}-apply-integration"
  description = "Change the network, gateway and integration cluster of dev in srdp-hhs-demo"
  identities  = [ovh_me_api_oauth2_client.apply.identity]
  resources   = [local.integration_project_urn]
  allow       = local.integration_apply_actions
}

# The ops load balancer of dev lives in srdp-hhs-demo until #278. Only ops_lb_access turns this policy on.
resource "ovh_iam_policy" "apply_ops_lb" {
  count = var.ops_lb_access ? 1 : 0

  name        = "${local.name}-apply-ops-lb"
  description = "Manage the ops load balancer of dev in srdp-hhs-demo until #278"
  identities  = [ovh_me_api_oauth2_client.apply.identity]
  resources   = [local.integration_project_urn]
  allow       = local.ops_lb_apply_actions
}

resource "ovh_cloud_project_user" "plan_state" {
  count = var.state_bucket == null ? 0 : 1

  service_name = var.service_name
  description  = "${local.name} plan state reader"
  role_names   = ["objectstore_operator"]
}

resource "ovh_cloud_project_user_s3_credential" "plan_state" {
  count = var.state_bucket == null ? 0 : 1

  service_name = ovh_cloud_project_user.plan_state[0].service_name
  user_id      = ovh_cloud_project_user.plan_state[0].id
}

resource "ovh_cloud_project_user_s3_policy" "plan_state" {
  count = var.state_bucket == null ? 0 : 1

  service_name = ovh_cloud_project_user.plan_state[0].service_name
  user_id      = ovh_cloud_project_user.plan_state[0].id
  policy = jsonencode({
    Statement = [
      {
        Sid    = "ReadState"
        Effect = "Allow"
        Action = ["s3:GetObject"]
        Resource = [
          "arn:aws:s3:::${var.state_bucket}/${local.state_key}",
          "arn:aws:s3:::${var.state_bucket}/${local.padd_state_key}",
        ]
      },
      {
        Sid      = "FindBucket"
        Effect   = "Allow"
        Action   = ["s3:ListBucket", "s3:GetBucketLocation"]
        Resource = ["arn:aws:s3:::${var.state_bucket}"]
      },
      {
        Sid    = "HoldLock"
        Effect = "Allow"
        Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = [
          "arn:aws:s3:::${var.state_bucket}/${local.state_key}.tflock",
          "arn:aws:s3:::${var.state_bucket}/${local.padd_state_key}.tflock",
        ]
      },
    ]
  })
}

resource "ovh_okms" "this" {
  ovh_subsidiary = data.ovh_me.this.ovh_subsidiary
  region         = "eu-west-rbx"
  display_name   = local.name
}

# The integration layer of pad D has its own domain, so its ESO token cannot read the secrets of the data platform.
resource "ovh_okms" "integration" {
  ovh_subsidiary = data.ovh_me.this.ovh_subsidiary
  region         = "eu-west-rbx"
  display_name   = "${local.name}-integration"
}

data "ovh_me" "this" {}

resource "random_password" "eso" {
  length = 32
}

# Without a group the user lands in DEFAULT, which grants write access to the account.
resource "ovh_me_identity_group" "eso" {
  name        = "${local.name}-eso"
  description = "ESO reader of ${local.name}, no role"
  role        = "NONE"
}

resource "ovh_me_identity_user" "eso" {
  login    = "${local.name}-eso"
  group    = ovh_me_identity_group.eso.name
  email    = data.ovh_me.this.email
  password = random_password.eso.result
}

resource "ovh_me_identity_user_token" "eso" {
  user_login  = ovh_me_identity_user.eso.login
  name        = "${local.name}-eso"
  description = "ESO reader for ${local.name}"
}

resource "ovh_iam_policy" "eso_read" {
  name        = "${local.name}-eso-read"
  description = "Read the secrets of the OKMS domain of ${local.name}"
  identities  = [ovh_me_identity_user.eso.urn]
  resources   = [ovh_okms.this.iam.urn]
  allow = [
    "okms:apikms:secret/get",
    "okms:apikms:secret/version/getData",
  ]
}

resource "random_password" "eso_integration" {
  length = 32
}

resource "ovh_me_identity_group" "eso_integration" {
  name        = "${local.name}-eso-integration"
  description = "ESO reader of the integration layer of ${local.name}, no role"
  role        = "NONE"
}

resource "ovh_me_identity_user" "eso_integration" {
  login    = "${local.name}-eso-integration"
  group    = ovh_me_identity_group.eso_integration.name
  email    = data.ovh_me.this.email
  password = random_password.eso_integration.result
}

resource "ovh_me_identity_user_token" "eso_integration" {
  user_login  = ovh_me_identity_user.eso_integration.login
  name        = "${local.name}-eso-integration"
  description = "ESO reader for the integration layer of ${local.name}"
}

resource "ovh_iam_policy" "eso_read_integration" {
  name        = "${local.name}-eso-read-integration"
  description = "Read the secrets of the integration OKMS domain of ${local.name}"
  identities  = [ovh_me_identity_user.eso_integration.urn]
  resources   = [ovh_okms.integration.iam.urn]
  allow = [
    "okms:apikms:secret/get",
    "okms:apikms:secret/version/getData",
  ]
}

resource "ovh_iam_policy" "apply_secrets" {
  name        = "${local.name}-apply-secrets"
  description = "Write the secrets of the OKMS domain of ${local.name}"
  identities  = [ovh_me_api_oauth2_client.apply.identity]
  resources   = [ovh_okms.this.iam.urn, ovh_okms.integration.iam.urn]
  allow = [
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
  ]
}

# The environment root reads mesh/router-auth-key and integration/api-address with the plan account.
# ovh_okms_secret calls the OVHcloud API, which checks okms:apiovh actions; the KMS REST API checks okms:apikms.
resource "ovh_iam_policy" "okms_plan" {
  name        = "${local.name}-okms-plan"
  description = "Read the secrets of the OKMS domain of ${local.name}"
  identities  = [ovh_me_api_oauth2_client.plan.identity]
  resources   = [ovh_okms.this.iam.urn, ovh_okms.integration.iam.urn]
  allow = [
    "okms:apikms:secret/get",
    "okms:apikms:secret/version/getData",
    "okms:apiovh:secret/get",
    "okms:apiovh:secret/version/getData",
  ]
}
