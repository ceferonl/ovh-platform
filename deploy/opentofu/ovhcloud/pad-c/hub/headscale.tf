# SPDX-License-Identifier: MPL-2.0

# just padc-secrets writes mesh/routes to the OKMS of each environment with a mesh router. An
# environment without routes has no data source, so the hub skips it.
data "ovh_okms_secret" "mesh_routes" {
  for_each = { for env, settings in var.environments : env => settings if settings.routed }

  okms_id      = each.value.okms_id
  path         = "mesh/routes"
  include_data = true
}

locals {
  policy_path        = "/etc/headscale/policy.hujson"
  extra_records_path = "/etc/headscale/extra-records.json"

  # Operator hostnames under ops.<domain> that resolve only on the mesh (spec §5.1, §7).
  ops_hostnames = ["dagster", "openmetadata"]

  # Routes and the ops load balancer IP are addresses, not secrets.
  mesh_routes = { for env, secret in data.ovh_okms_secret.mesh_routes : env => nonsensitive(jsondecode(secret.data)) }

  route_pairs = flatten([
    for env, routes in local.mesh_routes : [for route in routes.routes : { env = env, route = route }]
  ])
  all_routes = distinct([for pair in local.route_pairs : pair.route])

  # Without any acls entry Headscale allows all traffic, so the policy always
  # holds the key. An empty list denies all.
  policy = jsonencode({
    groups = {
      "group:operators" = [for user in var.operators : "${user}@"]
    }
    # No owners: only the hub operator tags a router, with a tagged pre-auth key.
    tagOwners = merge(
      { for env in keys(var.environments) : "tag:router-${env}" => [] },
      { for server in keys(local.atlantis_enabled_servers) : "tag:atlantis-${server}" => [] },
    )
    autoApprovers = {
      routes = { for pair in local.route_pairs : pair.route => "tag:router-${pair.env}"... }
    }
    # The Atlantis nodes appear only as a dst. They get no src rights, so they reach no other node.
    acls = concat(
      length(local.all_routes) > 0 ? [{
        action = "accept"
        proto  = "tcp"
        src    = ["group:operators"]
        dst    = [for route in local.all_routes : "${route}:443"]
      }] : [],
      length(local.atlantis_enabled_servers) > 0 ? [{
        action = "accept"
        proto  = "tcp"
        src    = ["group:operators"]
        dst    = [for server in sort(keys(local.atlantis_enabled_servers)) : "tag:atlantis-${server}:4141"]
      }] : [],
    )
  })

  extra_records = jsonencode(flatten([
    for env, routes in local.mesh_routes : [
      for host in local.ops_hostnames : {
        name  = "${host}.ops.${env}.hhs.${var.parent_zone}"
        type  = "A"
        value = routes.ops_lb_ip
      }
    ]
  ]))

  config = templatefile("${path.module}/templates/config.yaml.tftpl", {
    headscale_version  = local.headscale_version
    hostname           = local.mesh_hostname
    public_ipv4        = local.mesh_public_ip
    policy_path        = local.policy_path
    extra_records_path = local.extra_records_path
  })
}

# Copies the config, the policy and the records to the VM. A change replaces
# this resource only, so the VM and its node database stay.
resource "terraform_data" "headscale_files" {
  triggers_replace = sha256(join("", [ovh_cloud_instance.headscale.id, local.config, local.policy, local.extra_records, local.headscale_nftables]))

  # An empty key map would give router_key no instances, so a missing key file
  # would pass. This resource has one instance, so every plan runs the check.
  lifecycle {
    precondition {
      condition     = alltrue([for env, settings in var.environments : contains(nonsensitive(keys(var.router_auth_keys)), env) if settings.routed])
      error_message = "Every environment with routed = true needs a key in router_auth_keys. Run just padc-mesh-key <env>."
    }
  }

  connection {
    type        = "ssh"
    host        = local.mesh_public_ip
    user        = "debian"
    agent       = false
    private_key = file(pathexpand(var.operator_ssh_private_key_file))
  }

  provisioner "file" {
    content     = local.config
    destination = "/tmp/headscale-config.yaml"
  }

  provisioner "file" {
    content     = local.policy
    destination = "/tmp/headscale-policy.hujson"
  }

  provisioner "file" {
    content     = local.extra_records
    destination = "/tmp/headscale-extra-records.json"
  }

  provisioner "file" {
    content     = local.headscale_nftables
    destination = "/tmp/nftables.conf"
  }

  # SIGHUP (reload) rereads the policy only. Headscale watches the records file
  # itself. A new config needs a restart.
  provisioner "remote-exec" {
    inline = [
      "set -eu",
      "sudo cloud-init status --wait",
      # Cloud-init is ignored after create, so this keeps the firewall equal to operator_ssh_cidr.
      "sudo install -m 0644 -o root -g root /tmp/nftables.conf /etc/nftables.conf",
      "sudo nft -f /etc/nftables.conf",
      "if sudo cmp -s /tmp/headscale-config.yaml /etc/headscale/config.yaml; then action=reload-or-restart; else action=restart; fi",
      "sudo install -m 0640 -o root -g headscale /tmp/headscale-policy.hujson ${local.policy_path}",
      "sudo install -m 0640 -o root -g headscale /tmp/headscale-extra-records.json ${local.extra_records_path}",
      "sudo install -m 0640 -o root -g headscale /tmp/headscale-config.yaml /etc/headscale/config.yaml",
      "rm -f /tmp/headscale-config.yaml /tmp/headscale-policy.hujson /tmp/headscale-extra-records.json /tmp/nftables.conf",
      "sudo systemctl enable headscale",
      "sudo systemctl \"$action\" headscale",
    ]
  }
}
