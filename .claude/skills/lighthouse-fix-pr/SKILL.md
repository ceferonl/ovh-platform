---
name: lighthouse-fix-pr
description: 'Use when an existing pull request in this repo is red or has merge conflicts, or when a green PR carries an unprocessed roborev review comment (findings without a `roborev-verwerkt` marker) — "fix pr 596", "fix 595", "612 has conflicts, fix it", "627 pr has errors", "PR 585 is red". Opens with one fixed diagnosis (status, checks, failure log, worktree) and works in the worktree of the head branch. NOTE — this skill stops as soon as the PR is green (and a roborev review is processed): closing the issue is lighthouse-close-issue, a review of the diff on content is caveman-review, and starting new work on an issue is lighthouse-start-issue. Not for a PR that only needs merging.'
metadata:
  lighthouse: "core@v0.29.0-dev.183"
  binding: default
  origin: own
---

# Fix PR Skill

From "fix 596" to a green PR. The skill adds no skill — it replaces the run-up, which in eight
measured turns asked the same four questions in five to eight separate calls.

## Domain

In scope: an **existing** PR in this repo (`forge.repo`) that is red or conflicts — diagnosis, the
worktree of the head branch, the fix, getting it green.

Second entry: a **green** PR with an unprocessed roborev review (section 6, only if present) —
the user starts it: "process the roborev review on 1407". The dispatcher (controller run, if
present) starts this skill after a finished run not only on a red PR but also on a conflict, an
unprocessed roborev review and a merge that failed. The tick merges a green PR of its own; this
skill never merges.

Not here: closing the issue (`/lighthouse-close-issue`), a review of the diff on content (a review
skill such as `caveman:caveman-review`), starting new work on an issue (`/lighthouse-start-issue`),
opening a PR (`/lighthouse-write-pr`), and the merge itself — the tick does that after a finished run, never this skill.

## 1. Diagnosis in one block

One Bash call, read-only, `dangerouslyDisableSandbox: true`. Replace `<nr>`.

```bash
set -uo pipefail
N=<nr>
PR=$(lighthouse forge pr view "$N" --comments 2>&1)
RC=$?
if [ "$RC" -ne 0 ]; then
  echo "no PR #$N — is it an issue? forge said: $PR"
  exit 1
fi
printf '%s' "$PR" | jq -r '"PR #\(.number) [\(.state)] draft=\(.draft) merge=\(.mergeable)\nbranch \(.head_ref)\n\(.url)\n\(.title)"'
B=$(printf '%s' "$PR" | jq -r .head_ref)

echo "=== checks ==="
CK=$(lighthouse forge pr checks "$N") || { echo "checks: forge error (see above)"; CK='[]'; }
printf '%s' "$CK" | jq -e 'length > 0' >/dev/null || echo "no checks"
printf '%s' "$CK" | jq -r '.[] | "\(.bucket)\t\(.name)\t\(.link)"'

if [ -z "$B" ] || [ "$B" = "null" ]; then
  echo "no head_ref in the PR JSON — stop here"
  exit 1
fi

echo "=== worktree ==="
git worktree list | grep -F -- "[$B]" || echo "NO worktree on $B"

echo "=== failure log ==="
if printf '%s' "$CK" | jq -e 'any(.[]; .bucket == "fail")' >/dev/null; then
  lighthouse forge pr checks "$N" --failed-log \
    | grep -aE '##\[error\]|FAILED | E {2,}|Process completed with exit code|Error: |^--- job ' \
    | tail -15 || echo "no failure line found — see 'A red job without a failed test'"
else
  echo "no fail check — red is then a conflict, a pending check or a run that did not start"
fi

echo "=== red cause ==="
if printf '%s' "$CK" | jq -e 'any(.[]; .bucket == "fail")' >/dev/null; then
  lighthouse red-cause "$N" || echo "red-cause: could not decide — read it as unknown"
else
  echo "no fail check — no red cause to read"
fi

echo "=== roborev ==="
if test -e .roborev.toml; then
  RB=$(printf '%s' "$PR" | jq -r '.comments[] | select((.author == "github-actions[bot]" or .author == "github-actions") and (.body | contains("roborev-pr-comment"))) | .body | @json' 2>/dev/null) \
    && RB=$(printf '%s\n' "$RB" | tail -1 | jq -r '. // empty' 2>/dev/null) || RB=""
  VW=$(printf '%s' "$PR" | jq -r '.comments[].body | split("\n")[] | select(contains("<!-- roborev-verwerkt:"))' 2>/dev/null) || VW=""
  [ -n "$RB" ] && printf '%s\n' "$RB" || echo "no roborev comment"
  [ -n "$VW" ] && printf '%s\n' "$VW" || echo "no roborev-verwerkt marker"
else
  echo "roborev: skipped — no .roborev.toml"
fi
```

The `=== roborev ===` part runs only if present (a `.roborev.toml` in the repo root) and shows the
**full** body of the last roborev comment, not only heading and verdict: section 6 works per
finding (path, line, severity), and a controller run (if present) gets only the PR number. Every
comment goes as one `@json` line out of the `comments` list that `lighthouse forge pr view --comments`
returns whole, so `tail -1` takes the last one.

Four things in this block are measured, not taste (the `=== roborev ===` part follows the same `|| echo` rule):

- **A guard right after `lighthouse forge pr view`.** If that call fails — `<nr>` was an issue, not a PR — the
  block stops with a message instead of reading on with an empty `$B`: without a guard an empty
  `grep -F -- ""` afterwards matches every line, and the failure-log part
  wrongly goes on to read a log.
- **No `|| true` after `lighthouse forge pr checks`.** It prints a JSON list and exits 0 also on
  failing or pending checks, so the block does not break off in exactly the case it is meant for;
  an empty list is "no checks".
- **`grep` on the error markers, not `tail -60`.** `pr checks --failed-log` prints the failed log of every
  red job under a `--- job <id> <name> ---` header. Measured on one run: the log was 8,284 lines,
  the failed test was on line 2,141, and the last 60 lines were `Post job cleanup`. The grep gave
  four lines on that same log, with the cause in them.
- **Every searching step has an `|| echo` branch.** A grep that finds nothing gives exit 1, and
  with `pipefail` "no output" then reads as "crashed".

**Route on `=== red cause ===` before you go on.** If `lighthouse red-cause` returned at least one red
check, and **every red check** is `environment`, and the `merge=` field of the diagnosis line is not
`conflicting` (any case; `unknown` is not a conflict), go to section 4 (environment) and stop: no worktree, no fix.
In every other case (a `code` or `unknown` check, an empty `[]`, a conflicting PR, or no red-cause
output) continue with section 2; a conflict still goes through sections 2 and 3.

## 2. Work in the worktree of the head branch

Never in the main checkout, and not in a fresh worktree from the default branch: the work belongs
on the head branch of the PR. `EnterWorktree` and `superpowers:using-git-worktrees` make a **new**
branch from `origin/<default branch>` and are therefore wrong here.

```bash
B=<head-branch>
ROOT=$(lighthouse config worktree.root) || exit 2
case "$ROOT" in /*|[A-Za-z]:*) ;; *) ROOT="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/$ROOT" ;; esac
WT="$ROOT/$(printf '%s' "$B" | tr / -)"
if git worktree list --porcelain | grep -qxF "branch refs/heads/$B"; then
  git worktree list --porcelain | grep -B2 -xF "branch refs/heads/$B" | head -1   # exists already
elif git rev-parse --verify --quiet "$B" >/dev/null; then
  git worktree add "$WT" "$B"
else
  git fetch origin "$B" && git worktree add "$WT" --track -b "$B" "origin/$B" \
    || echo "could not find $B on origin — does the branch still exist on the remote?"
fi
```

A relative `ROOT` hangs under the main checkout, also when this block runs inside another worktree: `--git-common-dir`
always points at the shared `.git`, never at the worktree's own. Without that anchoring
`git worktree add` makes a nested worktree under the current worktree, where cleanup rules do not
look. The `-x` on both `grep`s matches the whole line, not a substring: `refs/heads/issue-664`
otherwise also matches `refs/heads/issue-664-fix-pr-skill`.

Then prefix **every** command with `cd <worktree>` or `git -C <worktree>`. The cwd of the
persistent shell drifts back to the main checkout in the middle of a session, and a `sed -i` then
hits the wrong tree without warning.

## 3. The gates, and how to reproduce them locally

The red checks are steps of the CI workflows in `.github/workflows/`; the step name says which
gate failed.

| Red check | What fails | Reproduce locally |
|---|---|---|
| Tests | the test command of the repo | `lighthouse config test_gate.command` prints it; run it with `bash -c` (rc 1: no test command configured, read it from the workflow) |
| Quality ratchet (ruff) | a ruff counter in the baseline went up; pack/python, only if present | `test -e .lighthouse/scripts/quality/ratchet.py && uv run python .lighthouse/scripts/quality/ratchet.py ruff` |
| Expo lockfiles | patch drift in the Expo lockfiles; pack/expo, only if present | `/lighthouse-refresh-expo-lockfiles` |
| Any other step | lint, type check, scan, licence | the command of that step in `.github/workflows/`; a step that cannot run locally (a signature) the contributor fixes themselves |

Gates before CI break the commit or the push, not the PR: `.claude/hooks/lighthouse/run.sh bash-write-check`
(per edit, with the gates of the language packs that are installed),
`.claude/hooks/lighthouse/run.sh commit-test-gate` (after each commit, on its files) and a pre-push hook, if present
(`test -x "$(git rev-parse --git-path hooks/pre-push)"`).
The `main-commit-gate` hook blocks a commit that lands on the default branch.

**With pack/python (if present): a `ty` zero without extras is no zero.** A module `ty` cannot
resolve makes *every* symbol from it `Unknown`, and on `Unknown` no type error is possible. Always
report with which extras you measure.

**Name the cause before you fix.** Before the first edit, write one cause sentence: "red because X, because Y". It names the failing step or test, and why it fails. "Now green" is not a cause. Put the sentence in the commit message of the fix, or in the PR comment when the fix is not a commit. Without that sentence there is no fix yet.

**A test that seems to contradict the specification: stop and report.** When the test and the issue's acceptance criteria disagree, change neither the test nor the code around it. A test that still pins behaviour the PR deliberately changed (per its issue) is not this case: update it. Name the test, the criterion it contradicts and what you saw in your answer (or in a PR comment), and stop.

## 4. A red job without a failed test

First read `=== red cause ===` of the diagnosis: `lighthouse red-cause` prints per red check
whether the cause is the environment (CI infrastructure, a registry, a runner) or the code of the
PR. The JSON field `conclusion` is Dutch; read it so: `omgeving` is `environment`, `code` is `code`
and `onbekend` is `unknown`. `reasons` says why, `--check <name>` limits it to one check.

- **`environment`** (red on the default branch too, the diff touches none of the failed packages,
  and the failure matches a known environment pattern): the code is not at fault. Look for an open
  issue first with `lighthouse forge issue search "<check name>"`. Create an issue
  with `lighthouse forge issue create`, or extend the open one about the same failure with
  `lighthouse forge issue comment`: name the check, the failed package and the `reasons`. Do not
  re-run the checks and push nothing. A push starts the same red round again. Report the issue and stop, **but only when every red check is `environment`**. With a mix
  (one check `environment`, another `code` or `unknown`) file or extend the issue for the
  environment checks, then continue with sections 2 and 3 for the rest.
- **`unknown`** and **`code`**: continue as before, with sections 2 and 3. `unknown` is also the answer
  when the default branch has no run of that check (`ci.yml` does not run on a push to it):
  the tool does not guess, so judge the log yourself.

Below: a red job where no test failed at all.

If a host-wide OOM kills a self-hosted runner, the job fails without a single test failing.
Recognition: in
the job list of the run (`../lighthouse-forge/<kind>.md §ci`, with `<kind>` from
`lighthouse config forge.kind`; on GitHub the run id is in the `link` column of `lighthouse forge pr checks`, on GitLab the `link` is the job URL with the job id, and the pipeline id comes from `lighthouse forge api "projects/<project>/merge_requests/<iid>/pipelines"`) the test step is at `"completed_at": null` while the job is `failure`, and the log is empty or 404s.

Linux only (systemd journal). On macOS: `log show --last 1h --predicate 'eventMessage CONTAINS "memorystatus"'`;
elsewhere, or without access to the runner host, skip the confirmation: a step without `completed_at` plus a
green local run is the recognition.

Confirm:

```bash
journalctl -k --since <time> | grep -i "Killed process"
```

You look for `Killing process <pid> (Runner.Worker)` and `Out of memory: Killed process <pid> (pytest)`.
Then run the CI selection locally; green there plus a step without `completed_at` means OOM. The
fix is the rerun of the failed jobs (`../lighthouse-forge/<kind>.md §ci`), not a code change.

## 5. Push once, and stop at green

Keep working on the branch and push only when it is done. Every push to an open PR starts a full
new round of checks, so "a quick update in between" costs a whole runner cycle and makes the check
history unreadable. Exception: a fix on a *red* check — that one does belong on it right away.
On the workflow route (a controller run, if present, whose unpushed commits `origin/<branch>..HEAD` touch `.github/workflows/` themselves; what a merge of `origin/<default branch>` brings in does not count) never push (`workflow-push-gate` blocks it): review them with V2b of `/lighthouse-write-pr` on the push record (`lighthouse roborev-gate gate --push`, as described there), then post the handoff with `next: push-workflows` and without `after:` (`/lighthouse-write-handoff`); the workflow pusher pushes.

As soon as `lighthouse forge pr checks <nr>` has no `fail` or `pending` and `mergeable` is `mergeable`: **report and stop**.
`mergeable: unknown` is not a conflict: re-read after a short wait.
Do not merge, do not review, do not close the issue. That "stop at green" does not hold while
section 6 is open: a green PR with an unprocessed roborev review is not done yet.
A dispatcher start after a failed merge finds the PR green: report that and stop; the failure
itself is in the 🤖 Returned that follows.

## 6. Process a roborev review (only if present)

Only if the repo has a `.roborev.toml`, the checks are green, the verdict in `=== roborev ===` is
`Changes require fixes` and there is no `roborev-verwerkt` line for that SHA. One round, no more:

1. Work in the worktree of the head branch (section 2).
2. Follow `superpowers:receiving-code-review` per finding: fix and commit, or refute with
   a reason. Read the severity critically: in one calibration the user found 3 of 4 tested
   `high` findings not `high`. Take high and medium seriously. Fix a low only if that is trivial.
   Every fix is a commit of its own whose body has the line `roborev: <path>:<line> (<severity>)`. The commit body of each fix carries a cause sentence (the finding, and why it holds), as in section 3.
3. Push once (section 5) — only if there is something to push. If you refute *all* findings,
   there is nothing to push and you skip this step.
4. Post **always** one answer comment, also if you pushed nothing and also if you refuted every
   finding: the marker is the signal that the round is done; without it a later fix-pr run
   processes the same review again. Under a controller run the dispatcher reads the marker: a
   review without one keeps the PR from merging and starts this skill, at most three times per PR.
   The comment comes from the renderer `lighthouse-write-pr` uses too, so both routes leave the
   same log. `<scratch>` is the scratchpad or `$TMPDIR`. Save the roborev comment, the same one
   the diagnosis shows.
   The forge calls here run with `dangerouslyDisableSandbox: true`, like the diagnosis:

   ```bash
   lighthouse forge pr view <nr> --comments | jq -r '.comments[] | select((.author == "github-actions[bot]" or .author == "github-actions") and (.body | contains("roborev-pr-comment"))) | .body | @json' | tail -1 | jq -r . > <scratch>/roborev-ci.md
   lighthouse roborev-gate classify <scratch>/roborev-ci.md
   ```

   If `classify` prints `verdict` `skip` (for instance `review faalde: bevindingen onleesbaar`),
   there is no `sha` to record: render and post nothing, name the reason in your answer and stop
   this section.
   Otherwise `classify` prints `sha` (literally from the heading `` ## roborev: Review Complete (`<sha>`) ``,
   or `Combined Review`) and the `findings`. Write the decisions to `<scratch>/decisions.json`: a
   list with one object per finding, keys `path`, `line`, `severity` (as `classify` printed them),
   `uitkomst` (`fixed`, `refuted` or `left`), `commit` (the fix commit, else `null`) and `reden`
   (the reason, `null` with `fixed`; for a low that is not trivial: `low, not trivial`). Then:

   ```bash
   lighthouse roborev-gate record --done <sha> --decisions <scratch>/decisions.json --out <scratch>/roborev.json --raw <scratch>/roborev-ci.md
   lighthouse roborev-comment render --pr <nr> --bron ci --state <scratch>/roborev.json --raw <scratch>/roborev-ci.md > <scratch>/comment.md
   lighthouse forge pr comment <nr> --body-file <scratch>/comment.md
   ```

   `record` exits 2 when the decisions do not match the findings one to one; the message says
   which, so fix the file and run it again. The renderer puts the marker
   `<!-- roborev-verwerkt: <sha> -->` at the top, then a one-line `roborev-log` block for scripts
   and a table with the outcome per finding: `fixed in <commit>`, `refuted: <reason>` or
   `left: <reason>`.
5. Stop — the marker is there then, also for a round without a push. Request no new review
   (no close and reopen) and no `roborev fix` or `roborev refine`. The user requests a new review
   themselves.

## Non-negotiable

- ✅ The diagnosis is one Bash call · ❌ four separate exploring calls
- ✅ Read-only diagnosis, mutation only after it · ❌ `git rebase` in the same block as the diagnosis
- ✅ Work in the worktree of the head branch · ❌ in the main checkout, or in a fresh worktree from the default branch
- ✅ `git worktree add <path> --track -b <b> origin/<b>` · ❌ `EnterWorktree` (makes a new branch from the default branch)
- ✅ `lighthouse forge` with `dangerouslyDisableSandbox: true` · ❌ without — Go's TLS is out then
- ✅ Grep on the error markers · ❌ `--log-failed | tail -60` (misses the error)
- ✅ Reproduce the gate locally before you push · ❌ push and see what CI says
- ✅ Stop as soon as the PR is green · ❌ go on into review, merge or `close-issue`
- ✅ If a gate fails on code: fix the code · ❌ loosen the config or `--no-verify`
- ✅ One processing round with always a marker comment · ❌ request a re-review or `roborev fix`/`roborev refine`
- ✅ A cause sentence ("red because X, because Y") in the fix commit or PR comment, before the fix · ❌ "now green" as the reason
- ✅ Stop and report a test that seems to contradict the specification · ❌ bend the test or the code around it to get green

## KPIs

| Metric | Target | Measurement |
|---|---:|---|
| Tool calls between fix prompt and the first mutating call | ≤ 2 | `lighthouse measure-fix-pr-kpi leadin` |
| Read-only `lighthouse forge`/`git` diagnosis calls before that mutation | ≤ 1 | `lighthouse measure-fix-pr-kpi diagnose` |
| Turns in which this skill loaded without a fix request in the prompt | 0 | `lighthouse measure-fix-pr-kpi mistrigger` |
| Turns in which the skill ran on into `lighthouse-close-issue` or `caveman-review` | 0 | `lighthouse measure-fix-pr-kpi scope` |

The command is the source of the numbers, not this text.

Row 3 is the bill for the ambient choice. Without that row "a sharp negative boundary" is a claim;
with that row it is a number that rises at the next measurement or does not.

Row 4 sees only a `Skill` call; a review done by hand in the same turn does not count.

## Known pitfalls

- **An issue and a PR do not share the number space.** A "fix 596" can mean
  an issue or a PR; `lighthouse forge pr view` is the test. In the eight measured turns it was always a PR.
- **The rtk proxy breaks `gh` JSON output.** See `../lighthouse-forge/<kind>.md §proxy`.
- **A merge conflict gives no fail check.** `mergeable: conflicting` is the signal (`mergeable: unknown`: the forge is still computing — read again, it is not a conflict); the
  failure-log part of the diagnosis block stays empty then and that is correct.
  A PR always has a pushed branch, so resolve it with `git merge origin/<default branch>` per the
  update rule in *Lighthouse: core*: resolve the conflicts once, commit the merge, push without force.
- **Links: absolute in chat, relative in files.** In a chat answer a link to a file that exists
  only on the branch must carry the full absolute worktree path: the IDE resolves chat links
  against the main checkout. In a `.md` file, relative instead;
  `.claude/hooks/lighthouse/run.sh md-link-check` blocks an absolute path there.
- **In auto mode the permission classifier refuses `git worktree unlock` and `git worktree remove`
  on a locked worktree.** Do not clean up then; report it.
