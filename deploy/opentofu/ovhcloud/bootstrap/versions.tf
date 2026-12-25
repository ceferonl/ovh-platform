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

  # The path comes from just prod-bootstrap and lies outside the checkout,
  # in ~/.config/platform/ovhcloud-bootstrap.tfstate.
  backend "local" {}
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET from secrets.sh.
# Every resource takes the project from var.service_name.
provider "ovh" {}
