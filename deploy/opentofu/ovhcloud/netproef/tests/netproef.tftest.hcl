# The mock lists need every attribute of the schema; only id and name matter here.
mock_provider "ovh" {
  mock_data "ovh_cloud_instance_flavors" {
    defaults = {
      flavors = [
        for f in [["flavor-d2-2", "d2-2"], ["flavor-b3-8", "b3-8"]] : {
          id        = f[0], name = f[1], availability_zone = "", description = "", disk = 25, ephemeral = 0,
          is_public = true, location = { availability_zone = "", region = "RBX-A" }, ram = 2048,
          region    = "RBX-A", swap = 0, vcpus = 1
        }
      ]
    }
  }

  mock_data "ovh_cloud_instance_images" {
    defaults = {
      images = [
        for i in [["image-ubuntu", "Ubuntu 24.04"], ["image-debian", "Debian 12"]] : {
          id         = i[0], name = i[1], availability_zone = "", created_at = "", location = { availability_zone = "", region = "RBX-A" },
          min_disk   = 0, min_ram = 0, os_type = "linux", region = "RBX-A", size = 1, status = "active",
          updated_at = "", visibility = "public"
        }
      ]
    }
  }
}

variables {
  service_name   = "demo"
  postgres_ip    = "10.10.9.9"
  postgres_port  = 20184
  target_node_ip = "10.10.1.199"
  traefik_host   = "auth.dev.example.invalid"
}

run "stage_0_has_own_subnet_with_dhcp" {
  command = plan

  assert {
    condition     = ovh_cloud_network_private_vrack.netproef.vlan_id == 10 && ovh_cloud_network_private_vrack_subnet.netproef.cidr == "10.10.16.0/20"
    error_message = "The network must be VLAN 10 with the subnet 10.10.16.0/20."
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.netproef.dhcp_enabled == true && ovh_cloud_network_private_vrack_subnet.netproef.gateway_ip == "10.10.16.1"
    error_message = "DHCP must be on from stage 0, with gateway 10.10.16.1."
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.netproef.allocation_pools == tolist([{ start = "10.10.16.10", end = "10.10.16.60" }])
    error_message = "The demo pool must be 10.10.16.10-10.10.16.60."
  }

  assert {
    condition     = length(ovh_cloud_gateway.netproef) + length(ovh_cloud_instance.probe) + length(ovh_cloud_project_user.console) + length(ovh_cloud_network_private_vrack_subnet.link) == 0
    error_message = "Stage 0 creates the network and its subnet only."
  }
}

run "stage_1_adds_gateway" {
  command = plan

  variables {
    stage = 1
  }

  assert {
    condition     = length(ovh_cloud_gateway.netproef) == 1 && ovh_cloud_gateway.netproef[0].external_gateway.model == "S"
    error_message = "Stage 1 adds one gateway of model S."
  }

  assert {
    condition     = length(ovh_cloud_instance.probe) + length(ovh_cloud_network_private_vrack_subnet.link) == 0
    error_message = "Stage 1 adds no VM and no port in the subnet of dev."
  }
}

run "stage_2_vm_takes_dhcp_address" {
  command = plan

  variables {
    stage = 2
  }

  assert {
    condition     = length(ovh_cloud_instance.probe) == 1 && ovh_cloud_instance.probe[0].flavor_id == "flavor-d2-2" && ovh_cloud_instance.probe[0].image_id == "image-ubuntu"
    error_message = "Stage 2 creates one d2-2 VM with Ubuntu 24.04."
  }

  assert {
    condition     = length(ovh_cloud_instance.probe[0].networks) == 1 && ovh_cloud_instance.probe[0].networks[0].ip == null
    error_message = "The VM has one private interface without a pinned address."
  }

  assert {
    condition     = length(ovh_cloud_project_user.console) == 1 && length(ovh_cloud_network_private_vrack_subnet.link) == 0
    error_message = "Stage 2 adds the console reader and no port in the subnet of dev."
  }
}

run "stage_3_adds_link_port" {
  # apply on the mock provider, because the subnet IDs are unknown in a plan.
  command = apply

  variables {
    stage = 3
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.link[0].cidr == "10.10.0.0/20" && ovh_cloud_network_private_vrack_subnet.link[0].gateway_ip == "10.10.15.1" && ovh_cloud_network_private_vrack_subnet.link[0].dhcp_enabled == false
    error_message = "The link subnet is the subnet of dev with gateway 10.10.15.1 and DHCP off."
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.link[0].allocation_pools == tolist([{ start = "10.10.15.10", end = "10.10.15.60" }])
    error_message = "The link pool must be 10.10.15.10-10.10.15.60."
  }

  assert {
    condition     = ovh_cloud_gateway.netproef[0].subnet_ids == tolist([ovh_cloud_network_private_vrack_subnet.netproef.id, ovh_cloud_network_private_vrack_subnet.link[0].id])
    error_message = "The gateway has a port in both subnets."
  }

  assert {
    condition     = length(ovh_cloud_instance.probe) == 1
    error_message = "Stage 3 keeps the VM."
  }
}

run "stage_4_is_rejected" {
  command = plan

  variables {
    stage = 4
  }

  expect_failures = [var.stage]
}

run "link_gateway_outside_link_pool" {
  command = plan

  assert {
    condition     = cidrhost("${local.link_gateway_ip}/20", 0) == cidrhost(local.link_cidr, 0)
    error_message = "link_gateway_ip must lie inside link_cidr."
  }

  assert {
    condition     = startswith(local.link_pool.start, "10.10.15.") && startswith(local.link_pool.end, "10.10.15.") && tonumber(split(".", local.link_gateway_ip)[3]) < tonumber(split(".", local.link_pool.start)[3])
    error_message = "link_gateway_ip must lie before link_pool."
  }
}
