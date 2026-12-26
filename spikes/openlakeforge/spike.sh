#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Spike #602: OpenLakeForge with preset slim on its own kind cluster. Start it through `just spike-openlakeforge-run <step>`.
# Reads OPENLAKEFORGE_SPIKE_KUBECONFIG. A step that needs more than 9 minutes ends with exit 75: repeat the same step.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
ROOT=$(pwd)
CLUSTER=srdp-openlakeforge-spike
KUBECONFIG_PATH=${OPENLAKEFORGE_SPIKE_KUBECONFIG:?run this script through just}
SPIKE=$ROOT/spikes/openlakeforge
WORK=$ROOT/.data/openlakeforge-spike
SRC=$WORK/src
OLF_HOME=$WORK/olf-home
LOGS=$ROOT/.data/openlakeforge-spike-logs
STAGE_NAMESPACE=olf-dev
LIMIT_SECONDS=540
GRACE_SECONDS=45
NODES_READY_SECONDS=120
POLL_SECONDS=5
EXIT_REPEAT=75

result() { echo "RESULT $*"; }

# managed_tool <kind|kubectl|helm|terraform>: print the path of the tool that olf installed.
managed_tool() {
	local path
	for path in "$OLF_HOME"/toolchains/*/*/bin/"$1"-*; do
		if [ -x "$path" ]; then
			echo "$path"
			return 0
		fi
	done
	echo "olf installed no $1, run up-toolchain first" >&2
	return 1
}

# k <args>: kubectl of olf on the spike cluster.
k() {
	local kubectl
	kubectl=$(managed_tool kubectl) || return 1
	"$kubectl" --kubeconfig "$KUBECONFIG_PATH" --context "kind-$CLUSTER" "$@"
}

# with_limit <seconds> <grace> <command...>: send SIGINT to the process group of a command that runs too long, exit 75.
# After the grace period follows a second SIGINT, on which olf kills its Terraform, and then SIGKILL.
# Perl does this on Linux and macOS. A background job of bash ignores SIGINT, so bash cannot.
with_limit() {
	perl -e '
		use Errno;
		my ($limit, $grace) = splice(@ARGV, 0, 2);
		my $kill_delay = 5;
		my $pid = fork() // die "fork: $!\n";
		if (!$pid) { setpgrp(0, 0); exec { $ARGV[0] } @ARGV; warn "$ARGV[0]: $!\n"; exit 127; }
		my $late = 0;
		$SIG{ALRM} = sub {
			$late++;
			kill($late < 3 ? "INT" : "KILL", -$pid);
			alarm($late == 1 ? $grace : $kill_delay) if $late < 3;
		};
		$SIG{INT} = $SIG{TERM} = sub { kill "INT", -$pid };
		alarm $limit;
		my $done;
		do { $done = waitpid($pid, 0) } while ($done < 0 && $!{EINTR});
		my $status = $?;
		exit 75 if $late && $status;
		exit($status & 127 ? 128 + ($status & 127) : $status >> 8);
	' "$@"
}

# olf_run <args>: olf of the pinned source on the spike cluster, with the source as project directory.
olf_run() {
	(
		export PATH="$SPIKE/bin:$PATH" OLF_HOME OLF_PORT_FORWARD=1
		export CLUSTER_CONFIG="$SPIKE/kind-config.yaml" CLUSTER_NAME="$CLUSTER" KUBE_CONTEXT="kind-$CLUSTER" KUBECONFIG="$KUBECONFIG_PATH"
		export HELM_CACHE_HOME="$WORK/helm/cache" HELM_CONFIG_HOME="$WORK/helm/config" HELM_DATA_HOME="$WORK/helm/data"
		cd "$SRC"
		with_limit "$LIMIT_SECONDS" "$GRACE_SECONDS" uv run --project "$SRC/tools/olf" --locked olf "$@"
	)
}

# olf_deploy <foundation|prefetch|platform|artifacts>: one phase. A phase that stopped at the limit continues when repeated.
olf_deploy() {
	olf_run infra deploy --phase "$1" --cluster-name "$CLUSTER" --kubeconfig-path "$KUBECONFIG_PATH"
}

# record_before: keep the state of the host from before the first cluster. A later attempt does not overwrite it.
record_before() {
	[ ! -d "$LOGS/before" ] || return 0
	local new=$LOGS/before.new
	rm -rf "$new"
	mkdir -p "$new"
	date -u +%Y-%m-%dT%H:%M:%SZ >"$new/time.txt"
	if command -v free >/dev/null; then free -m; else vm_stat; fi >"$new/memory.txt"
	df -k "$HOME" >"$new/disk.txt"
	docker images >"$new/images.txt"
	# Containers of other sessions can disappear between the two commands.
	docker ps -aq | xargs docker inspect --format '{{.Name}} {{.Id}} {{.State.StartedAt}}' >"$new/containers.txt" ||
		echo "docker inspect missed a container that disappeared" >&2
	[ -s "$new/containers.txt" ]
	mv "$new" "$LOGS/before"
}

cmd_up_toolchain() {
	record_before
	olf_run toolchain install
}

# require_complete_cluster: fail unless every node of the kind config is there and Ready. An interrupted create leaves a part.
require_complete_cluster() {
	local expected nodes left=$((LIMIT_SECONDS - SECONDS))
	[ "$left" -le "$NODES_READY_SECONDS" ] || left=$NODES_READY_SECONDS
	[ "$left" -ge 10 ] || left=10
	expected=$(grep -c '^  - role:' "$SPIKE/kind-config.yaml")
	nodes=$(k get nodes -o name | awk 'END { print NR }') || nodes=unknown
	if [ "$nodes" != "$expected" ] || ! k wait --for=condition=Ready nodes --all --timeout="${left}s"; then
		echo "Cluster $CLUSTER is not complete: $nodes of $expected nodes, or a node is not Ready. Run down first." >&2
		return 1
	fi
}

# cmd_up_cluster: the cluster exists before olf looks at ports 80 and 443, which the demo holds. Terraform then reuses it.
cmd_up_cluster() {
	local kind clusters
	kind=$(managed_tool kind)
	export PATH="$SPIKE/bin:$PATH"
	clusters=$("$kind" get clusters)
	if ! grep -qx "$CLUSTER" <<<"$clusters"; then
		mkdir -p "$(dirname "$KUBECONFIG_PATH")"
		with_limit "$LIMIT_SECONDS" "$GRACE_SECONDS" "$kind" create cluster --name "$CLUSTER" --config "$SPIKE/kind-config.yaml" --kubeconfig "$KUBECONFIG_PATH" --wait 120s
	fi
	require_complete_cluster
	chmod 600 "$KUBECONFIG_PATH"
}

cmd_up_foundation() {
	# The profile of the spike puts the engine back on Trino.
	rm -f "$LOGS/engine.started"
	cp "$SPIKE/openlakeforge.yaml" "$SRC/openlakeforge.yaml"
	git -C "$SRC" diff >"$LOGS/source-changes.diff"
	olf_deploy foundation
	chmod 600 "$KUBECONFIG_PATH"
}

cmd_up_prefetch() { olf_deploy prefetch; }
cmd_up_platform() { olf_deploy platform; }
cmd_up_artifacts() { olf_deploy artifacts; }

cmd_up() {
	local step
	for step in up-toolchain up-cluster up-foundation up-prefetch up-platform up-artifacts; do
		run_step "$step" "cmd_${step//-/_}"
	done
}

# dagster_query <query> <variables as JSON>: send the query from the webserver pod and print the data of the answer.
dagster_query() {
	jq -n --arg query "$1" --argjson variables "$2" '{query: $query, variables: $variables}' |
		k -n "$STAGE_NAMESPACE" exec -i deploy/dagster-dagster-webserver -c dagster -- python -c '
import sys, urllib.request
request = urllib.request.Request("http://localhost/graphql", sys.stdin.buffer.read(), {"Content-Type": "application/json"})
print(urllib.request.urlopen(request, timeout=30).read().decode())' |
		jq -e 'if .errors then error(.errors | tostring) else .data end'
}

# launch_run <job>: start the job and print the run id.
launch_run() {
	local data selector
	data=$(dagster_query '{ repositoriesOrError { ... on RepositoryConnection { nodes { name location { name } pipelines { name } } } } }' '{}') || return 1
	selector=$(jq -ce --arg job "$1" 'first(.repositoriesOrError.nodes[] | select(any(.pipelines[]; .name == $job)) |
		{params: {selector: {repositoryName: .name, repositoryLocationName: .location.name, pipelineName: $job}, mode: "default"}})' <<<"$data") || {
		echo "Dagster has no job $1" >&2
		return 1
	}
	data=$(dagster_query 'mutation($params: ExecutionParams!) { launchRun(executionParams: $params) { __typename ... on LaunchRunSuccess { run { runId } } ... on PythonError { message } } }' "$selector") || return 1
	jq -re '.launchRun.run.runId' <<<"$data" || {
		echo "Dagster did not launch $1: $data" >&2
		return 1
	}
}

# deployed_engine: print the engine that builds Gold in the cluster.
deployed_engine() {
	k -n "$STAGE_NAMESPACE" get deployments -l app.kubernetes.io/name=dagster-user-deployments \
		-o 'jsonpath={.items[0].spec.template.spec.containers[0].env[?(@.name=="OPENLAKEFORGE_COMPUTE_ENGINE")].value}'
}

# require_engine_name <name>: only the engines of core question 1.
require_engine_name() {
	case "${1:-}" in
	trino | duckdb | polars) ;;
	*)
		echo "unknown engine '${1:-}', use trino, duckdb or polars" >&2
		return 2
		;;
	esac
}

# require_deployed_engine <name>: fail when the cluster builds Gold on another engine.
require_deployed_engine() {
	local deployed
	deployed=$(deployed_engine)
	if [ "$deployed" != "$1" ]; then
		echo "The cluster runs on $deployed, not on $1" >&2
		return 1
	fi
}

# cmd_engine <trino|duckdb|polars>: build Gold on this engine from now on. Nothing but the profile of the source changes.
cmd_engine() {
	require_engine_name "$@"
	rm -f "$LOGS/engine.started"
	{
		cat "$SPIKE/openlakeforge.yaml"
		printf '  compute:\n    engine: %s\n' "$1"
	} >"$SRC/openlakeforge.yaml"
	git -C "$SRC" diff >"$LOGS/source-changes.diff"
	olf_deploy artifacts
	require_deployed_engine "$1"
	echo "$1 $(date -u +%Y-%m-%dT%H:%M:%SZ)" >"$LOGS/engine.started"
}

# cmd_gold <trino|duckdb|polars> [number]: save what Trino reads after the pipelines ran on this engine. The number keeps
# a second build on the same engine apart.
cmd_gold() {
	local record="" engine since
	require_engine_name "$@"
	require_deployed_engine "$1"
	[ ! -f "$LOGS/engine.started" ] || record=$(cat "$LOGS/engine.started")
	read -r engine since <<<"$record"
	if [ "$engine" != "$1" ] || [ -z "$since" ]; then
		echo "$LOGS/engine.started has no start of $1 but '$record', run the step engine $1 first" >&2
		return 1
	fi
	uv run python "$SPIKE/gold_compare.py" read "$LOGS/gold-$1${2:+-$2}.json" "$since" -- \
		"$(managed_tool kubectl)" --kubeconfig "$KUBECONFIG_PATH" --context "kind-$CLUSTER" -n "$STAGE_NAMESPACE" \
		exec deploy/trino-coordinator -- trino --user spike
}

# cmd_gold_compare: compare the saved builds with the first one on Trino. Exit 1 means that something differs.
cmd_gold_compare() {
	uv run python "$SPIKE/gold_compare.py" compare "$LOGS"/gold-{trino,duckdb,polars,trino-2}.json
}

# cmd_pipeline <job>: run a Dagster job and wait for it. The run goes on in the cluster after the limit, and a new call
# waits on the same run. Run sales_core_pipeline first, because the other sales products read its tables.
cmd_pipeline() {
	local job=${1:?name a Dagster job} run_file run data kind status engine log deadline=$((SECONDS + LIMIT_SECONDS))
	run_file=$LOGS/$job.run
	if [ ! -s "$run_file" ]; then
		run=$(launch_run "$job")
		echo "$run" >"$run_file"
	fi
	run=$(cat "$run_file")
	while :; do
		data=$(dagster_query 'query($id: ID!) { runOrError(runId: $id) { __typename ... on Run { status startTime endTime } } }' "$(jq -n --arg id "$run" '{id: $id}')")
		kind=$(jq -re '.runOrError.__typename' <<<"$data")
		case "$kind" in
		Run) ;;
		RunNotFoundError)
			rm "$run_file"
			echo "Dagster does not know run $run from $run_file, so it is of an older cluster. Repeat this step for a new run." >&2
			return 1
			;;
		*)
			echo "Dagster cannot read run $run from $run_file: $kind" >&2
			return 1
			;;
		esac
		status=$(jq -re '.runOrError.status' <<<"$data")
		case "$status" in
		SUCCESS | FAILURE | CANCELED) break ;;
		esac
		if [ "$SECONDS" -ge "$deadline" ]; then
			echo "Run $run of $job is $status. Repeat this step to wait on." >&2
			return "$EXIT_REPEAT"
		fi
		sleep "$POLL_SECONDS"
	done
	engine=$(deployed_engine)
	log=$LOGS/runs/$engine-$job-$run.log
	mkdir -p "$LOGS/runs"
	# On an engine inside the dbt step, dbt has a pod of its own. The label finds every pod of the run.
	k -n "$STAGE_NAMESPACE" logs -l "dagster/run-id=$run" --all-containers --tail=-1 >"$log"
	rm "$run_file"
	result pipeline "$job" "run=$run" "engine=$engine" "status=$status" "seconds=$(jq -r '.runOrError | ((.endTime // 0) - (.startTime // 0)) | round' <<<"$data")"
	[ "$status" = SUCCESS ]
	# A run builds in several dbt commands. Each one names its adapter.
	if [ "$(grep -o 'Registered adapter: [^=]*' "$log" | sort -u)" != "Registered adapter: $engine" ]; then
		echo "dbt did not run on $engine according to $log, so this run does not count" >&2
		return 1
	fi
}

# cmd_e2e: the core checks of upstream for the group data. The suite always starts from the beginning, so do not repeat it.
cmd_e2e() {
	olf_run infra e2e run --env local --suite full --checks core --group data
}

# cmd_down: delete the cluster and the images that olf tags without recording them. kind disappears with the work
# directory, so the node containers decide what is left.
cmd_down() {
	local kind nodes images
	if kind=$(managed_tool kind 2>/dev/null); then
		PATH="$SPIKE/bin:$PATH" "$kind" delete cluster --name "$CLUSTER" --kubeconfig "$KUBECONFIG_PATH" || true
	fi
	nodes=$(docker ps -aq --filter "label=io.x-k8s.kind.cluster=$CLUSTER")
	if [ -n "$nodes" ]; then
		# shellcheck disable=SC2086  # one argument per container
		docker rm -f -v $nodes
	fi
	# Dagster disappears with the cluster, and with it every run that a later call could wait on.
	rm -f "$LOGS"/*.run
	# Podman lists every name of a matching image, also the name that olf does record.
	images=$(docker images --filter reference=olf.local/project-code --format '{{.Repository}}:{{.Tag}}' | awk '/^olf[.]local[/]project-code:/')
	if [ -n "$images" ]; then
		# shellcheck disable=SC2086  # one argument per image
		docker rmi $images
	fi
}

# run_step <name> <function> [args]: run the function, add its output to LOGS/<name>.log and its time to LOGS/timings.tsv.
run_step() {
	local name=$1 begin start code
	shift
	mkdir -p "$LOGS"
	begin=$(date +%s)
	start=$(date -u +%Y-%m-%dT%H:%M:%SZ)
	# The subshell gets its own set -e. After `||` or in `if`, bash would ignore a failure inside the function.
	set +e
	(
		set -e
		"$@"
	) 2>&1 | tee -a "$LOGS/$name.log"
	code=${PIPESTATUS[0]}
	set -e
	printf '%s\t%s\t%s\t%s\t%s\n' "$name" "$start" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$(($(date +%s) - begin))" "$code" >>"$LOGS/timings.tsv"
	return "$code"
}

main() {
	local step=${1:-}
	[ "$#" -eq 0 ] || shift
	case "$step" in
	up) cmd_up ;;
	up-toolchain | up-cluster | up-foundation | up-prefetch | up-platform | up-artifacts | e2e) run_step "$step" "cmd_${step//-/_}" ;;
	pipeline) run_step "pipeline-${1:-}" cmd_pipeline "$@" ;;
	engine | gold) run_step "$step-${1:-}" "cmd_$step" "$@" ;;
	gold-compare) run_step "$step" cmd_gold_compare ;;
	down) cmd_down ;;
	*)
		echo "unknown step '$step'" >&2
		return 2
		;;
	esac
}

main "$@"
