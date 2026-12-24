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
CGROUP_CONTROLLERS=/sys/fs/cgroup/user.slice/user-$(id -u).slice/user@$(id -u).service/cgroup.controllers

k() { kubectl --kubeconfig "$STACKABLE_SPIKE_KUBECONFIG" -n "$NAMESPACE" "$@"; }
result() { echo "RESULT $*"; }

# topic_count <topic>: print the number of messages in the topic, the sum of the end offsets of its partitions.
topic_count() {
	k exec spike-kafka-broker-default-0 -c kafka -- /stackable/kafka/bin/kafka-get-offsets.sh --bootstrap-server "$KAFKA_BOOTSTRAP" --topic "$1" |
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
		down) cmd_down ;;
		*) echo "unknown step '$step'" >&2; return 1 ;;
		esac
	done
}

main "$@"
