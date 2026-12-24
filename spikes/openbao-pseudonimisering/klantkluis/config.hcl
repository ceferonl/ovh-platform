storage "raft" {
  path    = "/openbao/data"
  node_id = "klantkluis"
}
listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = true
}
api_addr     = "http://klantkluis:8200"
cluster_addr = "http://klantkluis:8201"
