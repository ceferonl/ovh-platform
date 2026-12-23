#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Create the topics, start Kafka Connect and put the Debezium connector of spike #247.
# It differs from the demo in two settings: numeric as string, and no SASL.
# Flink's debezium-json format also needs REPLICA IDENTITY FULL, see sql/source.sql.
set -euo pipefail
source /usr/local/lib/hhs-kafka-connect/rest.sh

topics=/opt/kafka/bin/kafka-topics.sh
for table in employee contract; do
  "$topics" --bootstrap-server kafka:9092 --create --if-not-exists \
    --topic "hr-cdc.public.$table" --partitions 1 --replication-factor 1
done

props=/tmp/connect.properties
cat > "$props" <<PROPS
bootstrap.servers=kafka:9092
group.id=hr-cdc-connect
config.storage.topic=hr-cdc.connect-configs
offset.storage.topic=hr-cdc.connect-offsets
status.storage.topic=hr-cdc.connect-status
config.storage.replication.factor=1
offset.storage.replication.factor=1
status.storage.replication.factor=1
key.converter=org.apache.kafka.connect.json.JsonConverter
value.converter=org.apache.kafka.connect.json.JsonConverter
plugin.path=/opt/kafka/plugins
listeners=http://127.0.0.1:8083
config.providers=env
config.providers.env.class=org.apache.kafka.common.config.provider.EnvVarConfigProvider
PROPS

connector='{
  "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
  "database.hostname": "hr-source",
  "database.port": "5432",
  "database.dbname": "hr",
  "database.user": "hr",
  "database.password": "${env:HR_SOURCE_PASSWORD}",
  "topic.prefix": "hr-cdc",
  "plugin.name": "pgoutput",
  "publication.name": "hr_cdc",
  "publication.autocreate.mode": "disabled",
  "slot.name": "hr_cdc",
  "table.include.list": "public.employee,public.contract",
  "tombstones.on.delete": "false",
  "decimal.handling.mode": "string"
}'

/opt/kafka/bin/connect-distributed.sh "$props" &
worker=$!
trap 'kill -TERM "$worker"' TERM INT
until response=$(connect_rest PUT /connectors/hr-source-cdc/config "$connector" 2>/dev/null) \
  && [[ $response == "HTTP/1.1 20"* ]]; do
  kill -0 "$worker" 2>/dev/null || exit 1
  sleep 2
done
echo "connector hr-source-cdc is set"
wait "$worker"
