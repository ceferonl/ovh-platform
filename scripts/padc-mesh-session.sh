#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Run a command inside a temporary session on the operator mesh of pad C.
# Usage: SRDP_DOMAIN=<env>.hhs.<zone> scripts/padc-mesh-session.sh <env> <command> [args...]
#
# The session has its own Headscale user `probe` with a key of 10 minutes, and its own userspace
# tailscaled, so the tailnet of this host stays untouched. The command gets these variables:
#   MESH_PROXY        host:port of the SOCKS5 proxy into the mesh
#   MESH_OPS_ADDRESS  address of dagster.ops.<domain>, empty when the mesh has no such record
#   MESH_SOCKET       socket for `tailscale --socket`
#   MESH_HUB_ADDRESS  public address of the Headscale VM, for ssh
#   MESH_WORK_DIR     private folder that disappears with the session
# The command runs in its own process group with /dev/null as stdin.
#
# Every exit removes the node, the user, the key and the temporary folder. The exit code is that of
# the command, 128 plus the number of a signal that stopped the script, 1 for a failed setup, or 2
# for wrong input. A cleanup call that fails prints a warning with the command to run by hand.
set -euo pipefail

STOP_GRACE_SECONDS=10
CLEANUP_ATTEMPTS=3
CLEANUP_PAUSE_SECONDS=2
PROXY=localhost:1055

warn() { printf 'padc-mesh-session: WARNING: %s\n' "$1" >&2; }
fail() {
  printf 'padc-mesh-session: %s\n' "$1" >&2
  exit "${2:-1}"
}

[ "$#" -ge 2 ] || fail "usage: SRDP_DOMAIN=<domain> padc-mesh-session.sh <env> <command> [args...]" 2
env="$1"
shift
case "$env" in dev | stage | prod) ;; *) fail "env must be dev, stage or prod" 2 ;; esac
domain="${SRDP_DOMAIN:-}"
case "$domain" in "$env".?*) ;; *) fail "SRDP_DOMAIN must be the domain of $env, such as $env.hhs.<zone>" 2 ;; esac

cfg="$HOME/.config/platform"
hub="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)/deploy/opentofu/ovhcloud/lakehouse/hub"
tmp=""
hub_ip=""
user_id=""
command_pid=""
stop_signal=TERM
hub_changed=no

# Without -F none, ssh refuses the system config in a sandbox that maps the owner of system files.
headscale() {
  ssh -F none -n -i "$cfg/padc-hub-ssh" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
    -o ConnectTimeout=15 -o ServerAliveInterval=5 -o ServerAliveCountMax=3 "debian@$hub_ip" sudo headscale "$@"
}

# Start a program in its own process group and set started_pid. Job control makes the group, and it keeps
# SIGINT at its default, which bash otherwise ignores for a background job.
start_group() {
  set -m
  (exec "$@") </dev/null &
  started_pid=$!
  set +m
}

# Send a signal to a process group, and kill what is left after the grace period.
stop_group() {
  local pid="$1" tries=$((STOP_GRACE_SECONDS * 10))
  kill -s "$2" -- "-$pid" 2>/dev/null || return 0
  while kill -0 -- "-$pid" 2>/dev/null; do
    if [ "$tries" -le 0 ]; then
      kill -s KILL -- "-$pid" 2>/dev/null
      return 0
    fi
    tries=$((tries - 1))
    sleep 0.1
  done
}

# Print the ids that a jq filter selects from a headscale list. No answer at all is a failure.
hub_ids() {
  local list
  list="$(headscale "$1" list -o json)" && [ -n "$list" ] || return 1
  jq -r --arg env "$env" --arg user "$user_id" "$2" <<<"$list"
}

delete_node() { headscale nodes delete --identifier "$1" --force; }
expire_key() { headscale preauthkeys expire --id "$1"; }

# Run a function for each id that a jq filter selects, and try again after a failure. The ids are looked up
# again each time, because a dropped connection can hide a call that worked. Sets left to the ids that failed.
remove_listed() {
  local attempt ids id
  left=""
  for ((attempt = 1; attempt <= CLEANUP_ATTEMPTS; attempt++)); do
    [ "$attempt" -eq 1 ] || sleep "$CLEANUP_PAUSE_SECONDS"
    ids="$(hub_ids "$2" "$3")" || continue
    left=""
    for id in $ids; do "$1" "$id" >/dev/null || left="$left $id"; done
    [ -n "$left" ] || return 0
  done
  return 1
}

# Destroy the user probe with its keys. Headscale refuses this for a user that still has a node.
destroy_user() {
  local attempt ids
  for ((attempt = 1; attempt <= CLEANUP_ATTEMPTS; attempt++)); do
    [ "$attempt" -eq 1 ] || sleep "$CLEANUP_PAUSE_SECONDS"
    if ids="$(hub_ids users '[.[]? | select(.name == "probe")][0].id // empty')"; then
      user_id="$ids"
      [ -n "$user_id" ] || return 0
    fi
    [ -n "$user_id" ] || continue
    headscale users destroy --identifier "$user_id" --force >/dev/null && return 0
  done
  return 1
}

# The names are looked up again, because a setup step can fail after its effect on the hub.
clean_hub() {
  local id left
  if ! remove_listed delete_node nodes '.[]? | select(.name == "probe-" + $env) | .id'; then
    for id in $left; do warn "a node is left. Run on the hub VM: sudo headscale nodes delete --identifier $id --force"; done
    [ -n "$left" ] || warn "could not list the nodes. Run on the hub VM: sudo headscale nodes list, and delete each node probe-$env with: sudo headscale nodes delete --identifier <id> --force"
  fi
  destroy_user && return 0
  if [ -z "$user_id" ]; then
    warn "could not list the users. Run on the hub VM: sudo headscale users list, and check that the user probe is gone. If not, run: sudo headscale users destroy --identifier <id> --force"
    return 0
  fi
  warn "the user probe is left. Its nodes of other environments or probes also block the destroy, so check sudo headscale nodes list first. Then run on the hub VM: sudo headscale users destroy --identifier $user_id --force"
  if ! remove_listed expire_key preauthkeys '.[]? | select((.user.id | tostring) == $user) | .id'; then
    warn "could not expire the key of this session. It expires by itself within 10 minutes."
  fi
}

cleanup() {
  trap '' INT TERM HUP PIPE
  trap - EXIT
  set +e
  local pid
  if [ -n "$command_pid" ]; then stop_group "$command_pid" "$stop_signal"; fi
  for pid in $(jobs -p); do stop_group "$pid" TERM; done
  if [ "$hub_changed" = yes ]; then clean_hub; fi
  if [ -n "$tmp" ]; then rm -rf -- "$tmp" || warn "remove this folder by hand: $tmp"; fi
  exit "$1"
}

on_signal() {
  trap '' INT TERM HUP
  stop_signal="$1"
  exit "$2"
}

trap 'cleanup $?' EXIT
trap 'on_signal INT 130' INT
trap 'on_signal TERM 143' TERM
trap 'on_signal HUP 129' HUP

# Exit 7 of curl means that nothing listens. Another session on this port would answer for this one.
port_rc=0
curl -s --noproxy '*' --max-time 3 -o /dev/null "telnet://$PROXY" </dev/null >/dev/null 2>&1 || port_rc=$?
[ "$port_rc" = 7 ] || fail "$PROXY is in use, or the check failed (curl exit $port_rc). Another mesh session can run on this host."

tmp="$(mktemp -d)"
mkdir "$tmp/work"
sock="$tmp/ts.sock"

# Read only two outputs that are no secret, so the other hub outputs stay out of this shell.
# The steps are a chain, because bash clears `set -e` inside a command substitution.
tofu_hub() {
  # shellcheck source=/dev/null
  (cd "$hub" && source "$cfg/ovhcloud-hub.secrets" &&
    tofu init -input=false -backend-config="path=$cfg/ovhcloud-padc-hub.tfstate" >/dev/null &&
    tofu output -raw "$1")
}
hub_ip="$(tofu_hub mesh_public_ip)" || fail "could not read mesh_public_ip from the hub outputs"
login_server="$(tofu_hub mesh_login_server)" || fail "could not read mesh_login_server from the hub outputs"
[ -n "$hub_ip" ] && [ -n "$login_server" ] || fail "the hub has no output mesh_public_ip or mesh_login_server"

# A user of an earlier killed run is reused, and the cleanup removes it.
user_id="$(hub_ids users '[.[]? | select(.name == "probe")][0].id // empty')" || fail "could not list the users of the hub"
hub_changed=yes
if [ -z "$user_id" ]; then
  user_id="$(headscale users create probe -o json | jq -er .id)" || fail "could not create the user probe"
fi
# The key goes from ssh into a file, never into an argument.
headscale preauthkeys create --user "$user_id" --expiration 10m -o json | jq -er .key >"$tmp/auth.key" ||
  fail "could not create a key for the user probe"

start_group tailscaled --tun=userspace-networking --statedir="$tmp/state" --socket="$sock" --socks5-server="$PROXY" --port=0 >"$tmp/daemon.log" 2>&1
daemon_pid="$started_pid"
for _ in $(seq 1 150); do
  [ ! -S "$sock" ] || break
  kill -0 "$daemon_pid" 2>/dev/null || break
  sleep 0.2
done
if [ ! -S "$sock" ]; then
  tail -n 5 "$tmp/daemon.log" >&2
  fail "the private mesh daemon did not start"
fi
start_group tailscale --socket="$sock" up --login-server="$login_server" --auth-key=file:"$tmp/auth.key" --accept-routes --hostname="probe-$env" --timeout=60s >&2
wait "$started_pid" || fail "probe-$env could not join the mesh"
rm -f -- "$tmp/auth.key"

# Print the address of the operator host. A missing record prints nothing, without a warning.
# The DNS settings can arrive just after the join, so only the last answer counts as missing.
ops_address() {
  local host="dagster.ops.$domain" answer code address missing
  for _ in 1 2 3 4 5; do
    missing=no
    if answer="$(tailscale --socket="$sock" dns query --json "$host" A)" && code="$(jq -er .ResponseCode <<<"$answer")"; then
      case "$code" in
        RCodeSuccess)
          address="$(jq -r '[.Answers[]? | select(.Type == "TypeA") | .Body][0] // empty' <<<"$answer")"
          if [ -n "$address" ]; then
            printf '%s\n' "$address"
            return 0
          fi
          missing=yes
          ;;
        RCodeNameError) missing=yes ;;
      esac
    fi
    sleep 1
  done
  [ "$missing" = yes ] || warn "could not look up $host in the mesh, so MESH_OPS_ADDRESS is empty"
}

MESH_OPS_ADDRESS="$(ops_address)"
export MESH_OPS_ADDRESS
export MESH_PROXY="$PROXY" MESH_SOCKET="$sock" MESH_HUB_ADDRESS="$hub_ip" MESH_WORK_DIR="$tmp/work"

start_group "$@"
command_pid="$started_pid"
command_rc=0
wait "$command_pid" || command_rc=$?
exit "$command_rc"
