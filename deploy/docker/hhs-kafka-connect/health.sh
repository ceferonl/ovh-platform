#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Healthy when the connector and its one task run.
set -euo pipefail
source /usr/local/lib/hhs-kafka-connect/rest.sh
status=$(connect_rest GET /connectors/hr-source-cdc/status)
running=$(grep -o '"state":"RUNNING"' <<<"$status" | wc -l)
[ "$running" -ge 2 ]
