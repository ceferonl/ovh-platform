locals {
  name        = "srdp-hhs-${var.env}"
  project_urn = data.ovh_cloud_project.this.iam.urn
  state_key   = "pad-c/${var.env}.tfstate"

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

data "ovh_me" "account" {}

data "ovh_order_cart" "vrack" {
  ovh_subsidiary = data.ovh_me.account.ovh_subsidiary
}

data "ovh_order_cart_product_plan" "vrack" {
  cart_id        = data.ovh_order_cart.vrack.id
  price_capacity = "renew"
  product        = "vrack"
  plan_code      = "vrack"
}

resource "ovh_vrack" "this" {
  ovh_subsidiary = data.ovh_order_cart.vrack.ovh_subsidiary
  name           = local.name
  description    = "srdp-hhs ${var.env}"

  plan {
    duration     = data.ovh_order_cart_product_plan.vrack.selected_price[0].duration
    plan_code    = data.ovh_order_cart_product_plan.vrack.plan_code
    pricing_mode = data.ovh_order_cart_product_plan.vrack.selected_price[0].pricing_mode
  }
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
  resources          = [local.project_urn, ovh_vrack.this.urn]
  permissions_groups = ["urn:v1:eu:permissionsGroup:ovh:globalReadOnly"]
  allow              = local.plan_refresh_actions
}

resource "ovh_iam_policy" "apply" {
  name        = "${local.name}-apply"
  description = "Change the project of ${local.name} and attach it to or detach it from its vRack"
  identities  = [ovh_me_api_oauth2_client.apply.identity]
  resources   = [local.project_urn, ovh_vrack.this.urn]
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
        Sid      = "ReadState"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = ["arn:aws:s3:::${var.state_bucket}/${local.state_key}"]
      },
      {
        Sid      = "FindBucket"
        Effect   = "Allow"
        Action   = ["s3:ListBucket", "s3:GetBucketLocation"]
        Resource = ["arn:aws:s3:::${var.state_bucket}"]
      },
      {
        Sid      = "HoldLock"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = ["arn:aws:s3:::${var.state_bucket}/${local.state_key}.tflock"]
      },
    ]
  })
}
