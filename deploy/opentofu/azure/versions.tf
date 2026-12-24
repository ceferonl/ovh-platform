terraform {
  required_version = ">= 1.10"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.9"
    }
    time = {
      source  = "hashicorp/time"
      version = "~> 0.12"
    }
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
  }

  # The state path comes from -backend-config="path=...".
  backend "local" {}
}

# Reads ARM_SUBSCRIPTION_ID and the Azure CLI login.
provider "azurerm" {
  # Registration needs rights on the subscription. The maintainer registers the providers up front.
  resource_provider_registrations = "none"

  features {
    key_vault {
      # A purge needs rights outside the resource group.
      purge_soft_delete_on_destroy = false
    }
  }
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET from the environment.
provider "ovh" {}
