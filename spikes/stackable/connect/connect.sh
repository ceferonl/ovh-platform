#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Create the topics, start Kafka Connect and put the Debezium connector hr-cdc-stackable of spike #176.
# Reads KAFKA_BOOTSTRAP and HR_SOURCE_PASSWORD. Every topic has replication factor 3 and min.insync.replicas=2.
set -euo pipefail
source /usr/local/lib/hhs-kafka-connect/rest.sh

topics=/opt/kafka/bin/kafka-topics.sh
create_topic() {
  "$topics" --bootstrap-server "$KAFKA_BOOTSTRAP" --create --if-not-exists \
    --topic "$1" --partitions 1 --replication-factor 3 \
    --config min.insync.replicas=2 "${@:2}"
}
create_topic stackable.public.employee
for storage in configs offsets status; do
  create_topic "hr-cdc.connect-$storage" --config cleanup.policy=compact
done

props=/tmp/connect.properties
cat > "$props" <<PROPS
bootstrap.servers=$KAFKA_BOOTSTRAP
group.id=hr-cdc-connect
config.storage.topic=hr-cdc.connect-configs
offset.storage.topic=hr-cdc.connect-offsets
status.storage.topic=hr-cdc.connect-status
config.storage.replication.factor=3
offset.storage.replication.factor=3
status.storage.replication.factor=3
key.converter=org.apache.kafka.connect.json.JsonConverter
value.converter=org.apache.kafka.connect.json.JsonConverter
key.converter.schemas.enable=true
value.converter.schemas.enable=true
plugin.path=/opt/kafka/plugins
listeners=http://127.0.0.1:8083
config.providers=env
config.providers.env.class=org.apache.kafka.common.config.provider.EnvVarConfigProvider
PROPS

connector_config() {
  cat <<JSON
{
  "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
  "database.hostname": "hr-source",
  "database.port": "5432",
  "database.dbname": "hr",
  "database.user": "hr",
  "database.password": "\${env:HR_SOURCE_PASSWORD}",
  "topic.prefix": "stackable",
  "plugin.name": "pgoutput",
  "publication.name": "hr_cdc_stackable",
  "publication.autocreate.mode": "filtered",
  "slot.name": "hr_cdc_stackable",
  "table.include.list": "public.employee",
  "tombstones.on.delete": "false",
  "decimal.handling.mode": "precise"
}
JSON
}

put_connector() {
  local name=$1 body=$2
  until response=$(connect_rest PUT "/connectors/$name/config" "$body" 2>/dev/null) \
    && [[ $response == "HTTP/1.1 20"* ]]; do
    kill -0 "$worker" 2>/dev/null || exit 1
    sleep 2
  done
  echo "connector $name is set"
}

/opt/kafka/bin/connect-distributed.sh "$props" &
worker=$!
trap 'kill -TERM "$worker"' TERM INT
put_connector hr-cdc-stackable "$(connector_config)"
wait "$worker"
