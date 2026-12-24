terraform {
  required_version = ">= 1.10"

  required_providers {
    scaleway = {
      source  = "scaleway/scaleway"
      version = "~> 2.96"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 3.3"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 3.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.9"
    }
  }

  # Bucket, region and endpoints come from ~/.config/platform/scaleway-backend.hcl, written by just scaleway-up.
  # The keys come from AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY, which just scaleway-up maps from SCW_ACCESS_KEY and SCW_SECRET_KEY.
  backend "s3" {
    key                         = "platform/scaleway-lakehouse.tfstate"
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_s3_checksum            = true
    use_lockfile                = true
  }
}

# Reads SCW_ACCESS_KEY, SCW_SECRET_KEY, SCW_DEFAULT_ORGANIZATION_ID and SCW_DEFAULT_PROJECT_ID
# from ~/.config/platform/scaleway.secrets.
provider "scaleway" {
  region = var.region
  zone   = var.zone
}
