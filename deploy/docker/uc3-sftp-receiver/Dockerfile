# SPDX-License-Identifier: MPL-2.0
# Demo SFTP receiver for the UC3 delivery route. sshd runs as 65532, with internal-sftp only.
# The same image runs the key init (keys.sh) and the receiver (entrypoint.sh).
FROM dhi.io/alpine-base:3.23-dev@sha256:c3a634f2f7fbaa2bb44d233688828a59d082beff94d469e6c8f1db1f7af53cfe

RUN apk add --no-cache openssh-server openssh-keygen \
    && (awk -F: '$3 == 65532 {print $1}' /etc/passwd | xargs -r -n1 deluser) \
    && (awk -F: '$3 == 65532 {print $1}' /etc/group | xargs -r -n1 delgroup) \
    && addgroup -g 65532 uc3 \
    && adduser -D -H -u 65532 -G uc3 -h /srv/sftp -s /sbin/nologin uc3 \
    && passwd -u uc3 \
    && mkdir -p /srv/sftp /out/client /out/server \
    && chown 65532:65532 /srv/sftp /out/client /out/server \
    && chmod 700 /srv/sftp /out/client /out/server

COPY sshd_config /etc/ssh/uc3_sshd_config
COPY --chmod=755 entrypoint.sh /usr/local/bin/entrypoint.sh
COPY --chmod=755 keys.sh /usr/local/bin/keys.sh

USER 65532
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
