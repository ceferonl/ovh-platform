# lighthouse: core@v0.29.0-dev.183
# >>> lighthouse secret-scan >>>
# shellcheck shell=sh
# Written by `lighthouse init` from pack/core/scripts/secret-scan-block.sh; edit that file, not this block.
# Runs the secret scan before the rest of this hook (entire's line included) and hands the ref
# lines on stdin on to that rest. Every case where the scan cannot run refuses the push.
_lh_remedy="merge origin/<default branch> into this branch and rebuild, or run lighthouse self-update"
_lh_bin=""
_lh_stale=""
_lh_top="$(git rev-parse --show-toplevel 2>/dev/null)" || _lh_top=""
# The same choice as .claude/hooks/lighthouse/run.sh: the checkout binary only in lighthouse's own
# dev checkout, without .lighthouse/bin/use-path, and only when its stamp is HEAD. A stale one is
# the last resort, after lighthouse on the PATH.
if [ -n "$_lh_top" ] && [ -e "$_lh_top/.lighthouse/bin/use-path" ]; then
  _lh_remedy="put lighthouse on the PATH (go install ./cmd/lighthouse), or remove .lighthouse/bin/use-path to use the checkout binary"
elif [ -n "$_lh_top" ] && [ -x "$_lh_top/.lighthouse/bin/lighthouse" ] && [ -f "$_lh_top/cmd/lighthouse/main.go" ] &&
  grep -q '^version = "dev"' "$_lh_top/.lighthouse/manifest.toml" 2>/dev/null; then
  _lh_head="$(git -C "$_lh_top" rev-parse HEAD 2>/dev/null)" || _lh_head=""
  if [ -n "$_lh_head" ] && [ "$(cat "$_lh_top/.lighthouse/bin/stamp" 2>/dev/null)" = "$_lh_head" ]; then
    _lh_bin="$_lh_top/.lighthouse/bin/lighthouse"
  else
    _lh_stale="$_lh_top/.lighthouse/bin/lighthouse"
    _lh_remedy="rebuild the checkout binary: (cd \"$_lh_top\" && go build -o .lighthouse/bin/lighthouse ./cmd/lighthouse && git rev-parse HEAD > .lighthouse/bin/stamp), or merge origin/<default branch> into this branch and rebuild, or run lighthouse self-update, or create .lighthouse/bin/use-path to use the lighthouse on the PATH"
  fi
fi
if [ -z "$_lh_bin" ]; then
  _lh_bin="$(command -v lighthouse 2>/dev/null)" || _lh_bin=""
fi
if [ -z "$_lh_bin" ]; then
  _lh_bin="$_lh_stale"
fi
if [ -z "$_lh_bin" ]; then
  printf '%s\n' "pre-push: COULD NOT CHECK — no lighthouse binary (.lighthouse/bin/lighthouse or PATH); $_lh_remedy" >&2
  exit 1
fi
_lh_refs="$(mktemp)" || {
  printf '%s\n' "pre-push: COULD NOT CHECK — no temporary file for the ref lines" >&2
  exit 1
}
trap 'rm -f "$_lh_refs"' EXIT
trap 'rm -f "$_lh_refs"; exit 1' INT TERM HUP
if ! cat > "$_lh_refs"; then
  printf '%s\n' "pre-push: COULD NOT CHECK — the ref lines could not be saved to $_lh_refs" >&2
  exit 1
fi
_lh_rc=0
"$_lh_bin" secret-scan pre-push "$@" < "$_lh_refs" || _lh_rc=$?
case "$_lh_rc" in
  0) ;;
  10) exit 1 ;;
  *)
    printf '%s\n' "pre-push: COULD NOT CHECK — $_lh_bin secret-scan pre-push exited $_lh_rc (does this lighthouse know secret-scan?); $_lh_remedy" >&2
    exit 1
    ;;
esac
"$_lh_bin" vuln-scan pre-push "$@" < "$_lh_refs" || _lh_rc=$?
case "$_lh_rc" in
  0) ;;
  10) exit 1 ;;
  *)
    printf '%s\n' "pre-push: COULD NOT CHECK — $_lh_bin vuln-scan pre-push exited $_lh_rc (does this lighthouse know vuln-scan?); $_lh_remedy" >&2
    exit 1
    ;;
esac
exec < "$_lh_refs"
rm -f "$_lh_refs"
trap - EXIT INT TERM HUP
# <<< lighthouse secret-scan <<<
