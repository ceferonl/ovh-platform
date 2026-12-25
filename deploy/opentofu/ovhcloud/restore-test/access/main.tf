# SPDX-License-Identifier: MPL-2.0
# The admin account has no read right on platform-demo, so the URN follows the EU format
# instead of the ovh_cloud_project data source.
locals {
  urn_prefix       = "urn:v1:eu:"
  demo_project_urn = "${local.urn_prefix}resource:publicCloudProject:${var.service_name}"

  actions = [
    "kube/create", "kube/get", "kube/edit", "kube/delete", "kube/kubeconfig/create",
    "kube/nodepool/create", "kube/nodepool/get", "kube/nodepool/edit", "kube/nodepool/delete",
    "kube/nodepool/nodes/get",
    "user/create", "user/get", "user/delete", "user/openrc/get", "user/role/get", "role/get",
    "user/s3Credentials/create", "user/s3Credentials/get", "user/s3Credentials/delete",
    "user/s3Credentials/secret/display",
    "user/policy/create", "user/policy/get",
    "bucket/create", "bucket/get", "bucket/edit", "bucket/delete",
    "storage/object/bucket/lifecycle/get", "storage/object/bucket/lifecycle/edit",
    "quota/get", "instance/get", "volume/get", "volume/delete",
    "network/private/get", "network/private/delete",
    "network/private/subnet/get", "network/private/subnet/delete",
    "region/network/get", "region/network/delete",
    "region/gateway/get", "region/gateway/delete",
    "region/gateway/interface/get", "region/gateway/interface/delete",
    "region/loadbalancing/loadbalancer/get", "region/loadbalancing/loadbalancer/delete",
    "region/floatingip/get", "region/floatingip/delete",
  ]
}

resource "ovh_me_api_oauth2_client" "restore_test" {
  name        = "platform-restore-test"
  description = "Temporary client of the recovery test #383"
  flow        = "CLIENT_CREDENTIALS"
}

resource "ovh_iam_policy" "demo_project" {
  name        = "platform-restore-test-demo"
  description = "Recovery test #383: cluster, user, bucket and cleanup in platform-demo"
  identities  = [ovh_me_api_oauth2_client.restore_test.identity]
  resources   = [local.demo_project_urn]
  allow       = [for action in local.actions : "publicCloudProject:apiovh:${action}"]
}
