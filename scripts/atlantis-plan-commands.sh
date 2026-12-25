#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Read changed file names (one per line) on stdin.
# Print the Atlantis plan comments to post, nonprod first.
# Usage: gh pr diff --name-only | sh scripts/atlantis-plan-commands.sh
set -eu

PAD_C='deploy/opentofu/ovhcloud/lakehouse'
MODULES="^${PAD_C}/modules/.+\\.tf\$"
# An env root plans on a change of a .tf file or of its DESTROY marker (#337).
ROOT_FILE='/([^/]+\.tf|DESTROY)$'

files=$(cat)

if printf '%s\n' "$files" | grep -Eq "^${PAD_C}/envs/(dev|stage)${ROOT_FILE}|${MODULES}"; then
  echo "atlantis plan"
fi
if printf '%s\n' "$files" | grep -Eq "^${PAD_C}/envs/prod${ROOT_FILE}|${MODULES}"; then
  echo "atlantis-prod plan"
fi
