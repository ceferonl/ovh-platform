#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Write the worker config, start Kafka Connect and put the Debezium connector for the HR source.
set -euo pipefail
source /usr/local/lib/kafka-connect/rest.sh
source /usr/local/lib/kafka-connect/wait.sh
source /usr/local/lib/kafka-connect/connect-config.sh

props=/tmp/connect.properties
worker_config >"$props"
connector=$(connector_config)
topic=$(wait_topic)

# The worker exits when it may not read its own topics, so wait for the ACLs of kafka-init.
# An empty topic skips the wait, for a Kafka where the worker creates its own topics.
trap 'exit 143' TERM INT
if [ -n "$topic" ]; then
  echo "kafka-connect: waiting for the ACLs of cdc-connect"
  if ! wait_until 180 timeout 30 /opt/kafka/bin/kafka-topics.sh --bootstrap-server "$KAFKA_BOOTSTRAP_SERVERS" \
    --command-config "$props" --describe --topic "$topic"; then
    echo "kafka-connect: cdc-connect cannot describe ${topic} after 180 seconds" >&2
    exit 1
  fi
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
