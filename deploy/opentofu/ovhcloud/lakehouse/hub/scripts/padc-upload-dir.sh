#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Makes an empty private upload directory (mode 0700, owned by the caller).
# Usage: padc-upload-dir <dir>
# It refuses a symlink and a directory of another owner.
set -eu

fail() {
  printf 'padc-upload-dir: %s\n' "$1" >&2
  exit 1
}

if [ "$#" -ne 1 ]; then
  fail "usage: padc-upload-dir <dir>"
fi
dir=$1
[ ! -L "$dir" ] || fail "$dir is a symlink"
if [ -e "$dir" ]; then
  [ -n "$(find "$dir" -prune -user "$(id -u)")" ] || fail "$dir has another owner"
fi
# A leftover split/ subdirectory can belong to root.
rm -rf -- "$dir" 2>/dev/null || sudo rm -rf -- "$dir"
mkdir -m 0700 -- "$dir"
