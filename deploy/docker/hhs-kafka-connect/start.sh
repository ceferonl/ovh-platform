#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Write the worker config, start Kafka Connect and put the Debezium connector for the HR source.
set -euo pipefail
source /usr/local/lib/hhs-kafka-connect/rest.sh
source /usr/local/lib/hhs-kafka-connect/wait.sh

jaas="org.apache.kafka.common.security.plain.PlainLoginModule required username=\"cdc-connect\" password=\"${KAFKA_CDC_CONNECT_PASSWORD:?}\";"
props=/tmp/connect.properties
{
  echo "bootstrap.servers=kafka:9092"
  for prefix in "" "producer." "consumer." "admin."; do
    echo "${prefix}security.protocol=SASL_PLAINTEXT"
    echo "${prefix}sasl.mechanism=PLAIN"
    echo "${prefix}sasl.jaas.config=${jaas}"
  done
  echo "group.id=hr-cdc-connect"
  for name in config offset status; do
    plural=$name
    [ "$name" = config ] && plural=configs
    [ "$name" = offset ] && plural=offsets
    echo "${name}.storage.topic=hr-cdc.connect-${plural}"
    echo "${name}.storage.replication.factor=1"
  done
  echo "key.converter=org.apache.kafka.connect.json.JsonConverter"
  echo "value.converter=org.apache.kafka.connect.json.JsonConverter"
  echo "key.converter.schemas.enable=true"
  echo "value.converter.schemas.enable=true"
  echo "plugin.path=/opt/kafka/plugins"
  echo "listeners=http://127.0.0.1:8083"
  # The connector config names its password as ${env:...}, so the config topic holds no secret.
  echo "config.providers=env"
  echo "config.providers.env.class=org.apache.kafka.common.config.provider.EnvVarConfigProvider"
} > "$props"

connector='{
  "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
  "database.hostname": "hr-source",
  "database.port": "5432",
  "database.dbname": "hr",
  "database.user": "hr_cdc",
  "database.password": "${env:HR_SOURCE_CDC_PASSWORD}",
  "topic.prefix": "hr-cdc",
  "plugin.name": "pgoutput",
  "publication.name": "hr_cdc",
  "publication.autocreate.mode": "disabled",
  "slot.name": "hr_cdc",
  "table.include.list": "public.organisation_unit,public.employee,public.contract",
  "snapshot.mode": "when_needed",
  "tombstones.on.delete": "false",
  "decimal.handling.mode": "precise"
}'

# The worker exits when it may not read its own topics, so wait for the ACLs of kafka-init.
trap 'exit 143' TERM INT
echo "kafka-connect: waiting for the ACLs of cdc-connect"
if ! wait_until 180 timeout 30 /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:9092 \
  --command-config "$props" --describe --topic hr-cdc.connect-offsets; then
  echo "kafka-connect: cdc-connect cannot describe hr-cdc.connect-offsets after 180 seconds" >&2
  exit 1
fi

/opt/kafka/bin/connect-distributed.sh "$props" &
worker=$!
trap 'kill -TERM "$worker"' TERM INT

# PUT is idempotent: it creates the connector or updates its config.
until response=$(connect_rest PUT /connectors/hr-source-cdc/config "$connector" 2>/dev/null) \
  && [[ $response == "HTTP/1.1 20"* ]]; do
  kill -0 "$worker" 2>/dev/null || exit 1
  sleep 2
done
echo "kafka-connect: connector hr-source-cdc is set"

# A signal ends the first wait early; wait again until the worker has shut down.
set +e
wait "$worker"
status=$?
while kill -0 "$worker" 2>/dev/null; do
  wait "$worker"
  status=$?
done
exit "$status"
