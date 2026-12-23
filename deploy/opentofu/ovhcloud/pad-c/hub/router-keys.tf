# SPDX-License-Identifier: MPL-2.0

variable "router_auth_keys" {
  description = "Headscale pre-auth key per environment. just padc-hub-plan reads the key files and sets it."
  type        = map(string)
  sensitive   = true
  default     = {}

  validation {
    condition     = alltrue([for k in values(var.router_auth_keys) : length(k) > 0])
    error_message = "A router key file has no ROUTER_<ENV>_AUTH_KEY= line. Run just padc-mesh-key <env>."
  }
}

# A changed key writes a new version of the secret. The router reads it in
# envs/<env>/mesh.tf as {"auth_key": "<key>"}.
resource "ovh_okms_secret" "router_key" {
  for_each = nonsensitive(toset(keys(var.router_auth_keys)))

  okms_id = var.environments[each.key].okms_id
  path    = "mesh/router-auth-key"
  version = {
    data = jsonencode({ auth_key = var.router_auth_keys[each.key] })
  }
}
