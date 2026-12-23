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
