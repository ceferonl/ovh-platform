terraform {
  required_version = ">= 1.10"

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
  }

  # The path comes from the netproef recipes and lies outside the checkout,
  # in ~/.config/srdp-hhs/ovhcloud-netproef.tfstate.
  backend "local" {}
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET of the trial client.
provider "ovh" {}
