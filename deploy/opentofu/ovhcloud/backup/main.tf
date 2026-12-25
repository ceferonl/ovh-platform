# SPDX-License-Identifier: MPL-2.0
# Off-site backup bucket of the platform (#422).
# This root has its own state, so `just prod-destroy` keeps the backups.
resource "random_id" "suffix" {
  byte_length = 4
}

module "backup_bucket" {
  source = "../modules/backup-bucket"

  service_name   = var.service_name
  storage_region = var.storage_region
  bucket_name    = "srdp-hhs-backup-${random_id.suffix.hex}"
  description    = "srdp-hhs backup"
  retention_days = var.retention_days
}
