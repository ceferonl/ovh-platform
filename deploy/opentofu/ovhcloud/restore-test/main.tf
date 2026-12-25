# SPDX-License-Identifier: MPL-2.0
# Backup bucket of the recovery test (#383), with the module of the platform (#422).
resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  bucket = "srdp-hhs-restore-test-${random_id.suffix.hex}"
}

module "backup_bucket" {
  source = "../modules/backup-bucket"

  service_name   = var.service_name
  storage_region = var.storage_region
  bucket_name    = local.bucket
  description    = "srdp-hhs restore test"
}
