storage "raft" {
  path    = "/openbao/data"
  node_id = "kluis"
}
listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = true
  # The default of 1000 allows 499 values per request. The spike also measures batches of 5000.
  max_request_json_strings = 12000
}
api_addr     = "http://kluis:8200"
cluster_addr = "http://kluis:8201"
seal "transit" {
  address    = "http://klantkluis:8200"
  key_name   = "ontsluit"
  mount_path = "transit/"
}
audit "file" "bestand" {
  options {
    file_path = "/openbao/audit/audit.log"
    mode      = "0644"
  }
}
