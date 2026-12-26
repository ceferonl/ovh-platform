# SPDX-License-Identifier: MPL-2.0
# Kafka Connect on the hardened Kafka image, with the Debezium Postgres connector.
# The plugin tarball comes from Maven Central and runs on the same Kafka 4.4.0 libraries.
FROM dhi.io/python:3.13-dev@sha256:5e3256de9b2752db25f3432b7be761cef508fe97e70fed6184bc528100ace7ea AS debezium

# renovate: datasource=maven depName=io.debezium:debezium-connector-postgres
ARG DEBEZIUM_VERSION=3.8.0.Final
# The checksum is the .sha256 file next to the tarball. Renovate does not update it.
ADD --checksum=sha256:2c06bbc7e25dda9c7abcd260fff326896a8b6f54b7e7a77beb1867cd27649346 https://repo1.maven.org/maven2/io/debezium/debezium-connector-postgres/${DEBEZIUM_VERSION}/debezium-connector-postgres-${DEBEZIUM_VERSION}-plugin.tar.gz /tmp/debezium-plugin.tar.gz
# The image has no gzip, so Python unpacks the tarball.
RUN python3 -m tarfile --filter data -e /tmp/debezium-plugin.tar.gz /tmp/plugins

FROM dhi.io/kafka:4.4.0@sha256:2d5d8599f091fb056fb890d3fec0c006c3b181e48a2d550c1adcbe67518c5a57

COPY --from=debezium /tmp/plugins/debezium-connector-postgres /opt/kafka/plugins/debezium-connector-postgres
COPY rest.sh wait.sh connect-config.sh start.sh health.sh /usr/local/lib/kafka-connect/

ENTRYPOINT ["bash", "/usr/local/lib/kafka-connect/start.sh"]
