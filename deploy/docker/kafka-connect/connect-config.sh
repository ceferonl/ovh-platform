# shellcheck shell=bash
# SPDX-License-Identifier: MPL-2.0
# The config of the Kafka Connect worker and of the HR connector, from the environment.
# Without extra variables it is the config of the Compose stack.
: "${KAFKA_BOOTSTRAP_SERVERS:=kafka:9092}"
kafka_keystore=/tmp/kafka-keystore.pem

# client_security <line...>: print the lines for the worker and for its producer, consumer and admin client.
client_security() {
  local prefix
  for prefix in "" "producer." "consumer." "admin."; do
    printf '%s\n' "${@/#/$prefix}"
  done
}

# worker_config: print the properties of the worker. With SSL it also writes the keystore,
# because Kafka reads the key and the certificate from one PEM file.
worker_config() {
  local protocol=${KAFKA_SECURITY_PROTOCOL:-SASL_PLAINTEXT} name plural
  echo "bootstrap.servers=${KAFKA_BOOTSTRAP_SERVERS}"
  case $protocol in
    SASL_PLAINTEXT)
      client_security "security.protocol=SASL_PLAINTEXT" "sasl.mechanism=PLAIN" \
        "sasl.jaas.config=org.apache.kafka.common.security.plain.PlainLoginModule required username=\"cdc-connect\" password=\"${KAFKA_CDC_CONNECT_PASSWORD:?}\";"
      ;;
    SSL)
      : "${KAFKA_SSL_CA_LOCATION:?}" "${KAFKA_SSL_CERTIFICATE_LOCATION:?}" "${KAFKA_SSL_KEY_LOCATION:?}"
      # The echo separates the two PEM blocks when the key file ends without a newline.
      (
        umask 077
        rm -f "$kafka_keystore"
        { cat "$KAFKA_SSL_KEY_LOCATION" && echo && cat "$KAFKA_SSL_CERTIFICATE_LOCATION"; } >"$kafka_keystore"
      ) || return 1
      client_security "security.protocol=SSL" \
        "ssl.keystore.type=PEM" "ssl.keystore.location=${kafka_keystore}" \
        "ssl.truststore.type=PEM" "ssl.truststore.location=${KAFKA_SSL_CA_LOCATION}"
      ;;
    *)
      echo "kafka-connect: KAFKA_SECURITY_PROTOCOL is ${protocol}, use SASL_PLAINTEXT or SSL" >&2
      return 1
      ;;
  esac
  echo "group.id=hr-cdc-connect"
  for name in config offset status; do
    plural=$name
    [ "$name" = config ] && plural=configs
    [ "$name" = offset ] && plural=offsets
    echo "${name}.storage.topic=hr-cdc.connect-${plural}"
    echo "${name}.storage.replication.factor=${KAFKA_CONNECT_REPLICATION_FACTOR:-1}"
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
}

# connector_config: print the JSON config of the Debezium connector for the HR source.
connector_config() {
  local tls=""
  if [ -n "${HR_SOURCE_SSLMODE:-}" ]; then
    tls="
  \"database.sslmode\": \"${HR_SOURCE_SSLMODE}\",
  \"database.sslrootcert\": \"${HR_SOURCE_SSLROOTCERT:?}\","
  fi
  cat <<EOF
{
  "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
  "database.hostname": "${HR_SOURCE_HOST:-hr-source}",
  "database.port": "${HR_SOURCE_PORT:-5432}",
  "database.dbname": "${HR_SOURCE_DB:-hr}",${tls}
  "database.user": "hr_cdc",
  "database.password": "\${env:HR_SOURCE_CDC_PASSWORD}",
  "topic.prefix": "hr-cdc",
  "plugin.name": "pgoutput",
  "publication.name": "hr_cdc",
  "publication.autocreate.mode": "disabled",
  "slot.name": "hr_cdc",
  "table.include.list": "public.organisation_unit,public.employee,public.contract",
  "snapshot.mode": "when_needed",
  "tombstones.on.delete": "false",
  "decimal.handling.mode": "precise"
}
EOF
}

# wait_topic: print the topic whose ACL start.sh waits for. An empty variable means no wait.
wait_topic() {
  echo "${KAFKA_CONNECT_WAIT_TOPIC-hr-cdc.connect-offsets}"
}
