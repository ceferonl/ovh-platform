# SPDX-License-Identifier: MPL-2.0
# Flink 2.3.1 with the Kafka, Iceberg and OpenLineage jars. The Iceberg catalog
# factory needs the Hadoop client classes, also for a REST catalog.
FROM dhi.io/python:3.13-dev@sha256:5e3256de9b2752db25f3432b7be761cef508fe97e70fed6184bc528100ace7ea AS jars

ADD --checksum=sha256:c79bbee8792b1115c321e4be99fab3fb36db0bf8fa2bba24b481e6da14416de3 https://repo1.maven.org/maven2/org/apache/iceberg/iceberg-flink-runtime-2.3/1.12.0/iceberg-flink-runtime-2.3-1.12.0.jar /jars/
ADD --checksum=sha256:dd7e49ffa4ac9b215bed846581991259e3aec9bb2fa08d6cec029c46cd66d957 https://repo1.maven.org/maven2/org/apache/iceberg/iceberg-aws-bundle/1.12.0/iceberg-aws-bundle-1.12.0.jar /jars/
ADD --checksum=sha256:08630bfc4bf1e82cf8d65fbdb04a97967216fc44acd4215708f9a5256fd2928a https://repo1.maven.org/maven2/org/apache/flink/flink-sql-connector-kafka/5.1.0-2.3/flink-sql-connector-kafka-5.1.0-2.3.jar /jars/
ADD --checksum=sha256:991a73cee4f42aefab618a99463de6620408295920eaa2801954ec4752b3c73e https://repo1.maven.org/maven2/io/openlineage/openlineage-flink/1.56.0/openlineage-flink-1.56.0.jar /jars/
ADD --checksum=sha256:6443332781f26a7199009d9517cd1eb013fbf54ca1c9759a2a9e487542b1d52a https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-client-api/3.4.3/hadoop-client-api-3.4.3.jar /jars/
ADD --checksum=sha256:bd20267b0555766ae84697dd888f074ca326d8e2ec3c0008928a6ac2966c67de https://repo1.maven.org/maven2/org/apache/hadoop/hadoop-client-runtime/3.4.3/hadoop-client-runtime-3.4.3.jar /jars/
RUN chmod 0644 /jars/*.jar && mkdir /checkpoints

FROM dhi.io/flink:2.3@sha256:6db473019a42e2d8c654ed2d00c7896b6d48a2c473d60170ef0f110effed4ba7 AS flink

FROM flink

COPY --from=jars /jars/ /opt/flink/lib/
COPY --from=jars --chown=9999:9999 /checkpoints /checkpoints
# The entrypoint writes FLINK_PROPERTIES into this file, but root owns it in the hardened image.
COPY --from=flink --chown=9999:9999 /opt/flink/conf/config.yaml /opt/flink/conf/config.yaml
