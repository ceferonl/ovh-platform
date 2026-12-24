#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Spike #176: Stackable on its own kind cluster. Start it through `just spike-stackable-run`.
# Reads STACKABLE_SPIKE_KUBECONFIG, STACKABLE_SPIKE_RELEASE, STACKABLE_SPIKE_KIND_IMAGE and STACKABLE_SPIKE_SECRETS.
set -euo pipefail

CLUSTER=srdp-stackable-spike
NAMESPACE=stackable-spike
CONNECT_IMAGE=localhost/stackable-spike/connect:dev
POSTGRES_IMAGE=dhi.io/postgres:18-alpine@sha256:8bffc47fc01fbad9a7346bb6ec483363bbf1731bf21e2981e4f18630a10bac75
POSTGRES_LOCAL_IMAGE=localhost/stackable-spike/postgres:18-alpine
KAFKA_BOOTSTRAP=spike-kafka-broker-default-bootstrap:9092
SOURCE_EMPLOYEE_ROWS=3
FAILOVER_ROWS=3
FAILOVER_TOPIC=stackable.public.employee
KAFKA_BROKERS="spike-kafka-broker-default-0 spike-kafka-broker-default-1 spike-kafka-broker-default-2"
OUTAGE_WAIT_TRIES=60
ISR_WAIT_TRIES=60
CGROUP_CONTROLLERS=/sys/fs/cgroup/user.slice/user-$(id -u).slice/user@$(id -u).service/cgroup.controllers

k() { kubectl --kubeconfig "$STACKABLE_SPIKE_KUBECONFIG" -n "$NAMESPACE" "$@"; }
result() { echo "RESULT $*"; }

# topic_count <topic>: print the number of messages in the topic, the sum of the end offsets of its partitions.
# It asks the broker pod in KAFKA_EXEC_POD, so a caller can pick a broker that still runs.
topic_count() {
	k exec "${KAFKA_EXEC_POD:-spike-kafka-broker-default-0}" -c kafka -- /stackable/kafka/bin/kafka-get-offsets.sh --bootstrap-server "$KAFKA_BOOTSTRAP" --topic "$1" |
		awk -F: '{ total += $3 } END { print total + 0 }'
}

# load_image <tag> <name>: save the image of the host and load it into every node of the spike cluster.
load_image() {
	docker save -o ".data/stackable-spike/$2.tar" "$1"
	kind load image-archive ".data/stackable-spike/$2.tar" --name "$CLUSTER"
}

cmd_up() {
	result cgroup-controllers "$(cat "$CGROUP_CONTROLLERS" 2>/dev/null || echo unknown)"
	kind delete cluster --name "$CLUSTER" --kubeconfig "$STACKABLE_SPIKE_KUBECONFIG" || true
	mkdir -p "$(dirname "$STACKABLE_SPIKE_KUBECONFIG")"
	kind create cluster --name "$CLUSTER" --config spikes/stackable/kind-config.yaml --image "$STACKABLE_SPIKE_KIND_IMAGE" --kubeconfig "$STACKABLE_SPIKE_KUBECONFIG"
	chmod 600 "$STACKABLE_SPIKE_KUBECONFIG"
	kubectl --kubeconfig "$STACKABLE_SPIKE_KUBECONFIG" create namespace "$NAMESPACE"
	local op
	while read -r op; do
		[ -n "$op" ] || continue
		helm --kubeconfig "$STACKABLE_SPIKE_KUBECONFIG" install "$op-operator" "oci://oci.stackable.tech/sdp-charts/$op-operator" --version "$STACKABLE_SPIKE_RELEASE" --wait
	done < spikes/stackable/manifests/operators.txt
	result stackable-release "$STACKABLE_SPIKE_RELEASE"
	result kubernetes-version "$(kubectl --kubeconfig "$STACKABLE_SPIKE_KUBECONFIG" version -o json | jq -r '.serverVersion.gitVersion')"
}

cmd_chain() {
	mkdir -p .data/stackable-spike
	docker pull "$POSTGRES_IMAGE"
	docker tag "$POSTGRES_IMAGE" "$POSTGRES_LOCAL_IMAGE"
	docker build -t "$CONNECT_IMAGE" spikes/stackable/connect
	load_image "$POSTGRES_LOCAL_IMAGE" postgres
	load_image "$CONNECT_IMAGE" connect
	k apply -f spikes/stackable/manifests/kafka.yaml
	env | grep '^STACKABLE_SPIKE_PG_PASSWORD=' | k create secret generic spike-source --from-env-file=/dev/stdin
	k create configmap spike-source-sql --from-file=source.sql=spikes/schema-registry/sql/source.sql
	k create configmap connect-scripts --from-file=deploy/docker/hhs-kafka-connect/rest.sh --from-file=spikes/stackable/connect/connect.sh
	k apply -f spikes/stackable/manifests/source.yaml
	k wait --for=condition=Available --timeout=10m kafkacluster/spike-kafka
	k rollout status deployment/hr-source --timeout=5m
	k exec deploy/hr-source -- psql -U hr -d hr -v ON_ERROR_STOP=1 -f /sql/source.sql
	k apply -f spikes/stackable/manifests/connect.yaml
	k rollout status deployment/connect --timeout=10m
	local tries=0
	until [ "$(topic_count stackable.public.employee)" -ge "$SOURCE_EMPLOYEE_ROWS" ]; do
		tries=$((tries + 1))
		[ "$tries" -lt 60 ] || break
		sleep 2
	done
	result chain-messages "$(topic_count stackable.public.employee)"
}

# failover_error <step> <stderr file>: print the last stderr line of a failed step as a result line.
failover_error() { result failover-error "$1" "$(tail -n 1 "$2" 2>/dev/null)"; }

# partition_field <pod> <Leader|Isr>: print that field of partition 0 of the failover topic, read from the broker in <pod>.
partition_field() {
	k exec "$1" -c kafka -- /stackable/kafka/bin/kafka-topics.sh --describe --bootstrap-server "$KAFKA_BOOTSTRAP" --topic "$FAILOVER_TOPIC" |
		sed -n "/Partition: 0/s/.*$2: \([0-9,]*\).*/\1/p"
}

# broker_pod <node id>: print the broker pod whose node.id is <node id>.
broker_pod() {
	local pod props
	for pod in $KAFKA_BROKERS; do
		props=$(k exec "$pod" -c kafka -- sh -c 'cat /stackable/config/*.properties' 2>/dev/null) || continue
		if grep -qx "node.id=$1" <<<"$props"; then
			echo "$pod"
			return 0
		fi
	done
	return 1
}

# kafka_pod_nodes: print one "<pod> <node>" line for every pod of the spike Kafka cluster.
kafka_pod_nodes() {
	k get pods -l app.kubernetes.io/instance=spike-kafka -o jsonpath='{range .items[*]}{.metadata.name} {.spec.nodeName}{"\n"}{end}'
}

# survivor_broker <node>: print the first broker pod that does not run on <node>.
survivor_broker() {
	kafka_pod_nodes | awk -v node="$1" -v brokers="$KAFKA_BROKERS" 'BEGIN { n = split(brokers, b, " "); for (i = 1; i <= n; i++) want[b[i]] = 1 } want[$1] && $2 != node { print $1; exit }'
}

# wait_isr_size <pod> <size>: wait up to ISR_WAIT_TRIES times 5 s until the ISR has <size> members.
wait_isr_size() {
	local tries=0
	until [ "$(partition_field "$1" Isr | tr ',' '\n' | grep -c .)" -ge "$2" ]; do
		tries=$((tries + 1))
		[ "$tries" -lt "$ISR_WAIT_TRIES" ] || return 0
		sleep 5
	done
}

# read_all_keys <pod>: print how many keyed messages the failover topic holds, read from the start through <pod>.
read_all_keys() {
	{ k exec "$1" -c kafka -- /stackable/kafka/bin/kafka-console-consumer.sh --bootstrap-server "$KAFKA_BOOTSTRAP" --topic "$FAILOVER_TOPIC" --from-beginning --timeout-ms 20000 --property print.key=true 2>/dev/null || true; } | wc -l
}

# cmd_failover: stop the kind node of the partition 0 leader, write during the outage, start the node, report the ISR.
# A failing step prints a failover-error result line and returns 0, so the next step still runs.
cmd_failover() {
	local err leader pod node survivor before tries=0
	err=$(mktemp)
	if ! leader=$(partition_field spike-kafka-broker-default-0 Leader 2>"$err") || [ -z "$leader" ]; then
		failover_error leader "$err"; return 0
	fi
	if ! pod=$(broker_pod "$leader" 2>"$err") || ! node=$(k get pod "$pod" -o jsonpath='{.spec.nodeName}' 2>"$err"); then
		failover_error node "$err"; return 0
	fi
	case "$node" in
	srdp-stackable-spike-worker*) ;;
	*) result failover-error node "refuse to stop '$node', it is no spike worker"; return 0 ;;
	esac
	if ! survivor=$(survivor_broker "$node" 2>"$err") || [ -z "$survivor" ]; then
		failover_error survivor "$err"; return 0
	fi
	result pods-on-stopped-node "$(kafka_pod_nodes 2>/dev/null | awk -v node="$node" '$2 == node { printf "%s ", $1 }')"
	local KAFKA_EXEC_POD=$survivor
	before=$(topic_count "$FAILOVER_TOPIC" 2>"$err") || { failover_error messages-before "$err"; return 0; }
	result leader-before "$pod"
	result messages-before "$before"
	result isr-before "$(partition_field "$survivor" Isr)"
	if ! docker stop "$node" >/dev/null 2>"$err"; then
		failover_error stop "$err"; return 0
	fi
	result stopped-node "$node"
	if ! k exec deploy/hr-source -- psql -U hr -d hr -v ON_ERROR_STOP=1 -c "INSERT INTO employee VALUES ('E9001', 'Uitval', NULL, 'Een', 'active', now()), ('E9002', 'Uitval', NULL, 'Twee', 'active', now()), ('E9003', 'Uitval', NULL, 'Drie', 'active', now())" >/dev/null 2>"$err"; then
		failover_error insert "$err"
	else
		until [ "$(topic_count "$FAILOVER_TOPIC" 2>/dev/null || echo 0)" -ge $((before + FAILOVER_ROWS)) ]; do
			tries=$((tries + 1))
			[ "$tries" -lt "$OUTAGE_WAIT_TRIES" ] || { result wait-timeout outage; break; }
			sleep 2
		done
		result messages-during-outage "$(read_all_keys "$survivor")"
		result isr-during-outage "$(partition_field "$survivor" Isr 2>"$err" || tail -n 1 "$err")"
	fi
	if ! docker start "$node" >/dev/null 2>"$err"; then
		failover_error start "$err"
	fi
	wait_isr_size "$survivor" 3 2>"$err" || failover_error isr-wait "$err"
	result messages-after-restart "$(read_all_keys "$survivor")"
	result isr-after-restart "$(partition_field "$survivor" Isr 2>"$err" || tail -n 1 "$err")"
	rm -f "$err"
}

cmd_down() {
	kind delete cluster --name "$CLUSTER" --kubeconfig "$STACKABLE_SPIKE_KUBECONFIG" || true
	docker image rm "$CONNECT_IMAGE" "$POSTGRES_LOCAL_IMAGE" || true
	rm -f .data/stackable-spike/*.tar
}

main() {
	local step
	for step in "$@"; do
		case "$step" in
		up) cmd_up ;;
			chain) cmd_chain ;;
		failover) cmd_failover ;;
		down) cmd_down ;;
		*) echo "unknown step '$step'" >&2; return 1 ;;
		esac
	done
}

main "$@"
