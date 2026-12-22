#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Create the topics and ACLs of the HHs demo on the Kafka broker, as admin.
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
  topic --topic "hr-cdc.public.$table" --config retention.ms=-1
done
for name in configs offsets status; do
  topic --topic "hr-cdc.connect-$name" --config cleanup.policy=compact
done

# The topic ACL comes last: start.sh of Kafka Connect waits for it.
acl --allow-principal User:cdc-connect --operation All --group hr-cdc-connect
acl --allow-principal User:cdc-connect --operation All --topic hr-cdc. --resource-pattern-type prefixed
acl --allow-principal User:cdc-reader --operation Read --operation Describe \
  --topic hr-cdc.public. --resource-pattern-type prefixed
acl --allow-principal User:cdc-reader --operation Read --group hr-cdc-bronze

echo "kafka-init: topics and ACLs are set"
