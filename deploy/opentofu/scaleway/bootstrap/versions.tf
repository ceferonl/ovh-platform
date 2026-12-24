terraform {
  required_version = ">= 1.10"

  required_providers {
    scaleway = {
      source  = "scaleway/scaleway"
      version = "~> 2.96"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.9"
    }
  }

  # The path comes from just scaleway-up and lies outside the checkout,
  # in ~/.config/srdp-hhs/scaleway-bootstrap.tfstate.
  backend "local" {}
}

# Reads SCW_ACCESS_KEY, SCW_SECRET_KEY, SCW_DEFAULT_ORGANIZATION_ID and SCW_DEFAULT_PROJECT_ID
# from ~/.config/srdp-hhs/scaleway.secrets.
provider "scaleway" {
  region = local.region
}
