terraform {
  required_version = ">= 1.10"

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.9"
    }
  }

  # The path comes from just padc-access and lies outside the checkout,
  # in ~/.config/srdp-hhs/.
  backend "local" {}
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET of an account admin,
# because a service account cannot grant itself rights.
provider "ovh" {}
