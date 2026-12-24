# SPDX-License-Identifier: MPL-2.0
# Kafka Connect of spike #166: Debezium as in the demo, plus the Confluent JSON Schema converter.
# The compose file mounts rest.sh of the demo and the spike scripts.
FROM dhi.io/python:3.13-dev@sha256:5e3256de9b2752db25f3432b7be761cef508fe97e70fed6184bc528100ace7ea AS plugins

# renovate: datasource=maven depName=io.debezium:debezium-connector-postgres
ARG DEBEZIUM_VERSION=3.8.0.Final
# The checksum is the .sha256 file next to the tarball. Renovate does not update it.
ADD --checksum=sha256:2c06bbc7e25dda9c7abcd260fff326896a8b6f54b7e7a77beb1867cd27649346 https://repo1.maven.org/maven2/io/debezium/debezium-connector-postgres/${DEBEZIUM_VERSION}/debezium-connector-postgres-${DEBEZIUM_VERSION}-plugin.tar.gz /tmp/debezium-plugin.tar.gz
# The checksum was computed from the downloaded zip on 2026-12-23.
ADD --checksum=sha256:4e6801498174d0b422795349990f877cdff84b16c2b4afbd325103d743d52c8e https://hub-downloads.confluent.io/api/plugins/confluentinc/kafka-connect-json-schema-converter/versions/8.4.1/confluentinc-kafka-connect-json-schema-converter-8.4.1.zip /tmp/json-schema-converter.zip
# The image has no gzip or unzip, so Python unpacks both archives.
RUN python3 -m tarfile --filter data -e /tmp/debezium-plugin.tar.gz /tmp/plugins \
    && python3 -m zipfile -e /tmp/json-schema-converter.zip /tmp/plugins/

FROM dhi.io/kafka:4.4.0@sha256:2d5d8599f091fb056fb890d3fec0c006c3b181e48a2d550c1adcbe67518c5a57

COPY --from=plugins /tmp/plugins/debezium-connector-postgres /opt/kafka/plugins/debezium-connector-postgres
COPY --from=plugins /tmp/plugins/confluentinc-kafka-connect-json-schema-converter-8.4.1/lib /opt/kafka/plugins/json-schema-converter
