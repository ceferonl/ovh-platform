#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Spike #602: OpenLakeForge with preset slim on its own kind cluster. Start it through `just spike-openlakeforge-run <step>`.
# Reads OPENLAKEFORGE_SPIKE_KUBECONFIG. A step that needs more than 9 minutes ends with exit 75: repeat the same step.
# `e2e` is the exception: it starts from the beginning each time, and it was still running at the limit.
# After exit 75 of `run` or `abort`, wait with the step `pipeline <job>` first. Their unfinished attempt does not count.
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

# stage_kubectl: put the kubectl command for the stage in STAGE_KUBECTL, for a program that calls it.
stage_kubectl() {
	local kubectl
	kubectl=$(managed_tool kubectl) || return 1
	STAGE_KUBECTL=("$kubectl" --kubeconfig "$KUBECONFIG_PATH" --context "kind-$CLUSTER" -n "$STAGE_NAMESPACE")
}

# trino_cli: put the command of the Trino CLI in TRINO_CLI.
trino_cli() {
	stage_kubectl || return 1
	TRINO_CLI=("${STAGE_KUBECTL[@]}" exec deploy/trino-coordinator -- trino --user spike)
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
	local ids new=$LOGS/before.new
	rm -rf "$new"
	mkdir -p "$new"
	date -u +%Y-%m-%dT%H:%M:%SZ >"$new/time.txt"
	if command -v free >/dev/null; then free -m; else vm_stat; fi >"$new/memory.txt"
	df -k "$HOME" >"$new/disk.txt"
	docker images >"$new/images.txt"
	ids=$(docker ps -aq)
	: >"$new/containers.txt"
	if [ -n "$ids" ]; then
		# Containers of other sessions can disappear between the two commands.
		xargs docker inspect --format '{{.Name}} {{.Id}} {{.State.StartedAt}}' <<<"$ids" >"$new/containers.txt" ||
			echo "docker inspect missed a container that disappeared" >&2
		[ -s "$new/containers.txt" ]
	fi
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
	# The profile of the spike puts the engine back on Trino. A new cluster holds the example data.
	rm -f "$LOGS/engine.started" "$LOGS/lines.checked" "$LOGS/lines.requested"
	cp "$SPIKE/openlakeforge.yaml" "$SRC/openlakeforge.yaml"
	git -C "$SRC" diff -- openlakeforge.yaml >"$LOGS/source-changes.diff"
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
# OPENLAKEFORGE_SPIKE_QUERY_SIZE (small, medium or large) also deploys Trino in that size. Without it Trino stays as it is.
cmd_engine() {
	local size=${OPENLAKEFORGE_SPIKE_QUERY_SIZE:-}
	require_engine_name "$@"
	rm -f "$LOGS/engine.started"
	{
		cat "$SPIKE/openlakeforge.yaml"
		printf '  compute:\n    engine: %s\n' "$1"
		[ -z "$size" ] || printf '  query:\n    size: %s\n' "$size"
	} >"$SRC/openlakeforge.yaml"
	git -C "$SRC" diff -- openlakeforge.yaml >"$LOGS/source-changes.diff"
	[ -z "$size" ] || olf_deploy platform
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
	trino_cli
	uv run python "$SPIKE/gold_compare.py" read "$LOGS/gold-$1${2:+-$2}.json" "$since" -- "${TRINO_CLI[@]}"
}

# cmd_gold_compare [number]: compare the saved builds with the first one on Trino. Exit 1 means that something differs.
# With a number it compares the builds that `gold <engine> <number>` saved.
cmd_gold_compare() {
	local builds=(trino duckdb polars trino-2) build files=()
	[ -z "${1:-}" ] || builds=("trino-$1" "duckdb-$1" "polars-$1")
	for build in "${builds[@]}"; do files+=("$LOGS/gold-$build.json"); done
	uv run python "$SPIKE/gold_compare.py" compare "${files[@]}"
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
			echo "Run $run of $job is $status. Wait on it with the step pipeline $job." >&2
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

# cmd_load_data <lines>: write synthetic orders over the examples that the next image takes along, and size the dbt step.
cmd_load_data() {
	local lines=${1:?name the number of order lines} code=$SRC/lakehouse_code
	rm -f "$LOGS/lines.requested" "$LOGS/lines.checked"
	git -C "$SRC" checkout --quiet -- lakehouse_code/bronze
	uv run python "$SPIKE/generate.py" --lines "$lines" --out "$code/bronze/crm/examples"
	cat >"$code/jobs.yml" <<-'YAML'
		apiVersion: openlakeforge.io/v1beta1
		kind: JobProfiles
		pipelines:
		  order_revenue_pipeline:
		    dbt: {memory_limit_mb: 6144}
	YAML
	echo "$lines" >"$LOGS/lines.requested"
}

cmd_load_activate() { olf_deploy artifacts; }

# cmd_load_check: take the data to Silver and count it. No measurement counts before this step succeeds.
# sales_core_pipeline loads the files. order_revenue_pipeline only runs dbt.
cmd_load_check() {
	local lines count
	rm -f "$LOGS/lines.checked"
	lines=$(cat "$LOGS/lines.requested")
	cmd_pipeline sales_core_pipeline
	trino_cli
	count=$("${TRINO_CLI[@]}" --execute "SELECT count(*) FROM lakehouse_dev.sales_silver.order_lines" | tr -d '"')
	result load "order_lines=$count of $lines"
	[ "$count" = "$lines" ]
	echo "$lines" >"$LOGS/lines.checked"
}

# require_no_run: an unfinished run would spoil a measurement.
require_no_run() {
	local file
	for file in "$LOGS"/*_pipeline.run; do
		[ -e "$file" ] || continue
		echo "$file names a run that did not end, repeat the step pipeline for it first" >&2
		return 1
	done
}

# host_load: print the load of the last minute.
host_load() { LC_ALL=C uptime | sed -E 's/.*load averages?: *([0-9.]+).*/\1/'; }

# cmd_run <engine> <number> [job]: measure one build of the job, on the data that load-check counted.
# A run over the limit goes on without a sampler, so it gives no measurement.
cmd_run() {
	local engine=${1:-} number=${2:?name the number of the run} job=${3:-order_revenue_pipeline}
	local output run step selector sampler code data before after trino=()
	require_engine_name "$engine"
	require_deployed_engine "$engine"
	if [ ! -s "$LOGS/lines.checked" ]; then
		echo "The rows in Silver are not counted, run load-check first" >&2
		return 1
	fi
	output=$LOGS/measurements/$(cat "$LOGS/lines.checked")/$job-$engine-$number.json
	if [ -e "$output" ]; then
		echo "$output exists, use another number" >&2
		return 1
	fi
	require_no_run
	mkdir -p "$(dirname "$output")"
	rm -f "${output%.json}".*.tsv
	step=${job%_pipeline}_dbt_gold_assets
	if [ "$engine" = trino ]; then
		# The peak of a cgroup never falls, so every run gets a new pod.
		k -n "$STAGE_NAMESPACE" delete pod -l app.kubernetes.io/name=trino
		k -n "$STAGE_NAMESPACE" rollout status deploy/trino-coordinator --timeout=180s
		trino=(--trino app.kubernetes.io/name=trino)
	fi
	stage_kubectl
	before=$(host_load)
	run=$(launch_run "$job")
	echo "$run" >"$LOGS/$job.run"
	selector="dagster/run-id=$run,dagster/op=$step"
	# On Trino dbt has no pod of its own.
	[ "$engine" != trino ] || selector="batch.kubernetes.io/job-name=dagster-run-$run"
	uv run python "$SPIKE/measure.py" sample "$output" --dbt "$selector" ${trino[@]+"${trino[@]}"} -- "${STAGE_KUBECTL[@]}" &
	sampler=$!
	set +e
	(
		set -e
		cmd_pipeline "$job"
	)
	code=$?
	set -e
	if [ "$code" -ne 0 ]; then
		kill "$sampler" 2>/dev/null || true
		wait "$sampler" || true
		return "$code"
	fi
	wait "$sampler"
	after=$(host_load)
	data=$(dagster_query 'query($id: ID!) { runOrError(runId: $id) { ... on Run { startTime endTime stepStats { stepKey startTime endTime } } } }' "$(jq -n --arg id "$run" '{id: $id}')")
	uv run python "$SPIKE/measure.py" summarize "$output" --engine "$engine" --run "$number" --run-id "$run" \
		--build-seconds "$(jq -re --arg step "$step" '.runOrError.stepStats[] | select(.stepKey == $step) | .endTime - .startTime' <<<"$data")" \
		--run-seconds "$(jq -re '.runOrError | .endTime - .startTime' <<<"$data")" --load-before "$before" --load-after "$after"
}

# cmd_measurements [job]: print the measurements of the job on the data that is loaded now.
cmd_measurements() {
	uv run python "$SPIKE/measure.py" table "$LOGS/measurements/$(cat "$LOGS/lines.checked")/${1:-order_revenue_pipeline}"-*.json
}

ABORT_TABLE=sales_core_gold.fct_order_lines
ABORT_JOB=sales_core_pipeline

# table_files <state|wait|layer> <table|gold|silver>: look at the files of tables from the code server pod.
table_files() {
	k -n "$STAGE_NAMESPACE" exec -i deploy/openlakeforge-project-dagster-user-deployments-openlakeforge-dagster -- \
		python - "$1" "$2" <"$SPIKE/table_files.py"
}

# table_state <file>: save the snapshot, the files, the rows and the checksums of ABORT_TABLE.
table_state() {
	local files rows
	files=$(table_files state "$ABORT_TABLE")
	trino_cli
	rows=$(uv run python "$SPIKE/gold_compare.py" table "$ABORT_TABLE" -- "${TRINO_CLI[@]}")
	jq -cs 'add' <<<"$files$rows" >"$1"
	result state "$(basename "$1" .json)" "$(cat "$1")"
}

# cmd_abort: delete the pod of a DuckDB build after its first new data file. Exit 1 when the kill fell before a file
# or after the commit, because that proves nothing. Then repeat the step.
# Exit 75 cannot resume, because the state after the kill was not read. Wait with `pipeline sales_core_pipeline`, and
# then start a new abort.
cmd_abort() {
	local dir run code output
	require_deployed_engine duckdb
	require_no_run
	dir=$LOGS/abort/$(date -u +%Y%m%dT%H%M%SZ)
	mkdir -p "$dir"
	table_state "$dir/before.json"
	run=$(launch_run "$ABORT_JOB")
	echo "$run" >"$LOGS/$ABORT_JOB.run"
	table_files wait "$ABORT_TABLE" >"$dir/first-file.json"
	k -n "$STAGE_NAMESPACE" delete pod -l "dagster/run-id=$run,dagster/op=${ABORT_JOB%_pipeline}_dbt_gold_assets" --grace-period=0 --force
	table_files state "$ABORT_TABLE" >"$dir/deleted.json"
	result state first-file "$(cat "$dir/first-file.json")"
	result state deleted "$(cat "$dir/deleted.json")"
	set +e
	output=$(
		set -e
		cmd_pipeline "$ABORT_JOB"
	)
	code=$?
	set -e
	echo "$output"
	[ "$code" -ne "$EXIT_REPEAT" ] || return "$EXIT_REPEAT"
	table_state "$dir/after.json"
	echo "$dir" >"$LOGS/abort/last"
	if ! grep -q "status=FAILURE" <<<"$output" ||
		! jq -es '.[0].snapshot_id == .[1].snapshot_id and .[0].snapshot_id == .[2].snapshot_id and .[1].data_files > .[0].data_files' \
			"$dir/before.json" "$dir/deleted.json" "$dir/after.json"; then
		echo "The build was not aborted between its first data file and its commit, repeat this step" >&2
		return 1
	fi
}

# cmd_abort_next: build the same table again after the abort, and save its state next to the others.
cmd_abort_next() {
	local dir
	dir=$(cat "$LOGS/abort/last")
	cmd_pipeline "$ABORT_JOB"
	table_state "$dir/next.json"
}

# cmd_maintenance_layer <gold|silver>: a dry run and a real run of upstream maintenance, with the files of the tables before
# and after. Upstream keeps its floor of 7 days and 10 snapshots, so on a new cluster nothing may be removed.
cmd_maintenance_layer() {
	local layer=${1:?name gold or silver} dir
	dir=$LOGS/maintenance/$(date -u +%Y%m%dT%H%M%SZ)-$1
	mkdir -p "$dir"
	table_files layer "$layer" >"$dir/before.jsonl"
	olf_run infra maintenance run --layer "$layer" --json --dry-run >"$dir/dry-run.json"
	olf_run infra maintenance run --layer "$layer" --json >"$dir/applied.json"
	table_files layer "$layer" >"$dir/after.jsonl"
	maintenance_result "$layer" "$dir"
}

# maintenance_result <layer> <directory>: print the totals. A table with an error fails the step.
maintenance_result() {
	local moment
	for moment in before after; do
		result maintenance "$1" "$moment" "$(jq -rs '"tables=\(length) snapshots=\(map(.snapshots) | add) objects=\(map(.objects) | add) orphans=\(map(.orphans) | add)"' "$2/$moment.jsonl")"
	done
	for moment in dry-run applied; do
		result maintenance "$1" "$moment" "$(jq -r '.tables | "tables=\(length) expired=\(map(.snapshots_expired // 0) | add) orphan_files=\(map(.orphan_files // 0) | add) errors=\(map(select(.error)) | length)"' "$2/$moment.json")"
	done
	jq -es 'all(.[].tables; length > 0 and all(.[]; .error == null))' "$2/dry-run.json" "$2/applied.json" >/dev/null
}

# cmd_costs: the memory and the disk that the spike uses now. Run it while no pipeline runs.
# The kubelet gives the memory. The size of an image includes layers that it shares with other images.
cmd_costs() {
	local dir node nodes images image id size seen=""
	dir=$LOGS/costs/$(date -u +%Y%m%dT%H%M%SZ)
	mkdir -p "$dir"
	host_load >"$dir/load.txt"
	nodes=$(k get nodes -o name)
	for node in $nodes; do
		node=${node#node/}
		k get --raw "/api/v1/nodes/$node/proxy/stats/summary" >"$dir/$node.json"
	done
	jq -rs '.[].node | "RESULT memory node=\(.nodeName) working_set_mib=\(.memory.workingSetBytes / 1048576 | round) rss_mib=\(.memory.rssBytes / 1048576 | round)"' "$dir"/*.json
	jq -rs '[.[].pods[] | select(.memory.workingSetBytes)] | group_by(.podRef.namespace)[] |
		"RESULT memory namespace=\(.[0].podRef.namespace) working_set_mib=\(map(.memory.workingSetBytes) | add / 1048576 | round) pods=\(length)"' "$dir"/*.json
	for node in $nodes; do
		node=${node#node/}
		# The control plane has no volumes. Each directory is counted apart, because du counts a file once per call.
		docker exec "$node" sh -c 'for dir in /var /var/lib/containerd /var/local-path-provisioner; do [ ! -d "$dir" ] || du -skx "$dir" || exit 1; done' >"$dir/$node.du"
		result disk "node=$node" "$(awk '{ mib[$2] = $1 / 1024 } END { printf "var_mib=%.0f containerd_mib=%.0f volumes_mib=%.0f", mib["/var"], mib["/var/lib/containerd"], mib["/var/local-path-provisioner"] }' "$dir/$node.du")"
	done
	images=$(
		find "$WORK" -name olf-host-images.txt -exec cat {} +
		own_images
	)
	while read -r image; do
		if ! size=$(docker image inspect --format '{{.Id}} {{.Size}}' "$image" 2>"$dir/inspect.err"); then
			# An image that a later build replaced is gone. Any other error means that Docker could not look.
			! grep -qi 'no such image' "$dir/inspect.err" || continue
			cat "$dir/inspect.err" >&2
			return 1
		fi
		read -r id size <<<"$size"
		case "$seen" in *"$id"*) continue ;; esac
		seen="$seen $id"
		result disk "host_image=$image" "mib=$((size / 1048576))"
	done <<<"$(sort -u <<<"$images")"
	result disk "olf_home_mib=$(directory_mib "$OLF_HOME")"
	result disk "source_mib=$(directory_mib "$SRC")"
}

# directory_mib <path>: print the size of the directory.
directory_mib() { du -sk "$1" | awk '{ printf "%.0f", $1 / 1024 }'; }

# cmd_e2e: the core checks of upstream for the group data. The suite always starts from the beginning, so do not repeat it.
cmd_e2e() {
	olf_run infra e2e run --env local --suite full --checks core --group data
}

# own_images: print the images that olf tags without recording them.
# Podman lists every name of a matching image, also the name that olf does record.
own_images() {
	docker images --filter reference=olf.local/project-code --format '{{.Repository}}:{{.Tag}}' | awk '/^olf[.]local[/]project-code:/'
}

# cmd_down: delete the cluster, the registry of the promotion and the images that olf tags without recording them. kind disappears with the work
# directory, so the node containers decide what is left.
cmd_down() {
	local kind nodes registry images
	if kind=$(managed_tool kind 2>/dev/null); then
		PATH="$SPIKE/bin:$PATH" "$kind" delete cluster --name "$CLUSTER" --kubeconfig "$KUBECONFIG_PATH" || true
	fi
	nodes=$(docker ps -aq --filter "label=io.x-k8s.kind.cluster=$CLUSTER")
	if [ -n "$nodes" ]; then
		# shellcheck disable=SC2086  # one argument per container
		docker rm -f -v $nodes
	fi
	registry=$(docker ps -aq --filter "name=^$CLUSTER-registry$")
	if [ -n "$registry" ]; then
		docker rm -f -v "$registry"
	fi
	# The runs, the loaded data, the engine and the aborted build disappear with the cluster. The next one has others.
	rm -f "$LOGS"/*.run "$LOGS/lines.checked" "$LOGS/lines.requested" "$LOGS/engine.started" "$LOGS/abort/last"
	images=$(own_images)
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
	load)
		run_step load-data cmd_load_data "$@"
		run_step load-activate cmd_load_activate
		run_step load-check cmd_load_check
		;;
	maintenance)
		run_step maintenance-gold cmd_maintenance_layer gold
		run_step maintenance-silver cmd_maintenance_layer silver
		;;
	maintenance-gold | maintenance-silver) run_step "$step" cmd_maintenance_layer "${step#maintenance-}" ;;
	costs) run_step costs cmd_costs ;;
	load-data | run | measurements | gold-compare) run_step "$step" "cmd_${step//-/_}" "$@" ;;
	load-activate | load-check | abort | abort-next) run_step "$step" "cmd_${step//-/_}" ;;
	up-toolchain | up-cluster | up-foundation | up-prefetch | up-platform | up-artifacts | e2e) run_step "$step" "cmd_${step//-/_}" ;;
	pipeline) run_step "pipeline-${1:-}" cmd_pipeline "$@" ;;
	engine | gold) run_step "$step-${1:-}" "cmd_$step" "$@" ;;
	down) cmd_down ;;
	*)
		echo "unknown step '$step'" >&2
		return 2
		;;
	esac
}

main "$@"
