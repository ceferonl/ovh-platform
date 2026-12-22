#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Create the topics of spike #95. Safe to run twice.
set -euo pipefail
for topic in srdp.gold.materialized srdp.gold.materialized.dlt; do
  /opt/kafka/bin/kafka-topics.sh --bootstrap-server "$BOOTSTRAP" --create --if-not-exists \
    --topic "$topic" --partitions 1 --replication-factor 1
done
