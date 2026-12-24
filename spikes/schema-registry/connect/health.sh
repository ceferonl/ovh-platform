#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Healthy when both connectors and their tasks run.
set -euo pipefail
source /usr/local/lib/hhs-kafka-connect/rest.sh
for name in hr-cdc-inline hr-cdc-registry; do
  status=$(connect_rest GET "/connectors/$name/status")
  running=$(grep -o '"state":"RUNNING"' <<<"$status" | wc -l)
  [ "$running" -ge 2 ]
done
