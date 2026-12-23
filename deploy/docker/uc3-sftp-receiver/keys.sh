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

printf '%s' "$UC3_SFTP_HOST_PRIVATE_KEY" | base64 -d > "$work/host"
printf '%s' "$UC3_SFTP_CLIENT_PRIVATE_KEY" | base64 -d > "$work/client"
chmod 600 "$work/host" "$work/client"

host_pub=$(ssh-keygen -y -f "$work/host" | cut -d' ' -f1,2)
client_pub=$(ssh-keygen -y -f "$work/client" | cut -d' ' -f1,2)

printf '[uc3-sftp-receiver]:2222 %s\n' "$host_pub" > /out/client/known_hosts
printf '%s\n' "$client_pub" > /out/server/authorized_keys
chmod 600 /out/client/known_hosts /out/server/authorized_keys
echo "keys.sh: wrote known_hosts and authorized_keys"
