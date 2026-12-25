# Mutual TLS between the Traefik of the data cluster (client) and that of the integration cluster (server).
locals {
  gateway_certs = {
    server = { common_name = "gateway-edge.internal", dns_names = ["gateway-edge.internal"], usage = "server_auth" }
    client = { common_name = "srdp-traefik", dns_names = [], usage = "client_auth" }
  }

  node_addresses = sort(flatten([
    for node in data.kubernetes_nodes.all.nodes : [
      for address in node.status[0].addresses : address.address if address.type == "InternalIP"
    ]
  ]))
}

# The autoscaler changes the nodes. A new apply updates the addresses.
data "kubernetes_nodes" "all" {
  depends_on = [module.cluster]
}

resource "tls_private_key" "gateway_ca" {
  algorithm   = "ECDSA"
  ecdsa_curve = "P256"
}

resource "tls_self_signed_cert" "gateway_ca" {
  private_key_pem       = tls_private_key.gateway_ca.private_key_pem
  is_ca_certificate     = true
  allowed_uses          = ["cert_signing", "crl_signing"]
  validity_period_hours = 87600

  subject {
    common_name = "${local.name}-gateway-ca"
  }
}

resource "tls_private_key" "gateway" {
  for_each = local.gateway_certs

  algorithm   = "ECDSA"
  ecdsa_curve = "P256"
}

resource "tls_cert_request" "gateway" {
  for_each = local.gateway_certs

  private_key_pem = tls_private_key.gateway[each.key].private_key_pem
  dns_names       = each.value.dns_names

  subject {
    common_name = each.value.common_name
  }
}

resource "tls_locally_signed_cert" "gateway" {
  for_each = local.gateway_certs

  cert_request_pem      = tls_cert_request.gateway[each.key].cert_request_pem
  ca_private_key_pem    = tls_private_key.gateway_ca.private_key_pem
  ca_cert_pem           = tls_self_signed_cert.gateway_ca.cert_pem
  allowed_uses          = ["digital_signature", each.value.usage]
  validity_period_hours = 8760
  early_renewal_hours   = 720
}

resource "ovh_okms_secret" "gateway_edge" {
  okms_id = var.integration_okms_id
  path    = "integration/gateway-edge"
  version = {
    data = jsonencode({
      "ca-crt"     = tls_self_signed_cert.gateway_ca.cert_pem
      "server-crt" = tls_locally_signed_cert.gateway["server"].cert_pem
      "server-key" = tls_private_key.gateway["server"].private_key_pem
    })
  }
}

resource "ovh_okms_secret" "gateway_entry" {
  okms_id = var.okms_id
  path    = "integration/gateway-entry"
  version = {
    data = jsonencode({
      "ca-crt"      = tls_self_signed_cert.gateway_ca.cert_pem
      "client-crt"  = tls_locally_signed_cert.gateway["client"].cert_pem
      "client-key"  = tls_private_key.gateway["client"].private_key_pem
      "helm-values" = yamlencode({ global = { integrationNodeAddresses = local.node_addresses } })
    })
  }
}
