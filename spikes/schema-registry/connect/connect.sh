#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Create the topics, start Kafka Connect and put the two Debezium connectors of spike #166.
# With the argument `break` it only adds a third connector, hr-cdc-registry-break, to the running worker.
# hr-cdc-inline keeps the JsonConverter of the demo. hr-cdc-registry writes through Apicurio.
set -euo pipefail
source /usr/local/lib/hhs-kafka-connect/rest.sh

topics=/opt/kafka/bin/kafka-topics.sh
for prefix in inline registry; do
  for table in employee contract; do
    "$topics" --bootstrap-server kafka:9092 --create --if-not-exists \
      --topic "$prefix.public.$table" --partitions 1 --replication-factor 1
  done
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
key.converter.schemas.enable=true
value.converter.schemas.enable=true
plugin.path=/opt/kafka/plugins
listeners=http://127.0.0.1:8083
config.providers=env
config.providers.env.class=org.apache.kafka.common.config.provider.EnvVarConfigProvider
PROPS

# One connector config per prefix. The base part is the same for all connectors.
# The publication and the slot are named after $3 and read $4 tables, by default the prefix and both tables.
connector_config() {
  local prefix=$1 extra=${2:-} resource=${3:-$1} tables=${4:-public.employee,public.contract}
  cat <<JSON
{
  "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
  "database.hostname": "hr-source",
  "database.port": "5432",
  "database.dbname": "hr",
  "database.user": "hr",
  "database.password": "\${env:HR_SOURCE_PASSWORD}",
  "topic.prefix": "$prefix",
  "plugin.name": "pgoutput",
  "publication.name": "hr_cdc_$resource",
  "publication.autocreate.mode": "disabled",
  "slot.name": "hr_cdc_$resource",
  "table.include.list": "$tables",
  "tombstones.on.delete": "false",
  "decimal.handling.mode": "precise"$extra
}
JSON
}

# The Confluent converter puts the schema ID in a 5-byte prefix of the value.
# The ccompat/v7 API of Apicurio serves the Confluent schema registry protocol.
registry_url=http://registry:8080/apis/ccompat/v7
registry_converters=$(cat <<JSON
,
  "key.converter": "io.confluent.connect.json.JsonSchemaConverter",
  "key.converter.schema.registry.url": "$registry_url",
  "key.converter.auto.register.schemas": "true",
  "value.converter": "io.confluent.connect.json.JsonSchemaConverter",
  "value.converter.schema.registry.url": "$registry_url",
  "value.converter.auto.register.schemas": "true"
JSON
)

# REGISTRY_SPIKE_MODE=closed makes the converter write object schemas with additionalProperties=false.
if [[ ${REGISTRY_SPIKE_MODE:-full} == closed ]]; then
  registry_converters+=$(cat <<JSON
,
  "key.converter.object.additional.properties": "false",
  "value.converter.object.additional.properties": "false"
JSON
)
fi

put_connector() {
  local name=$1 body=$2
  until response=$(connect_rest PUT "/connectors/$name/config" "$body" 2>/dev/null) \
    && [[ $response == "HTTP/1.1 20"* ]]; do
    [[ -z ${worker:-} ]] || kill -0 "$worker" 2>/dev/null || exit 1
    sleep 2
  done
  echo "connector $name is set"
}

# `connect.sh break` runs in the running container: it adds the third connector and exits.
if [[ ${1:-} == break ]]; then
  "$topics" --bootstrap-server kafka:9092 --create --if-not-exists \
    --topic registrybreak.public.contract --partitions 1 --replication-factor 1
  put_connector hr-cdc-registry-break \
    "$(connector_config registrybreak "$registry_converters" registry_break public.contract)"
  exit 0
fi

/opt/kafka/bin/connect-distributed.sh "$props" &
worker=$!
trap 'kill -TERM "$worker"' TERM INT
put_connector hr-cdc-inline "$(connector_config inline)"
put_connector hr-cdc-registry "$(connector_config registry "$registry_converters")"
wait "$worker"
