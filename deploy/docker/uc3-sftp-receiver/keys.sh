#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Write the public halves of the demo SFTP keys: known_hosts for the client and
# authorized_keys for the server. Every run overwrites both files.
set -eu

: "${UC3_SFTP_HOST_PRIVATE_KEY:?UC3_SFTP_HOST_PRIVATE_KEY is not set}"
: "${UC3_SFTP_CLIENT_PRIVATE_KEY:?UC3_SFTP_CLIENT_PRIVATE_KEY is not set}"

umask 077
work=$(mktemp -d /tmp/uc3-keys.XXXXXX)
trap 'rm -rf "$work"' EXIT

decode_key() {
  printf '%s' "$1" | base64 -d > "$2" || { echo "keys.sh: $3 is not valid base64" >&2; exit 1; }
  [ -s "$2" ] || { echo "keys.sh: $3 is empty" >&2; exit 1; }
  chmod 600 "$2"
}

public_key() {
  full=$(ssh-keygen -y -f "$1") || { echo "keys.sh: $2 is not a valid private key" >&2; exit 1; }
  key=$(printf '%s' "$full" | cut -d' ' -f1,2)
  [ -n "$key" ] || { echo "keys.sh: $2 gives an empty public key" >&2; exit 1; }
  printf '%s' "$key"
}

decode_key "$UC3_SFTP_HOST_PRIVATE_KEY" "$work/host" UC3_SFTP_HOST_PRIVATE_KEY
decode_key "$UC3_SFTP_CLIENT_PRIVATE_KEY" "$work/client" UC3_SFTP_CLIENT_PRIVATE_KEY

host_pub=$(public_key "$work/host" UC3_SFTP_HOST_PRIVATE_KEY)
client_pub=$(public_key "$work/client" UC3_SFTP_CLIENT_PRIVATE_KEY)

printf '[uc3-sftp-receiver]:2222 %s\n' "$host_pub" > /out/client/known_hosts
printf '%s\n' "$client_pub" > /out/server/authorized_keys
chmod 600 /out/client/known_hosts /out/server/authorized_keys
echo "keys.sh: wrote known_hosts and authorized_keys"
