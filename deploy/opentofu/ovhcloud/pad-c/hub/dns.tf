# SPDX-License-Identifier: MPL-2.0

variable "parent_zone" {
  description = "Zone above the HHs environments. just padc-hub-plan passes padc_zone from the Justfile."
  type        = string
}

locals {
  env_zones = { for env in ["dev", "stage", "prod"] : env => "${env}.hhs.${var.parent_zone}" }

  # A zone has exactly two name servers. Fixed keys let a name server change
  # update the NS records in place.
  ns_indexes = [0, 1]

  # The provider returns a set, so sort it for a stable order.
  env_name_servers = { for env, zone in data.ovh_domain_zone.env : env => sort(zone.name_servers) }
}

# The maintainer ordered the zones in the OVHcloud console. The hub only reads
# them, so its key needs no order or payment rights and no apply ends a zone.
data "ovh_domain_zone" "parent" {
  name = var.parent_zone
}

data "ovh_domain_zone" "env" {
  for_each = local.env_zones

  name = each.value

  lifecycle {
    postcondition {
      condition     = length(self.name_servers) == 2
      error_message = "Zone ${each.value} has ${length(self.name_servers)} name servers, expected 2. Stop before a partial delegation."
    }
  }
}

# The parent zone delegates every environment directly, so no environment key
# can change a delegation.
resource "ovh_domain_zone_record" "env_delegation" {
  for_each = {
    for pair in setproduct(keys(local.env_zones), local.ns_indexes) :
    "${pair[0]}/${pair[1]}" => { env = pair[0], index = pair[1] }
  }

  zone      = data.ovh_domain_zone.parent.name
  subdomain = "${each.value.env}.hhs"
  fieldtype = "NS"
  target    = "${local.env_name_servers[each.value.env][each.value.index]}."
  ttl       = 3600
}
