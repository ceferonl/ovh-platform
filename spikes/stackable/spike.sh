#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Spike #176: Stackable on its own kind cluster. Start it through `just spike-stackable-run`.
# Reads STACKABLE_SPIKE_KUBECONFIG, STACKABLE_SPIKE_RELEASE, STACKABLE_SPIKE_KIND_IMAGE and STACKABLE_SPIKE_SECRETS.
set -euo pipefail

CLUSTER=srdp-stackable-spike
NAMESPACE=stackable-spike
CONNECT_IMAGE=localhost/stackable-spike/connect:dev
CGROUP_CONTROLLERS=/sys/fs/cgroup/user.slice/user-$(id -u).slice/user@$(id -u).service/cgroup.controllers

k() { kubectl --kubeconfig "$STACKABLE_SPIKE_KUBECONFIG" -n "$NAMESPACE" "$@"; }
result() { echo "RESULT $*"; }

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

cmd_down() {
	kind delete cluster --name "$CLUSTER" --kubeconfig "$STACKABLE_SPIKE_KUBECONFIG" || true
	docker image rm "$CONNECT_IMAGE" || true
	rm -f .data/stackable-spike/*.tar
}

main() {
	local step
	for step in "$@"; do
		case "$step" in
		up) cmd_up ;;
		down) cmd_down ;;
		*) echo "unknown step '$step'" >&2; return 1 ;;
		esac
	done
}

main "$@"
