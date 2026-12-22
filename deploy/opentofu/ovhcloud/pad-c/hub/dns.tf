# SPDX-License-Identifier: MPL-2.0

locals {
  parent_zone = "platform.cefero.nl"

  env_zones = {
    prod  = "hhs.platform.cefero.nl"
    stage = "stage.hhs.platform.cefero.nl"
    dev   = "dev.hhs.platform.cefero.nl"
  }

  # A zone gets exactly two name servers. The keys of the NS records are static,
  # because name_servers of a new zone is unknown at plan time and for_each
  # does not accept unknown keys.
  ns_indexes        = [0, 1]
  prod_name_servers = ovh_domain_zone.env["prod"].name_servers
}

data "ovh_me" "account" {}

data "ovh_order_cart" "zone" {
  ovh_subsidiary = data.ovh_me.account.ovh_subsidiary
}

data "ovh_order_cart_product_plan" "zone" {
  cart_id        = data.ovh_order_cart.zone.id
  price_capacity = "renew"
  product        = "dns"
  plan_code      = "zone"
}

resource "ovh_domain_zone" "parent" {
  ovh_subsidiary = data.ovh_me.account.ovh_subsidiary

  plan {
    duration     = data.ovh_order_cart_product_plan.zone.selected_price[0].duration
    plan_code    = data.ovh_order_cart_product_plan.zone.plan_code
    pricing_mode = data.ovh_order_cart_product_plan.zone.selected_price[0].pricing_mode

    configuration {
      label = "zone"
      value = local.parent_zone
    }

    configuration {
      label = "template"
      value = "stub"
    }
  }

  lifecycle {
    postcondition {
      condition     = length(self.name_servers) == 2
      error_message = "Zone ${local.parent_zone} has ${length(self.name_servers)} name servers, expected 2. Stop before a partial delegation."
    }
  }
}

resource "ovh_domain_zone" "env" {
  for_each = local.env_zones

  ovh_subsidiary = data.ovh_me.account.ovh_subsidiary

  plan {
    duration     = data.ovh_order_cart_product_plan.zone.selected_price[0].duration
    plan_code    = data.ovh_order_cart_product_plan.zone.plan_code
    pricing_mode = data.ovh_order_cart_product_plan.zone.selected_price[0].pricing_mode

    configuration {
      label = "zone"
      value = each.value
    }

    configuration {
      label = "template"
      value = "stub"
    }
  }

  lifecycle {
    postcondition {
      condition     = length(self.name_servers) == 2
      error_message = "Zone ${each.value} has ${length(self.name_servers)} name servers, expected 2. Stop before a partial delegation."
    }
  }
}

# platform.cefero.nl delegates hhs to the prod zone.
resource "ovh_domain_zone_record" "hhs_delegation" {
  for_each = { for i in local.ns_indexes : tostring(i) => i }

  zone      = ovh_domain_zone.parent.name
  subdomain = "hhs"
  fieldtype = "NS"
  target    = "${local.prod_name_servers[each.value]}."
  ttl       = 3600
}

# The prod zone delegates dev and stage to their own zones.
resource "ovh_domain_zone_record" "env_delegation" {
  for_each = {
    for pair in setproduct(["dev", "stage"], local.ns_indexes) :
    "${pair[0]}/${pair[1]}" => { env = pair[0], index = pair[1] }
  }

  zone      = ovh_domain_zone.env["prod"].name
  subdomain = each.value.env
  fieldtype = "NS"
  target    = "${ovh_domain_zone.env[each.value.env].name_servers[each.value.index]}."
  ttl       = 3600
}
