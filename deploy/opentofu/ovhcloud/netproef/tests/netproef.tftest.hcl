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

run "stage_0_has_no_dhcp" {
  command = plan

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.netproef.dhcp_enabled == false
    error_message = "DHCP must stay off before stage 4."
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.netproef.gateway_ip == "10.10.15.1"
    error_message = "The demo subnet must not take 10.10.0.1, the gateway of dev."
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.netproef.allocation_pools == tolist([{ start = "10.10.15.10", end = "10.10.15.60" }])
    error_message = "The demo pool must be 10.10.15.10-10.10.15.60."
  }

  assert {
    condition     = ovh_cloud_network_private_vrack.netproef.vlan_id == 10 && ovh_cloud_network_private_vrack_subnet.netproef.cidr == "10.10.0.0/20"
    error_message = "The network must be VLAN 10 with the subnet of dev."
  }

  assert {
    condition     = length(ovh_cloud_instance.probe) + length(ovh_cloud_loadbalancer.netproef) + length(ovh_cloud_gateway.netproef) == 0
    error_message = "Stage 0 creates the network only."
  }
}

run "stage_1_pins_vm_address" {
  command = plan

  variables {
    stage = 1
  }

  assert {
    condition     = length(ovh_cloud_instance.probe) == 1 && ovh_cloud_instance.probe[0].flavor_id == "flavor-d2-2"
    error_message = "Stage 1 creates one d2-2 VM."
  }

  assert {
    condition     = length(ovh_cloud_instance.probe[0].networks) == 1 && ovh_cloud_instance.probe[0].networks[0].ip == "10.10.15.10"
    error_message = "The VM has one private interface on 10.10.15.10."
  }

  assert {
    condition     = ovh_cloud_instance.probe[0].image_id == "image-ubuntu"
    error_message = "The VM boots Ubuntu 24.04."
  }

  assert {
    condition     = length(ovh_cloud_loadbalancer.netproef) == 0 && ovh_cloud_network_private_vrack_subnet.netproef.dhcp_enabled == false
    error_message = "Stage 1 adds no load balancer and keeps DHCP off."
  }
}

run "stage_2_lb_targets_dev_nodeport" {
  command = plan

  variables {
    stage = 2
  }

  assert {
    condition     = ovh_cloud_loadbalancer.netproef[0].network.ip == "10.10.15.20" && ovh_cloud_loadbalancer.netproef[0].flavor_name == "SMALL"
    error_message = "The load balancer is SMALL with its VIP on 10.10.15.20."
  }

  assert {
    condition     = ovh_cloud_loadbalancer_pool_member.dev_node[0].address == "10.10.1.199" && ovh_cloud_loadbalancer_pool_member.dev_node[0].protocol_port == 30080
    error_message = "The member is the dev node on NodePort 30080."
  }

  assert {
    condition     = length(ovh_cloud_gateway.netproef) == 0
    error_message = "Stage 2 adds no gateway."
  }
}

run "stage_3_adds_gateway" {
  command = plan

  variables {
    stage = 3
  }

  assert {
    condition     = length(ovh_cloud_gateway.netproef) == 1 && ovh_cloud_gateway.netproef[0].external_gateway.model == "S"
    error_message = "Stage 3 adds one gateway of model S."
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.netproef.dhcp_enabled == false
    error_message = "DHCP stays off in stage 3."
  }
}

run "stage_4_turns_dhcp_on" {
  command = plan

  variables {
    stage = 4
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.netproef.dhcp_enabled == true
    error_message = "Stage 4 turns DHCP on."
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.netproef.allocation_pools == tolist([{ start = "10.10.15.10", end = "10.10.15.60" }])
    error_message = "Stage 4 keeps the demo pool."
  }
}

run "stage_5_is_rejected" {
  command = plan

  variables {
    stage = 5
  }

  expect_failures = [var.stage]
}

run "fixed_addresses_inside_pool" {
  command = plan

  assert {
    condition = alltrue([
      for ip in [local.vm_ip, local.lb_vip] :
      startswith(ip, "10.10.15.") && tonumber(split(".", ip)[3]) >= 10 && tonumber(split(".", ip)[3]) <= 60 && ip != local.gateway_ip
    ])
    error_message = "The VM and the VIP lie inside the demo pool and differ from the gateway."
  }

  assert {
    condition     = contains(local.arp_targets, local.gateway_ip) && contains(local.arp_targets, local.lb_vip) && !contains(local.arp_targets, local.vm_ip) && length(local.arp_targets) == 51
    error_message = "The ARP check covers the gateway and the pool, and skips the own address."
  }
}
