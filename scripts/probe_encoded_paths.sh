#!/usr/bin/env bash
# Print the HTTP status of paths with an encoded character per host, as a Markdown table.
#
# Usage: probe_encoded_paths.sh <domain> <host>...
# A host is a subdomain, such as `dagster` or `openmetadata.ops`. The name `hub` is the domain itself.
# Status 000 means that the host gave no answer. Probe only your own hosts.
set -euo pipefail
export LC_ALL=C

if [ "$#" -lt 2 ]; then
	echo "usage: $0 <domain> <host>..." >&2
	exit 2
fi
domain="$1"
shift

paths=(/ /oauth2%2Fx /oauth2%2f..%2fx /a%5Cb /a%00b /a%3Bb /a%25b /a%3Fb /a%23b)

# Print the encoded paths for the routes of a host that have a path rule.
rule_paths() {
	case "$1" in
	auth) echo /ui/v2/login%2Fx ;;
	api) echo /persons%2Fx /organisations%2Fx ;;
	duckdb) echo /ddb%2Frun ;;
	dagster | dagster.*) echo /graphql%2Fx ;;
	hub) echo /grafana%2Fx ;;
	portal) echo /portal%2Fx ;;
	openmetadata | openmetadata.*) echo /api%2Fx ;;
	esac
}

# Print the URL root of a host.
root_url() {
	if [ "$1" = hub ]; then echo "https://$domain"; else echo "https://$1.$domain"; fi
}

results="$(mktemp -d "${TMPDIR:-/tmp}/probe-encoded.XXXXXX")"
trap 'rm -rf "$results"' EXIT

# Each request writes its status to its own file, so eight requests can run at the same time.
for host in "$@"; do
	number=0
	# shellcheck disable=SC2046 # The paths hold no spaces, so the words are the paths.
	for path in "${paths[@]}" $(rule_paths "$host"); do
		printf '%s %s\n' "$results/$host.$number" "$(root_url "$host")$path"
		number=$((number + 1))
	done
	# shellcheck disable=SC2016 # The inner shell expands $1 and $2.
done | xargs -P 8 -n 2 sh -c \
	'curl -sk -o /dev/null -w "%{http_code}" --path-as-is --connect-timeout 5 --max-time 10 "$2" > "$1" || true' probe

printf '| Host |'
printf " \`%s\` |" "${paths[@]}"
printf ' Path rule |\n|---|'
printf -- '---|%.0s' "${paths[@]}"
printf -- '---|\n'
for host in "$@"; do
	printf '| %s |' "$host"
	number=0
	while [ "$number" -lt "${#paths[@]}" ]; do
		printf ' %s |' "$(cat "$results/$host.$number")"
		number=$((number + 1))
	done
	cell=""
	for path in $(rule_paths "$host"); do
		cell="$cell${cell:+, }\`$path\` $(cat "$results/$host.$number")"
		number=$((number + 1))
	done
	printf ' %s |\n' "${cell:--}"
done
