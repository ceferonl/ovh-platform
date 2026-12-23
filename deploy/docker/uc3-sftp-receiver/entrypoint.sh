#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Start the demo SFTP receiver as 65532. Wait for the key init, then write the host key and run sshd.
set -eu

: "${UC3_SFTP_HOST_PRIVATE_KEY:?UC3_SFTP_HOST_PRIVATE_KEY is not set}"

until [ -f /run/uc3-server-keys/authorized_keys ]; do
  sleep 1
done

umask 077
mkdir -p /tmp/ssh /srv/sftp/upload/hr
printf '%s' "$UC3_SFTP_HOST_PRIVATE_KEY" | base64 -d > /tmp/ssh/ssh_host_ed25519_key
chmod 600 /tmp/ssh/ssh_host_ed25519_key

exec /usr/sbin/sshd -D -e -f /etc/ssh/uc3_sshd_config
