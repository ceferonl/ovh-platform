---
name: lighthouse-write-pr
description: 'Use before every `lighthouse forge pr create` in this repo (a PR, an MR on GitLab; the gate also stops `gh pr create` and `glab mr create`) — "make a PR", the push + PR choice in finishing-a-development-branch, or when pr-create-gate blocks. Verifies each acceptance criterion of the issue on the branch and writes the PR body itself — `Refs #N — <reason>` with an Evidence table of the proven criteria, or `No issue: <reason>` — without asking a question, interactive and headless alike. NOTE — not for closing an issue or checking after the merge: use lighthouse-close-issue instead; repairing a red PR is lighthouse-fix-pr.'
metadata:
  lighthouse: "core@v0.29.0-dev.183"
  binding: hard
  origin: own
---

# PR body with evidence

A PR names its issue with `Refs #N` (only `pr_gate.issue = optional` allows `No issue: <reason>`), and carries an evidence row for every acceptance
criterion it proves. `/lighthouse-close-issue` checks the rows again after the merge and closes the
issue. This skill verifies and writes that body; it never closes an issue itself. It asks no
question: interactive and headless (controller run, if present) the outcome is the same.

## When

- Before every `lighthouse forge pr create`, also "make a PR" and the choice push + PR in
  `finishing-a-development-branch`.
- When `.claude/hooks/lighthouse/run.sh pr-create-gate` blocks a PR or MR create.
- `/lighthouse-write-pr <nr>`. Without an argument the number comes from the branch
  `issue-<nr>-…` (`git branch --show-current`). No issue: `No issue: <reason>` is only allowed under `optional`, not under `required` or `evidence`; see
  *Read the gate setting* below.

## Read the gate setting

Once, before V1, read how strict the repo is about the issue:

```bash
lighthouse config pr_gate.issue
```

- rc 0 prints `optional`, `required` or `evidence`. An unset key prints `optional` (rc 0). rc 1 only comes from an older binary without the key or the
  command: treat it as `optional` and say so in the report. rc 2: the configuration is broken; stop and
  report it, no PR.
- No issue number and `optional`: the body gets `No issue: <reason>` (≥10 characters) and no
  milestone; skip V1–V3 (V2b still runs).
- No issue number and `required` or `evidence`: a PR without an issue is not allowed. Stop and
  report that the repo requires an issue; no PR, no question.

## V1. Read the issue

```bash
lighthouse forge issue view <nr>
```

Every checkbox under `### heading:acceptance_criteria` (any language variant) of `body` is one AC,
and each gets a verdict. Also note the DoD and `milestone.title`. `lighthouse forge` runs outside
the sandbox (`dangerouslyDisableSandbox: true`).

## V2. Evidence per AC

Look for evidence per AC on the branch: `git diff origin/<default branch>...HEAD`, run commands,
open files. What counts as evidence and what does *not*: B2–B4 of
`lighthouse-close-issue`. No evidence = `not`, also when it is probably done.

## V2b. Roborev review (only with `[review] roborev = "local"`)

The session that did the work reviews it before `lighthouse forge pr create`, so CI runs once, on code where
the findings are already processed. In a controller run the **build session** reviews, in V2b,
before its push and its handoff; the write-pr run never reviews: the run that starts with
`/lighthouse-write-pr <nr>` finds `done` at step 0 and changes no code. If the gate says `run` or
`classify` there, the build skipped V2b: no review and no processing, but
`lighthouse roborev-gate record --skip "build session ran no review"` and on to
V4. This step also runs with `No issue:`, where V1–V3 are skipped. One command per step, in this
order. Every command here runs outside the sandbox (`dangerouslyDisableSandbox: true`): the gate
reads the Codex budget, the review needs the network. Any other non-zero exit of `lighthouse roborev-gate` than exit 3 of `gate` (step 0) and exit 2
of `record` (step 3), such as `gate` exit 1 or a failing `classify`, `fixed` or `record`: report
it in the answer and skip the rest of V2b; V4 still adds the `body-line` output.

**Workflow route** (a controller run, if present, whose unpushed range — `origin/<branch>..HEAD`, or from the merge-base with `origin/<default branch>` when the branch is not on origin — touches `.github/workflows/` itself; what a merge of `origin/<default branch>` brings in does not count): every step runs on the push record — `gate --push` (no line threshold; a skip blocks the workflow pusher), `classify <raw>`, and every `record` with `--out <state>` (with `--done` also `--raw <raw>`, and `--security` as in step 3) from that gate output — and no `git push` follows: post the handoff with `next: push-workflows` (`/lighthouse-write-handoff`), the workflow pusher pushes. When the push record after V2b is not `done` (`gate --push` gave `skip`, or `record --skip`), post no handoff with `next: push-workflows`: run V2b again. When it cannot run (a Codex alarm, no `claude` on PATH), post a handoff to the human with the reason, never to the pusher. The write-pr run after that push reviews nothing: when `lighthouse roborev-gate body-line --push` prints a `roborev-lokaal` marker, skip V2b, and V4 takes that line instead of `body-line`.

0. **Gate.**

   ```bash
   git fetch origin <default branch>
   lighthouse roborev-gate gate
   ```

   One JSON object. Every `verdict` except `off` carries `state` and `raw`, absolute paths: take
   them literally, never build a path yourself.

   | `verdict` | Do |
   |---|---|
   | `off` | skip this section; V4 gets no roborev line and no comment |
   | `skip` | on to V4: the gate recorded the reason, the body repeats it |
   | `done` | on to V4: this branch was reviewed and processed already (a restart) |
   | `classify` | step 2, without a review: raw output of an earlier run is there |
   | `run` | step 1 |

   In a run started with `/lighthouse-write-pr <nr>`, `run` or `classify` do not mean step 1 or 2:
   `lighthouse roborev-gate record --skip "build session ran no review"`, on
   to V4.

   Exit 3 (`COULD NOT CHECK`): no PR; report the message.
1. **Review** (`run` only), with `<agent>`, `<range>`, `<raw>` and `<review_types>` (`default`, or
   `default,security` when the diff touches a sensitive path) from the gate output:

   ```bash
   timeout 540 roborev ci review --agent <agent> --ref <range> --review-types <review_types> > <raw> 2>&1
   ```

   `<agent>` is `codex`, or `claude-code` when the Codex budget is in `fallback`; never pass a fixed agent.

   In the foreground, with Bash timeout `600000`: start no background work (controller run, if
   present). What follows depends on `<review_types>`.

   - `default`: exit 124 is the timeout:
     `lighthouse roborev-gate record --skip "review faalde: timeout na 9 min"`, then V4. Every
     other exit code goes to step 2: roborev exits 0 also with findings, so the exit code alone is
     no failure signal.
   - `default,security`: a failed security run must not cost the review. With `default,security`,
     whatever the exit code, judge the raw first with `lighthouse roborev-gate classify <raw>`
     (explicit path: it records no skip in the state), also after exit 124. Only when that gives
     `done`, go on to step 2 (bare `classify`, as for `default`). A skip that is a real failure
     means: run the command once more with `--review-types default`, and record at step 3
     `--security` with the text `overgeslagen: security-run faalde (<reason>)`, passed as at
     step 3. `<reason>` is the `reason` of the `classify` skip, or `timeout` for exit 124. A clean
     run is no failed run: `Review Passed` gives `done` at `classify`, as does a review whose
     findings it reads; a `Combined Review` that `classify` skips with `bevindingen onleesbaar`
     does count as failed. When the rerun fails too, skip as with `default`: for exit 124 the
     `record --skip` above, otherwise step 2, which records the skip.
2. **Classify.**

   ```bash
   lighthouse roborev-gate classify
   ```

   `verdict` `skip`: on to V4; the script recorded the reason. `done`: step 3, with `sha` and
   `findings` from this output.
3. **Process, one round** (`done` only). First the findings a commit on the branch already
   fixed (a run broken off halfway):

   ```bash
   lighthouse roborev-gate fixed
   ```

   Each one listed is `fixed` in that commit; do not judge it again. For every other finding
   follow `superpowers:receiving-code-review`: fix it or refute it with a reason, with
   these severity rules (high and medium seriously; a low only if
   the fix is trivial, otherwise `left`). Every fix is a commit of its own whose body has the
   line `roborev: <path>:<line> (<severity>)`, with `path`, `line` and `severity` as `classify`
   printed them (a finding without `path` gets no such line).

   Write the decisions to a JSON file in the scratchpad or `$TMPDIR`: a list with one object per
   finding, keys `path`, `line`, `severity` (as `classify` printed them), `uitkomst` (`fixed`,
   `refuted` or `left`), `commit` (the fix commit, else `null`) and `reden` (the reason, `null`
   with `fixed`). Record them, with `<sha>` the `sha` of `classify` and `<range>` the `range`
   that `gate` printed at step 0, the reviewed range (the fix commits came after it):

   ```bash
   lighthouse roborev-gate record --done <sha> --decisions <file> --range <range> --security "$(cat <<'SECURITY_TEXT'
   <security>
   SECURITY_TEXT
   )"
   ```

   `<security>` is the `security` of the `gate` output, or the text of the rerun above. It can hold
   file names, which are untrusted: it goes in verbatim between the lines of a heredoc with a quoted
   delimiter. That is a quoted heredoc: the shell never expands the text, so `$(...)` and backticks
   in a file name stay text. Never edit it into the shell line. Write the `<reason>` text of the rerun the same way. After a
   `classify` verdict at step 0 (a restart, no review in this run) there is no `range`: leave out
   `--range`, and pass `--security "onbekend: herstart na de review"`.

   Exit 2: the decisions do not match the findings one to one, or one is inconsistent; the
   message says which. Fix the file and record again. No second review, also when a fix changed
   a lot. Then check whether the branch is already on origin:

   ```bash
   git ls-remote --exit-code origin <branch>
   ```

   Exit 0: push the fix commits before V4, so CI runs once, on the processed code:

   ```bash
   git push origin HEAD
   ```

## V2c. Docs row, spec and plan

Only with `Refs #N`; with `No issue:` skip this section. It runs after V2b, in the worktree of
the branch.

**Docs row.** Every `Refs` PR proves one criterion more than the issue names: each area the
branch affects has its area doc updated in the same PR. After `git fetch origin <default branch>`:

```bash
lighthouse architecture affected
```

It prints one line per affected area, `<area> <area doc> touched|untouched`; a file belongs to
an area through the front matter of the area docs.

| Exit | Do |
|---|---|
| 0, with lines | the row `Docs` (below) |
| 0, without lines: no area affected, or `off` on stderr (no `[paths] architecture`) | no `Docs` row, no note |
| 1 | per `untouched` area, update its area doc with what the branch changes there (packages, main flows, invariants, rejected approaches), in a commit of its own `docs(architecture): …` in the artefact language; push it when the branch is on origin; run again |
| 3 (`COULD NOT CHECK`; 2 with an older binary) | no row; below the table, as an open criterion: `Docs` — `not measurable`: the reason on stderr |

The row: the AC cell starts with `Docs` instead of a number (it is no criterion of the issue),
in the artefact language, e.g. `Docs updated`. Command `lighthouse architecture affected`,
Result the output line of one touched area, literally.

An affected area that rightly needs no doc change (a pure refactor, a test fix) you leave out
with `--except <area>` (repeatable), and the reason goes into the AC cell:
`Docs updated (except usage: only a test fix)` with the command
`lighthouse architecture affected --except usage`. An excepted area counts neither in the
output nor in the exit code. Only a reason that carries the exception: `/lighthouse-close-issue`
judges it. When every affected area is excepted, the output is empty: no row, and below the
table `Docs — every affected area excepted: <area>: <reason>`.

**Spec and plan.** Before `lighthouse forge pr create`, post the newest version of each spec
and plan of the issue (the documents V4 lists under *Open review points*), from the worktree
and outside the sandbox (`dangerouslyDisableSandbox: true`):

```bash
lighthouse post-artefact <nr> <path>
```

Unchanged content posts nothing. A work file (`git check-ignore -q <path>` exits 0) has no
other copy once the worktree is gone; never commit it. An error does not block the PR: report
the `artefact:` line.

## Verdicts

The three of B3 in `lighthouse-close-issue` (`demonstrably done`, `partly`, `not`), plus one:

| Verdict | Meaning |
|---|---|
| `after merge` | the AC depends on something that can only happen after the merge: a deploy, a measurement over days, a check on the always-on host (`host.toml`), or a property that can only be measured once the PR exists |

## V3. Choose the form

The form is always `Refs #N — <reason>`, never `Closes`, on one line (reason ≥10 characters).
The reason says that `/lighthouse-close-issue` runs the rows after the merge and closes the issue.
Below it a heading `### Evidence #N` with one row per AC that is `demonstrably done`; the AC cell starts with
the number of the criterion in the issue (`1. …`), and the `Docs` row of V2c, whose AC cell starts
with `Docs`. Below the table each open criterion (`partly`,
`not`, `after merge`) with its verdict and what is still needed. A row for an open criterion does
not exist: `lighthouse evidence run --before-pr` fails on a row that does not hold. Every criterion open:
no table.

With `pr_gate.issue = evidence` the `### Evidence #N` table is mandatory. When every criterion is
open there is nothing to prove and `Refs` cannot pass: report that and stop, as the gate would
block, without inventing a row for an open criterion.

`Closes` stays valid for a PR a person opens without this skill. This skill never writes it: the
merge would close the issue before the check after the merge. Nor any other closing keyword: which
words close an issue on each forge (GitLab also closes on `implements`) is
`../lighthouse-forge/<kind>.md §sluitwoorden`, with `<kind>` from `lighthouse config forge.kind`. <!-- lighthouse: allow-language — the section name of the forge reference -->

## Documents of the linked issues

Read the taxonomy file with `lighthouse config paths.labels`.
rc 1 (not set), or a path to a file that does not exist: there is no taxonomy file; skip this
section, with no note in the body. The same when the file has no label with a `Document` column
entry. rc 2: the configuration is broken; stop and report it, no PR.

For every `Closes #N` and every `Refs #N` of the body, read the labels:
`lighthouse forge issue view N --field labels`. For each label that has a `Document` in the taxonomy file, ask:
does the branch deliver what the issue changes?

- With `Closes #N`: yes.
- With `Refs #N`: judge from the diff and the AC of the issue.

Yes: update the document the way the taxonomy file describes, commit it and push it before
`lighthouse forge pr create`. No: do nothing, and leave no note in the body.

A re-run writes nothing twice: when the update the taxonomy file describes is already in the
document on this branch (the branch diff touches it for #N), the step is done.

## Changelog fragment (if present)

Only if present: `changelog.d/.lighthouse` in the repository root. Otherwise skip this section.
The release workflow rolls each PR's fragment into `CHANGELOG.md`, so a PR that changes anything
a user can notice adds one. First look at what the branch already adds:
`git diff --name-only --diff-filter=A origin/<default branch>...HEAD -- changelog.d/`. A change
that already has a fragment there gets no new one; a re-run of the skill (after a `pr-create-gate`
block, say) writes nothing twice.

For each change without a fragment, write one before `lighthouse forge pr create`, commit it on
the branch and push. The file is `changelog.d/<branch>.md`, a `/` in the branch name becoming `-`. For the
branch's next fragment, or a name held by an open fragment of another branch, take the first free
`-<n>` from 2 (`<branch>-2.md`, `<branch>-3.md`). The format is front matter with exactly one
`type:` line between two `---` lines, then one to three sentences:

```
---
type: fixed
---
`lighthouse init` no longer fails on a repository without a `docs/` directory.
```

- `added`: new behaviour a user can use.
- `changed`: existing behaviour that works differently now.
- `fixed`: a defect that no longer occurs.
- `removed`: behaviour that is gone.
- `internal`: what a user does not notice (developer docs, tests, CI); it stays out of the release notes.

Pick the type from the diff and the AC. Write the text in English for a user, whatever
`[project] language` is.

## Evidence rules

`/lighthouse-close-issue` runs every row again after the merge on `origin/<default branch>`, so
every row must be repeatable:

- no branch-relative command (`origin/main...HEAD`, `HEAD~`, `@{u}`);
- the Command cell is one single command between backticks, without pipe, `;`, `&&`, `$(…)` or
  redirect, and it is on the Evidence allowlist below. If an AC has to be proved outside it, it is
  no Evidence row: find a command on the list, or it becomes `after merge`;
- the Result cell is a stable fragment of the output: no line number and no test count that moves
  with the default branch. The verdict is in the exit code; Result is a literal substring of the
  output.

A `|` inside a cell is written as `\|` (markdown); inside quotes that becomes a plain `|`, bare it
stays a pipe and the row is invalid.

**A UI row with a screenshot (only with `evidence.ui_command` set; check with
`lighthouse config evidence.ui_command`).** Without `evidence.ui_command` nothing changes: no UI
row, no image in a Result cell. With it, a criterion about what a user sees may carry a UI row:

- the Command cell is the UI test command from the allowlist below, with the test paths;
- the Result cell is the fragment, then the image as markdown: `<fragment>` followed by
  ` · ![<alt>](<link>)`; take a short alt, such as the criterion id;
- to get the link: run the UI test so it writes the PNG, then run
  `lighthouse evidence publish <png> --issue <nr> --command '<cell>'` (`<cell>` is the Command cell
  of the row) and put the link it prints in Result. A link you did not get from that command is
  not accepted, and a picture without that provenance does not count.

## Evidence allowlist

At argv level, complete; the same list as `lighthouse evidence` (the
source) and `/lighthouse-close-issue`. Always: `argv[0]` is the bare name (no `/usr/bin/grep`, no `FOO=1 grep`), an
option not on the list is refused, an option with `=` and an empty value too.

| Command | Allowed | Not allowed |
|---|---|---|
| `grep` | fixed-text, regex and output options (`-F`, `-E`, `-i`, `-n`, `-r`, `-l`, `-c`, `-v`, `-w`, `-x`, `-o`, `-q`, …), `-e`, `--include`, `--exclude`, `--`, paths | — |
| `git grep` | the flags of `grep` without `-r`/`-R`/`-s`; as a value option only `-e`; `--`, refs and paths | `-O`, `--open-files-in-pager`, `--include`, `--exclude`, `--regexp` (write `-e`), branch-relative refs |
| `test`, `ls`, `wc`, `cat` | `test`: any expression; `ls`: `-l`, `-a`, `-A`, `-1`, `-d`, `-R`, `-h`; `wc`: `-l`, `-w`, `-c`, `-m`; `cat`: `-n`; paths | any other option |
| `git log`, `git show`, `git ls-files` | only `--oneline`, `--stat`, `--name-only`, `-n <number>`, `--format=`/`--pretty=` (only with `=`), `--grep=`, `--`, refs and paths | any other option (among them `--output`, which writes); `%G` in `--format`/`--pretty` (starts gpg); branch-relative refs (`..`, `@{`, `~`, `^`); global git options before the subcommand (`git -c`, `git -C`, `--git-dir`) |
| `uv run pytest` | `uv run pytest` or `uv run --with pytest pytest`: only paths under the test directory `lighthouse config test_gate.evidence_test_dir` (default `tests/`, or the directory itself, with `::<test>`), plus `-q`/`-v`, `--collect-only` and `-m <marker expression>` (letters, digits, `_`, spaces, parentheses) | any other option (`-p`, `-o`, `-k`, `--`), `-m` with other characters, any path outside that directory, any `uv run` option other than exactly `--with pytest` |
| `gh api <path>` | GET with `--jq`/`-q`; a path, not a URL | `-X`/`--method`, `-f`/`-F`/`--field`/`--raw-field`, `--input`, `-H`/`--header` |
| `gh api graphql` | exactly one `-f query=…` without `mutation`, plus `--jq` | any other field flag |
| `gh issue view`, `gh pr view` | exactly one number or github.com URL, `--json`, `--jq`/`-q`, `--repo`/`-R`, `--comments`/`-c` | `--web`/`-w` (starts a browser); no number (gh then falls back on the branch of the cwd) |
| `lighthouse forge issue view`, `lighthouse forge issue search`, `lighthouse forge issue blockers`, `lighthouse forge pr view`, `lighthouse forge milestone view` | exactly one argument (a number; the text for `issue search`, the title for `milestone view`), plus `--field`; `issue view` also `--comments` | every write form (`create`, `edit`, `comment`, `block`, `status`), `--`, any other option |
| `lighthouse forge issue list`, `lighthouse forge milestone list`, `lighthouse forge label list` | no argument, `--field`; `issue list` also `--state`, `--label`, `--milestone`; `milestone list` also `--state` | any other option |
| `lighthouse forge api <path>` | a GET: one path, at most one `-X GET` | `-f`/`-F` (a write, never in Evidence), any other `-X`, a URL, a `graphql` segment, a `..` segment, a `%` in the path |
| `lighthouse architecture affected` | no argument, `--commit <sha>`, `--except <area>` (repeatable) | a positional argument, `--`, any other option |
| `<ui_command> <path>…` (only with `evidence.ui_command` set) | the command of `lighthouse config evidence.ui_command`, then only paths under the test directory `lighthouse config evidence.ui_test_dir`, each with an optional `:<digits>` | any other option, any path outside that directory; without `evidence.ui_command` the row does not exist |

The test directory is `lighthouse config test_gate.evidence_test_dir`.
A `--jq` expression may not contain `env`, `$ENV` or `input`/`inputs`. Extending the list is a
change of this skill *and* of `lighthouse evidence`, never something a PR body can do.

Check each row as soon as you write it:

```bash
lighthouse evidence check '<Command cell>'
```

Exit 0 (silent) = allowed; exit 1 + reason = choose another command.

Before the PR, only if the body has a table, run all rows together, outside the sandbox
(`dangerouslyDisableSandbox: true`, otherwise every `gh` or `lighthouse forge` row is
`heading:evidence_unmeasurable`):

```bash
lighthouse evidence run --issue <nr> --body-file <path> --cwd . --before-pr
```

Output (stderr included): a table `heading:evidence_table_head`. Every row must be
`heading:evidence_holds`; another row goes out of the table, and that criterion becomes open (it
needs another command, or it is not proved).

| Exit | Meaning | Do |
|---|---|---|
| 0 | all `heading:evidence_holds` | on to V4 |
| 1 | ≥1 `heading:evidence_fails` or `heading:evidence_invalid` | repair the row or take it out |
| 2 | no valid `Evidence #N` table (`heading:evidence_closes_without_block`) | repair the body |
| 3 | `COULD NOT CHECK` (body unreadable, `--cwd` not a directory) | blocks: no PR, report it |
| 4 | no deviation, but ≥1 `heading:evidence_unmeasurable` | blocks: take the row out, or run again outside the sandbox |
| any other | unknown | blocks: no PR on untested evidence |

## DoD

Goes to `## Verification` and does not decide which criteria get a row ("code reviewed" can never
be true before the merge). Exception: if the tests are not green, the skill makes no PR and
reports that.

In Claude Code the commit gate (`.claude/hooks/lighthouse/run.sh commit-test-gate` runs the test command
after every `git commit`, on the files of that commit) proves only the files of each commit, not the
suite. The suite evidence is CI on the PR: write `suite: CI` in `## Verification`, and do not run the
full suite by hand. A red outcome of the gate on this branch that no later commit fixed means the
tests are not green, and so does a `COULD NOT CHECK` that is a gate that could not run (command not
found, killed by a signal, memory pressure). One `COULD NOT CHECK` is not that: the project's own
choice, worded `the test command stopped with exit code <n>, listed in test_gate.unchecked_exit_codes`.
It does not block the PR: write `tests: not checked (exit code <n>, listed in
test_gate.unchecked_exit_codes)` in `## Verification`, next to `suite: CI`. Only Outside Claude Code (OpenCode, Codex) do you run
the suite yourself, with the command from
`lighthouse config test_gate.command` (rc 1: no test command
configured; say so in `## Verification`).

## V4. Body file and command

Write the body from `.github/pull_request_template.md` to the scratchpad or `$TMPDIR`, in a
separate step (the Write tool), not in the same Bash call as `lighthouse forge pr create`: the
PreToolUse hook reads the file before the command runs.

Open review points: give the spec and plan documents of the issue to
`lighthouse plan-review-record pr-open-points <path>...`. Find them by name, not in the diff,
where a work file never is: the files `*-issue-<nr>-*.md` (the name starts with the date) under
`lighthouse config paths.specs` and `lighthouse config paths.plans` in the worktree, plus every
tracked spec or plan the branch adds or changes, also one in an older directory or with a name
without the issue number:

```bash
S=$(lighthouse config paths.specs) && P=$(lighthouse config paths.plans) || exit 2
ls -1 "$S"/*-issue-<nr>-*.md "$P"/*-issue-<nr>-*.md 2>/dev/null
git diff --name-only --diff-filter=d origin/<default branch>...HEAD -- '*specs/*.md' '*plans/*.md'
```

Each path once. The script follows the spec
from the **Spec:** line of a plan itself, also when that spec is already on the default branch.

A second source is the executor's deferred minors and parked findings. Read them from the ledger
`.superpowers/sdd/<plan-basename>/progress.md` in the worktree: every line containing
`minor (deferred)` (as `Task <N>: minor (deferred): …` from subagent-driven-development, or
`Final: minor (deferred): …` from executing-plans) and every line
`Task <N>: parked — <finding> — Ruling: …`. The `Task <N>: complete (…, <K> parked)` lines are
counts, not findings: skip them. When the executor ran in this same session, its final message is
the source instead. These lines go unchanged under the same `## Open review points` section
(named here only inline between backticks), together with the `pr-open-points` output; there is
no `Deferred items` section.

If the output of both sources together is not empty, put it unchanged as a section of its own
`## Open review points` in the body; if both are empty, leave the section out. A ledger that is
absent with no final message in context (superpowers 7.1 deletes the workspace when the final
review is clean) is not the same as empty: then say in one line in `## Verification` that the
executor's deferred findings were not readable. It is no Evidence row and does not count in the AC
count of `pr-create-gate`. Name the headings here only inline between backticks: a line that
starts with `## ` breaks the V4 section the tests cut out.

Roborev line (V2b ran): add the output of `lighthouse roborev-gate body-line`
to the body as a line of its own, outside the Evidence block. It is the marker
`<!-- roborev-lokaal: <sha> agent: <agent> -->` after a review, `Roborev overgeslagen: <reason>` after a skip, and
empty with `off` (then no line). After a `done` review it has a second line,
`Roborev security-review: <text>`; keep both lines.

Then give the command. The branch is on origin first (`git push -u origin HEAD`):
`lighthouse forge pr create` pushes nothing, and opens the PR (an MR on GitLab) from the current
branch into the default branch.

```bash
lighthouse forge pr create --title '<title>' --body-file <path> --milestone '<milestone>'
```

No `--repo`: the wrapper always opens the PR in `forge.repo`, also in a clone of a fork, where a
bare `gh` would pick the upstream repo. `--title` always: the command refuses to run without it.
Single quotes, so the shell executes nothing in the title. `--milestone` (a title) only if the
issue has one; with `No issue:` never. The body comes only from `--body-file`, which the hook
reads.

Roborev comment, only after a `done` outcome of V2b (also when every finding was refuted). Right
after `lighthouse forge pr create`, with `<nr>` the number it printed, and `<state>` and
`<raw>` literally from the output of `lighthouse roborev-gate gate` (after a restart, run `gate` again;
never build a path yourself):

```bash
lighthouse roborev-comment render --pr <nr> --bron lokaal --state <state> --raw <raw> > <file>
```

```bash
lighthouse forge pr comment <nr> --body-file <file>
```

`lighthouse forge` outside the sandbox. If `lighthouse forge pr comment` fails, report it: the state and the raw output stay
on disk, so a second try needs only these two commands.

## V5. After the PR

Only if `lighthouse forge pr create` opened a PR for an issue (`Refs #N`); with `No issue:` V5 is skipped. The issue stays open until the check after the merge.

- Interactive: watch the PR until it is merged, then `/lighthouse-write-handoff` with as first step
  `/lighthouse-close-issue <nr>`, to run after the merge (the row "work done, issue can be closed").
  Watch with a background wait on `lighthouse forge pr checks <pr>`, never a foreground `sleep`:
  - A `fail` check, or `mergeable: conflicting` in `lighthouse forge pr view <pr>`:
    `/lighthouse-fix-pr <pr>` (if installed), then watch again. When the same check is red on
    `origin/<default branch>` too, the cause is not on the branch: find the open PR that fixes the
    default branch, wait for its merge, merge `origin/<default branch>` into the branch, push and
    watch again.
  - No `fail` or `pending` check and `mergeable: mergeable`: squash-merge it as
    `../lighthouse-forge/<kind>.md §merge` says, with `<kind>` from `lighthouse config forge.kind`.
  - A `cancel` check is no `fail`: it was cut off (a time-out, or a run a newer one superseded),
    not red, and it does not stop the merge. When the forge refuses the merge on it (a required
    check), rerun that run once as `../lighthouse-forge/<kind>.md §ci` says and watch again; when
    it is cut off a second time, or §ci names no rerun, report it and stop watching.
- Controller run, if present (the prompt ends in `(issue #<nr>, controller-run)` or
  `LIGHTHOUSE_CONTROLLER_RUN` is in the environment): `/lighthouse-write-handoff` posts
  `next: /lighthouse-close-issue <nr>`. Then stop.
- No PR opened: no handoff to close-issue. In a controller run use `lighthouse ask` when the person
  must choose; otherwise the run ends.

## Shape of the evidence block

```markdown
## Related issues

Refs #1091 — /lighthouse-close-issue runs these rows after the merge and closes the issue

### Evidence #1091

| AC | Command | Result |
|---|---|---|
| 1. Template and skill describe both forms | `grep -F 'Evidence #' .github/pull_request_template.md` | `### Evidence #` |
| 3. Hook blocks a body without a form | `uv run pytest tests/test_pr_create_gate.py -q` | `passed` |

- 6. Development panel shows the PR — `after merge`: <what is still needed>
```

## Counterpart

`.claude/hooks/lighthouse/run.sh pr-create-gate` (PreToolUse on `Bash`) enforces the form at every
PR or MR create. It recognises `lighthouse forge pr create`, and also `gh pr create` and `glab mr create`
(and their `new`). No valid form, or a body that does not come from a literal value or a body file → block. Under
`Closes #N` the hook counts the rows against the criteria; under `Refs #N` it checks a table on
form and does not count. If it cannot count the ACs of a `Closes` body (no forge token, a forge
error, no network), it lets through loudly with `AC count not measurable` — that is no pass, name
it in `## Verification`.

## Outside Claude Code

OpenCode and Codex do not run the hook. Check the body yourself then:

```bash
printf '%s' "lighthouse forge pr create --title '<title>' --body-file <path>" | lighthouse pr-body-gate "$PWD"
```

Exit 0 = fine (read the messages on stdout); 2 = blocked (reason on stderr); 3 = open quote; any
other exit = not checked, so no PR.
