mock_provider "ovh" {}

variables {
  service_name  = "mock-project"
  region        = "RBX"
  name          = "srdp-test"
  network_id    = "mock-network"
  subnet_id     = "mock-subnet"
  plan          = "discovery"
  flavor        = "b3-4"
  allowed_cidrs = ["10.10.0.0/20"]
}

run "admin_password_is_requested" {
  command = plan

  assert {
    condition     = ovh_cloud_project_database_postgresql_user.admin.password_reset == "1"
    error_message = "The avnadmin user must set password_reset, or the provider returns no password."
  }
}
