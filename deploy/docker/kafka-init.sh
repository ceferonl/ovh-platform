#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Create the topics and ACLs of the platform on the Kafka broker, as admin.
# Every step is idempotent, so the script runs again after each start.
set -euo pipefail

config=/tmp/admin.properties
cat > "$config" <<PROPS
security.protocol=SASL_PLAINTEXT
sasl.mechanism=PLAIN
sasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required username="admin" password="${KAFKA_ADMIN_PASSWORD}";
PROPS
bin=/opt/kafka/bin
server=kafka:9092

topic() {
  "$bin/kafka-topics.sh" --bootstrap-server "$server" --command-config "$config" \
    --create --if-not-exists --partitions 1 --replication-factor 1 "$@"
}
acl() {
  "$bin/kafka-acls.sh" --bootstrap-server "$server" --command-config "$config" --add "$@" >/dev/null
}

# Pad D: Debezium change topics, kept forever so bronze can be rebuilt, and the
# internal topics of Kafka Connect. All topics exist before any ACL, so Connect
# never starts against a missing topic.
for table in organisation_unit employee contract; do
  topic --topic "hr-cdc.public.$table" --config cleanup.policy=delete --config retention.ms=-1
done
for name in configs offsets status; do
  topic --topic "hr-cdc.connect-$name" --config cleanup.policy=compact
done

# Pad A: one CloudEvent per gold materialization, see docs/architecture/integration.md.
topic --topic srdp.gold.materialized --config cleanup.policy=delete \
  --config retention.ms=604800000 --config retention.bytes=67108864 \
  --config segment.ms=86400000 --config segment.bytes=16777216

# SOAP integration (#103): the events topic and its dead-letter topic.
topic --topic srdp.hr.contract.changed --config cleanup.policy=delete \
  --config retention.ms=604800000 --config retention.bytes=67108864
topic --topic srdp.hr.contract.changed.dlt --config cleanup.policy=delete \
  --config retention.ms=604800000 --config retention.bytes=67108864

# UC3 (#98): the dead-letter topic and the delivery events.
topic --topic srdp.uc3.dlt --config cleanup.policy=delete \
  --config retention.ms=2592000000 --config retention.bytes=67108864 --config segment.ms=86400000
topic --topic srdp.uc3.delivered --config cleanup.policy=delete \
  --config retention.ms=604800000 --config retention.bytes=67108864 \
  --config segment.ms=86400000 --config segment.bytes=16777216

# The topic ACL comes last: start.sh of Kafka Connect waits for it.
acl --allow-principal User:cdc-connect --operation All --group hr-cdc-connect
acl --allow-principal User:cdc-connect --operation All --topic hr-cdc. --resource-pattern-type prefixed
acl --allow-principal User:cdc-reader --operation Read --operation Describe \
  --topic hr-cdc.public. --resource-pattern-type prefixed
acl --allow-principal User:cdc-reader --operation Read --group hr-cdc-bronze
acl --allow-principal User:publisher --operation Write --operation Describe \
  --topic srdp.gold.materialized
acl --allow-principal User:subscriber --operation Read --operation Describe \
  --topic srdp.gold.materialized
acl --allow-principal User:subscriber --operation Read --group gold-event-listener

# SOAP integration (#103): camel-soap only writes, an idempotent producer needs no
# more than Write and Describe.
acl --allow-principal User:camel-soap --operation Write --operation Describe --topic srdp.hr.contract.changed
acl --allow-principal User:camel-soap --operation Write --operation Describe --topic srdp.hr.contract.changed.dlt

# UC3 (#98): uc3 reads gold events, dead-letters and replays, and writes delivery
# events. lineage (the delivery sensor of Dagster) only reads them.
acl --allow-principal User:uc3 --operation Read --operation Describe --topic srdp.gold.materialized
acl --allow-principal User:uc3 --operation Read --group uc3-hr-csv-delivery
acl --allow-principal User:uc3 --operation Read --operation Write --operation Describe --topic srdp.uc3.dlt
acl --allow-principal User:uc3 --operation Write --operation Describe --topic srdp.uc3.delivered
acl --allow-principal User:uc3 --operation Read --group uc3-replay
acl --allow-principal User:lineage --operation Read --operation Describe --topic srdp.uc3.delivered
acl --allow-principal User:lineage --operation Read --group uc3-delivery-sensor

echo "kafka-init: topics and ACLs are set"
