# SPDX-License-Identifier: MPL-2.0
# Kafka Connect on the hardened Kafka image, with the Debezium Postgres connector.
# The Debezium image only supplies the plugin; it runs on the same Kafka 4.4.0 libraries.
FROM quay.io/debezium/connect:3.8.0.Final@sha256:314d9f8affeb0511bcee6266b3d09159af6123b579b91ba9483c7da71e4212db AS debezium

FROM dhi.io/kafka:4.4.0@sha256:2d5d8599f091fb056fb890d3fec0c006c3b181e48a2d550c1adcbe67518c5a57

COPY --from=debezium /kafka/connect/debezium-connector-postgres /opt/kafka/plugins/debezium-connector-postgres
COPY rest.sh wait.sh start.sh health.sh /usr/local/lib/hhs-kafka-connect/

ENTRYPOINT ["bash", "/usr/local/lib/hhs-kafka-connect/start.sh"]
