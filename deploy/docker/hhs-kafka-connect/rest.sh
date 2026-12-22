# shellcheck shell=bash
# SPDX-License-Identifier: MPL-2.0
# connect_rest <method> <path> [body]: print the response of the Kafka Connect REST API.
# The image has no curl, so this speaks HTTP/1.1 over bash's /dev/tcp. The API
# listens on loopback only, because it has no authentication.
connect_rest() {
  local method=$1 path=$2 body=${3:-}
  exec 3<>/dev/tcp/127.0.0.1/8083
  printf '%s %s HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s' \
    "$method" "$path" "${#body}" "$body" >&3
  cat <&3
  exec 3>&-
}
