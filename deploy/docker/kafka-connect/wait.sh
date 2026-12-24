# shellcheck shell=bash
# SPDX-License-Identifier: MPL-2.0
# wait_until <seconds> <command...>: run the command every 2 seconds until it succeeds.
# Print its last output and return 1 when the time limit passes.
wait_until() {
  local deadline=$((SECONDS + $1)) output
  shift
  until output=$("$@" 2>&1); do
    if ((SECONDS >= deadline)); then
      printf '%s\n' "$output" >&2
      return 1
    fi
    sleep 2
  done
}
