#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Splits the secrets file of one environment into <out>/plan.secrets and
# <out>/apply.secrets. Usage: padc-split-secrets <source> <out>
# An error names the line number and an uppercase key only, never a value.
set -eu
umask 077
# In a UTF-8 locale, sh on macOS matches b to z with [A-Z].
export LC_ALL=C

fail() {
  printf 'padc-split-secrets: %s\n' "$1" >&2
  exit 1
}

if [ "$#" -ne 2 ]; then
  fail "usage: padc-split-secrets <source> <out>"
fi
src=$1
plan="$2/plan.secrets"
apply="$2/apply.secrets"
[ -f "$src" ] || fail "source is not a file"
[ -d "$2" ] || fail "output is not a directory"

: > "$plan"
: > "$apply"
n=0
while IFS= read -r line || [ -n "$line" ]; do
  n=$((n + 1))
  entry=${line#export }
  case "$entry" in
    '' | '#'*) continue ;;
    *=*) ;;
    *[!\ ]*) fail "line $n: not KEY=value" ;;
    *) continue ;;
  esac
  key=${entry%%=*}
  case "$key" in
    '' | [!A-Za-z_]* | *[!A-Za-z0-9_]*) fail "line $n: not KEY=value" ;;
  esac
  case "$key" in
    OVH_PLAN_* | PADC_PLAN_*)
      printf '%s\n' "$line" >> "$plan"
      ;;
    OVH_APPLY_* | PADC_APPLY_*)
      printf '%s\n' "$line" >> "$apply"
      ;;
    TF_VAR_*)
      printf '%s\n' "$line" >> "$plan"
      printf '%s\n' "$line" >> "$apply"
      ;;
    OKMS_ID | OKMS_REST_ENDPOINT | INTEGRATION_OKMS_ID | INTEGRATION_OKMS_REST_ENDPOINT) ;;
    # A key with a lowercase letter can be part of a value, such as base64.
    *[!A-Z0-9_]*) fail "line $n: unknown key" ;;
    *) fail "line $n: unknown key $key" ;;
  esac
done < "$src"

grep -q '^\(export \)\{0,1\}OVH_' "$plan" || fail "no OVH_PLAN_ line"
grep -q '^\(export \)\{0,1\}OVH_' "$apply" || fail "no OVH_APPLY_ line"
