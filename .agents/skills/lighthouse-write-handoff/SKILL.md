---
name: lighthouse-write-handoff
description: Write the start command for the next session. Use at the end of a phase, or when the user asks for "a command for a new session", "how do I start this in a new window", "give me the command", "hand-off", or /lighthouse-write-handoff. With an absolute path ending in `.handoff.md` (`/lighthouse-write-handoff <path>`) it writes the block to that file as a pause, as the usage gate asks. Produces one copy-paste-ready block with worktree, branch, goal, relevant background information (or a reference to it) and the first step with the slash command that session starts with.
metadata:
  lighthouse: "core@v0.29.0-dev.183"
  origin: own
---

# Write Handoff

One block of text the user pastes into a fresh session, after which that session can go on
without further explanation. No summary of what happened — that is in git and in the issue.
Instead: where the work stands and what the next step is.

Follows the rule **Fresh Context Per Phase**: one finished unit of work = one window. The
hand-off is the bridge between two windows.

## When to Use

- The user asks for it ("command for a new session", "how do I pick this up", "hand-off").
- A phase is done (plan written, PR open, spec ready) and the follow-up belongs in a clean context.
- You are running into the context limit and the work is at a natural seam.

Do not use in the middle of a task that can be finished in this window. The exception is the
pause form below: a usage limit stops the session whatever the task.

## Pause form: /lighthouse-write-handoff <path>

The argument is an absolute path that ends in `.handoff.md`; the usage gate passes one when
the usage window is full. This is a pause, not a phase transition. Without a path the skill
works as described below.

1. Push the branch, never the default branch, with `dangerouslyDisableSandbox: true`:
   ```bash
   B=$(lighthouse config forge.default_branch) || exit 2
   case "$(git branch --show-current)" in "$B"|closecheck/*) ;; *) git push -u origin HEAD ;; esac
   ```
   The resumed run can land on another node, where commits that were not pushed are missing.
   On a `closecheck/` branch (a close-check workspace) never push: nobody pushes that branch, and the next run reads the default branch.
   A failed push does not block the pause: its error line goes under `Watch out:`.
2. Build the block as in *Output format*. Add what is uncommitted (from `git status --short`),
   the resume moment (when the session may continue: the reset time the guard names) and, if
   you set a wake-up timer, its job ID.
3. Write the block to the path with Bash: `mkdir -p` the directory, write a temporary file in
   that same directory, then `mv` it onto the path, so a reader never sees half a file. The path
   lies outside the repo, so the write can fall outside the sandbox; ask for the permission
   that needs rather than choosing another path.
4. Show the same block also in the chat.

The pause form skips every other side effect of a phase transition, also when
`LIGHTHOUSE_CONTROLLER_RUN` is set: `lighthouse post-artefact` is skipped, the
*Controller mode* section is skipped (no `🤖` comment, no board status), there is no question
to the user, and the `/clear` suggestion is skipped. Then stop.

## Where a handoff belongs

A handoff belongs where the next step needs a clean context: the previous step used up a lot of
context, or the next step must judge independently. A handoff also belongs where the chain waits
for an external event, such as red CI or a merge. Workflow step 4 applies this rule.

## Workflow

1. **Decide the place.** In a worktree? Then the absolute path + the branch:
   ```bash
   git rev-parse --show-toplevel && git branch --show-current
   ```
   On the default branch without a worktree: say that the next session sets up a worktree
   *itself* (rule: worktree before the first write).
2. **Decide the state.** What is committed, what is still open?
   ```bash
   git status --short && git log --oneline -3
   ```
   Name uncommitted work explicitly — the next session must not trip over it.
3. **Decide the anchor.** Exactly one of: issue number, plan/spec path, or PR number.
   If there is a plan in the plans folder (`lighthouse config paths.plans`),
   use that path; otherwise the spec in the specs folder
   (`lighthouse config paths.specs`); otherwise the issue.

   **If the anchor is a spec or plan path and the issue number is known** (from the prompt or the
   branch `issue-<nr>-…`), post it on the issue,
   also in controller mode (if present) before the `🤖 heading:kind_handoff`,
   with `dangerouslyDisableSandbox: true`:
   ```bash
   cd <worktree> && lighthouse post-artefact <nr> <absolute path>
   ```
   The command is idempotent: without a content change it posts nothing. The anchor stays the
   path either way. A work file (`git check-ignore -q <absolute path>` exits 0) is posted without
   a commit and pushes nothing: never commit it. A tracked spec or plan must be committed, and
   if the forge does not know the commit yet, the command pushes the branch itself (only without
   an open PR, never the default branch). Put the `artefact:` line in the block under `State:`.
   An error does not block the handoff: the error line goes under `Watch out:`.
4. **Decide the first step, and it always carries a command.** One concrete
   action, not an agenda of five points — but *with* the slash command
   the fresh session starts with. A fresh session does not know the habits of this window:
   without a command it starts without a skill and does the work freehand.
   Route on what there is:

   | What there is | First step | Controller (if present) |
   |---|---|---|
   | a plan in the plans folder, not yet adversarially reviewed (review skill, if installed) | `/lighthouse-review-plan` on that plan | `choice` |
   | a plan, review converged, open points accepted, or skipped on a decision of the user | `/superpowers:subagent-driven-development` on that plan; at *Yes, native* (controller mode step 2, only a plan that meets the native criterion) `/superpowers:executing-plans` with `lane: native`; at the answer *interactive* (controller mode step 2, *Exception: a plan, not reviewed*) `/superpowers:executing-plans` | `offer` |
   | a spec, not yet adversarially reviewed (review skill, if installed) | `/lighthouse-review-spec` on that spec | `no` |
   | a spec, review converged or round limit with open points recorded, no plan yet | `/superpowers:writing-plans` on that spec | `choice` |
   | an issue, no spec yet, several designs possible | `/superpowers:brainstorming` | `no` |
   | an issue that already settles the HOW | `/lighthouse-start-issue <nr>` | `no` |
   | a bug or failing test | `/superpowers:systematic-debugging` | `no` |
   | build done, last commit green, no PR yet | `/lighthouse-write-pr <nr>` | `offer` |
   | work done, issue can be closed | `/lighthouse-close-issue <nr>` | `no` |
   | PR open, review needed | `/code-review` | `no` |
   | PR red (fix-pr skill, if installed) | `/lighthouse-fix-pr <pr>` | `offer` |
   | the next task waits for another issue or PR that is still open | no handoff with the same `next:`. Lay the relation first (`lighthouse-write-issue` 3e, if installed: `lighthouse forge issue edit <nr> --add-label <labels.blocked_issue>` and the `blocked_by` relation); then hand off with the same command as this phase: the tick parks an executing handoff while a blocker is open and starts it when that merges. A handoff that only says "wait for #N, else hand off again" restarts every tick; the tick returns the issue on the second identical one |
   | context full, same phase | the same command as this phase; if the previous handoff carries `lane: native`, the new one carries it too | as that phase (during a running plan review: `offer`) |

   The Controller column says what controller mode step 2 does (only if present; without a
   controller every row is `no`): `no` is only the plain
   block, without a question; `choice` is the choice in chat text (step 2, the two *Exception* paragraphs);
   `offer` is the `AskUserQuestion` from step 2. An unreviewed spec is `no`: the window that wrote
   it runs `/lighthouse-review-spec` itself if installed (`lighthouse-start-issue`, gate 4c), so this row is for
   another window (pause, context full). A controller run does not look at the
   column: it always posts. At `choice` for a plan you print two blocks in step 6 before the question: first *review*, then *interactive*; for a spec only *interactive*.

   The row "build done, last commit green, no PR yet" has a precondition: an interactive session
   never read `run.md`, and the write-pr run sees only what is on origin. So before you post or
   offer that handoff, run step V2b of `/lighthouse-write-pr` and `git push -u origin HEAD`.

   If no row fits, still choose explicitly: name the command you would run
   yourself. "Carry on where you left off" is not a first step.
5. **Name the pitfalls** this session learned and the next session
   would hit again: a hard gate, a service that is down, a test that
   only measures on one machine. At most three lines, only if they really exist.
6. **Print the block** in the format below, followed by the suggestion to run
   `/clear`. Print it in your last message of the turn, never before an `AskUserQuestion`:
   the question dialog hides the text written before it, and the user then sees no block.
   With a question (`offer`), ask first and print the block after the answer.

   **Start button.** If the harness offers a tool that suggests a new session with a start
   button (in the VS Code extension of Claude Code: `suggestSession`), call it once per block.
   `title` is the goal in a few words; `prompt` is the block itself, at most 1500 characters: if
   it is longer, shorten `Context:` to a reference. Then do not print the block in full: the card
   already shows it, and a second copy reads as a second handoff. In its place, in the last
   message, one reference line per block, in the language of the chat: the start button starts
   the session, and the user can ask for the block as text, for another harness or device. Asked
   for it, print the block in the format below. This holds for every block of this skill, also
   the blocks at `choice` (Controller mode step 2). Without such a tool, print the block in full,
   as above. No start button in the pause form, in a controller run (if present), or after the
   handoff went to the controller (Controller mode step 5): the controller starts that session itself.
7. **Read your own block back** before you hand it over. Is there a slash command on the
   `First step:` line? If not: back to step 4. This is the mistake this skill makes
   most often.

## Controller mode (only if present)

The controller stays outside lighthouse. It is present when `lighthouse.toml` has a
`[controller]` table (`grep -q '^\[controller\]' lighthouse.toml`); otherwise this whole section
is skipped: only the plain block, and report `controller: skipped — no [controller] in lighthouse.toml`
if the user asked for it.

The block also goes as a comment `🤖 heading:kind_handoff` on the issue, so that the controller's
tick starts the next phase itself. Two entries:

- **Controller run** (the prompt ended on `(issue #<nr>, controller-run)`, or `LIGHTHOUSE_CONTROLLER_RUN`
  is set in the environment: after a resume the prompt does not carry the suffix): always post,
  except when this run posted a question with `lighthouse ask` and no answer resumed it yet. Then
  post nothing, no block either, and stop without any further tool call: a handoff after the
  question becomes the last turn on the issue, and the answer then resumes nothing.
- **Interactive, after a phase**: offer it (see the Controller column in Workflow step 4). The user does not put the issue on the board and does not paste fields;
  this skill does that after one question.

1. **Issue number.** From the prompt, otherwise from the branch (`issue-<nr>-…`). If neither
   works: no comment, only the plain block.
2. **Offer** (only interactive, and only if the Controller column in Workflow step 4
   does not say `no`). At `no` you do not read the board status; if the issue is on `Controller` anyway, it stays there until the user moves it. Read the board status
   with `lighthouse forge issue status <nr>` (`dangerouslyDisableSandbox: true`, Go TLS). Exit 2: stop. Exit 1 (forge error): report `board: unknown — forge error` and post without a status change.
   `board: false` means no board and no label mode: report `board: skipped — no [forge.board] configured` and post
   without a status change. In label mode (`[forge] status = "labels"`) the command reads and sets the status label and `board: true` holds. No item ID is needed.

   **Exception: a spec, reviewed.** A spec whose review converged, or reached the round limit with
   its open points recorded, and no plan yet: usually the window that just ran
   `/lighthouse-review-spec` (if installed). No `AskUserQuestion` here either. You write in plain chat text, in
   this order, and end the turn after it:

   1. The block for **interactive** (format of step 6), with
      `First step: /superpowers:writing-plans <spec>`.
   2. Spec link, advice and question. The spec link is clickable: `[<file name>](<absolute path>)`.
      Form: `Spec is in [<file name>](<absolute path>). My advice: <option>, because <one criterion>.`
      `Interactive or controller?`

   Criteria for the advice, name one: **controller** when the review converged and writing the
   plan asks no decision of the user. **Interactive** when open points stayed after the review
   (`round_limit`, a block `heading:open_after_review` in the spec), or the plan needs a choice of
   the user. When in doubt: **controller**. Off the always-on host (`host.toml`): when
   `lighthouse config host-check` exits non-zero (exit 0: `host.controller = true`, or without
   that key a `tailscale_ip` bound on this machine), advise **interactive** and say why: the
   worktree does not exist there for the controller, and the controller would return the issue.

   - Answer *controller*: `next: /superpowers:writing-plans <spec>`, then step 5 (post) and
     step 6 (Status `Controller`).
   - Answer *interactive*: the block is already there; writing-plans runs in a fresh window. No
     comment, no status change.

   With an active predecessor (an open blocker in this repo without a merged PR) there is no
   question: the close is `wait for #<x>`, as in `/lighthouse-review-spec` if installed. Without an issue number
   (step 1) there is nothing to post: only the block for interactive, no question. A controller
   run does not ask this either: `/lighthouse-review-spec` (if installed) posts `next: /superpowers:writing-plans`
   itself.

   **Exception: a plan, not reviewed.** Here you ask no `AskUserQuestion`. You write
   in plain chat text, in this order, and end the turn after it:

   1. The block for **review** (format of step 6), with
      `First step: /lighthouse-review-plan <plan>` (if installed).
   2. The block for **interactive**, with `First step: /superpowers:executing-plans <plan>`.
   3. Plan link, advice and question. The plan link is clickable: `[<file name>](<absolute path>)`,
      not a bare path. Form:
      `Plan is in [<file name>](<absolute path>). My advice: <option>, because <one criterion>.`
      `Review, controller or interactive?`

   If the user chooses *review* or *interactive*, they paste the block and need not come back.
   Only *controller* still asks for an answer in this window. That also holds for the fourth
   answer, *controller (native)*; the question above does not name it, it is in the
   advice line and in the bullet below.

   Criteria for the advice, name one: **review** for several tasks with interfaces between
   them, for code or services, or for an irreversible step. **Skip** for one task that
   touches only markdown and whose tests pin the text. Then **controller** if no
   decision of the user is to be expected during the execution, otherwise **interactive**. When in doubt: **review**.
   **Controller (native)** you advise only for at most four tasks with few interfaces
   between the tasks, and if the execution asks no decision of the user; you name it in
   the advice line (`My advice: controller (native), because …`).

   - Answer *review*: the block is already there (if installed; otherwise the question has no *review* answer). No comment. If the user wants the plan review itself through the controller: `next: /lighthouse-review-plan <plan>` and steps 5 and 6.
   - Answer *controller*: `next: /superpowers:subagent-driven-development <plan>`, then
     step 5 (post) and step 6 (Status `Controller`). This also holds when the issue is already on `Controller`.
   - Answer *interactive*: the block is already there; the agent executes itself, in a fresh
     window. No comment, no status change.
   - Answer *controller (native)*: `next: /superpowers:executing-plans <plan>` plus the
     field `lane: native`, then step 5 (post) and step 6 (Status `Controller`). The controller
     starts it on Sonnet; only after this answer, never on your own initiative.

   A controller run does not ask this: there (if installed) `next: /lighthouse-review-plan
   <plan>` stays, because skipping needs a decision of the user. Without an issue number (step 1) there is nothing to post: then ask the question only with *review* or *interactive*, without *controller*.

   Only at `offer` (never at `choice` above): if it is already on `Controller`, post at once (step 5), except for the route *interactive*
   (above). Otherwise ask with
   `AskUserQuestion`: "Shall I add the handoff to #<nr> and put the issue on
   Controller?", with the options **Yes, now** (`when: now`), **Yes, at night** (`when: night`) and
   **No, I paste it myself** (only the plain block). If the reviewed plan meets the native criterion
   (at most four tasks, few interfaces between the tasks), a fourth option is added:
   **Yes, native** (`next: /superpowers:executing-plans <plan>` plus `lane: native`,
   `when: now`, then steps 5 and 6). The three other options stay. Ask before you print the block:
   at **No, I paste it myself** the block follows in the message after the answer (Workflow step 6).
   At yes: first post (step 5), then set the
   status (step 6). The other way round, a tick in between can see an issue on `Controller` without a handoff
   and start `/lighthouse-start-issue` itself.
3. **`next:` is exactly one command plus one argument.** Anything else the
   controller returns.

   | What there is | `next:` |
   |---|---|
   | a plan, not reviewed | `/lighthouse-review-plan <absolute plan path>`, if installed |
   | a plan, review converged or skipped on a decision of the user | `/superpowers:subagent-driven-development <absolute plan path>` |
   | a spec, not reviewed | `/lighthouse-review-spec <absolute spec path>`, if installed |
   | a spec, review converged | `/superpowers:writing-plans <absolute spec path>` |
   | build done, last commit green | `/lighthouse-write-pr <nr>` |
   | PR open | `/lighthouse-close-issue <nr>` — final handoff: the controller does not start it from the handoff, but after the merge of the `Refs` PR, as the close check |
   | PR red | `/lighthouse-fix-pr <pr>`, if installed |
   | the range touches `.github/workflows/` (build done, or a fix-pr run that fixed the PR) | `push-workflows` — no slash command; the step above says how: V2b first, `after:` only while there is no PR. The tick starts the workflow pusher, never a session |
   | issue without spec, design open | `/superpowers:brainstorming` — the controller returns the issue |
   | plan the user has to guide themselves (only controller run) | `/superpowers:executing-plans <absolute plan path>` without `lane:` — the controller never starts this: it returns it, the status stays `Controller` |
   | a plan, native on a decision of the user | `/superpowers:executing-plans <absolute plan path>`, with field `lane: native` — the controller starts it on Sonnet |
   | context full, same phase | the same command as this phase, and `lane: native` if the previous handoff carried it |

   A path is absolute and without spaces. At `/lighthouse-start-issue <nr>`, `worktree:` is the
   main checkout and `branch:` `main` (the default branch, `lighthouse config forge.default_branch`). Exception: the blocked restart from
   `lighthouse-start-issue` (controller run, the route line carries `— blocker #<x> open`) —
   then `worktree:` and `branch:` are the own worktree and branch of the issue. From `main`
   the controller puts an executing handoff on hold and never stacks.
   From a close-check workspace (branch `closecheck/…`), `worktree:` is the main checkout and `branch:` the default branch, also for `/lighthouse-close-issue`: never the `closecheck/` branch, which `IssueBranches` skips.
4. **`when:`** is `now`, unless the user chooses or asks for `night`.
5. **Post** the block, after a push. First push the branch, never the default branch, also when
   `lighthouse post-artefact` posted nothing (it pushes only as a side effect of a new
   tracked artefact). The next run can land on another node, and without the push it misses these
   commits. With `dangerouslyDisableSandbox: true`:
   ```bash
   B=$(lighthouse config forge.default_branch) || exit 2
   case "$(git branch --show-current)" in "$B"|closecheck/*) ;; *) git push -u origin HEAD ;; esac
   ```
   A failed push does not block the post: its error line goes under `Watch out:` in the block.
   On a `closecheck/` branch never push, as in step 1.
   Exception on the workflow route (a controller run, if present): when the unpushed range (`origin/<branch>..HEAD`, or from the merge-base with `origin/<default branch>` when the branch is not on origin) touches `.github/workflows/` itself (what a merge of `origin/<default branch>` brings in does not count), never push (`workflow-push-gate` blocks it): run V2b of `/lighthouse-write-pr` with `lighthouse roborev-gate gate --push` first, then post the block with `next: push-workflows`, `after: /lighthouse-write-pr <nr>` (only while there is no PR) and `roborev: <the output of lighthouse roborev-gate body-line --push>`; the workflow pusher pushes. When the push record after V2b is not `done` (`gate --push` gave `skip`, or `record --skip`), post no handoff with `next: push-workflows`: run V2b again. When it cannot run (a Codex alarm, no `claude` on PATH), post a handoff to the human with the reason, never to the pusher.
   Then post:
   ```bash
   H=$(lighthouse headings kind_handoff) || exit 2
   { printf '🤖 %s\n' "$H"; cat <<'EOF'
   issue: #<nr>
   worktree: <absolute path>
   branch: <branch>
   anchor: <anchor>
   next: <command> <argument>
   when: now

   ```
   <the block from Output format>
   ```
   EOF
   } > <scratch>/handoff.md && lighthouse forge issue comment <nr> --body-file <scratch>/handoff.md
   ```
   `<scratch>` is the session's scratchpad directory, otherwise a `mktemp -d` directory. The post runs
   only when the write succeeded; stop if it fails. In a controller run, `lighthouse forge issue comment` notes a failed post for the controller itself (`post-failed.json`), which posts it later; stop all the same. Run the comment call with
   `dangerouslyDisableSandbox: true` (Go TLS).
   Between the heading and the last field line there is no blank line: the parser stops at the first.
   For native there is an extra line `lane: native` between `next:` and `when:` (without
   a blank line); otherwise leave it out. The field is valid only next to
   `next: /superpowers:executing-plans <absolute plan path>`; elsewhere the controller returns it.
   The field names are fixed tokens (`lighthouse protocol`); the prose of the block follows
   `[project] language`.
6. **Status on `Controller`** (only interactive, after the comment; only with a
   board or in label mode, otherwise skipped). `lighthouse forge issue status <nr> Controller`, with
   `dangerouslyDisableSandbox: true` (Go TLS); it puts the issue on the board first when needed.
   Then report in one line that the controller picks it up within ten minutes; the
   `/clear` suggestion lapses then.
7. **In a controller run you stop after the comment.** No `/clear` suggestion, no further
   tool call: the tick sees the new handoff and starts the next phase.

## Output format

Always one fenced block, so it can be copied in one click:

```
Work in worktree <absolute worktree root>/<name>
(branch <branch>). Goal: <one sentence>.

Anchor: <issue #nr | path to plan/spec | PR #nr>
Context: <decisions and findings that are not in the anchor, or a reference to them>
Auto: <category> — <question in one sentence> → <chosen option>   ← only in a controller run (if present)
State: <what is committed; explicitly "nothing uncommitted" or what is open>
artefact: <the line from lighthouse post-artefact>   ← only with a spec or plan anchor
First step: <slash command> <on what>, <what next>
Watch out: <pitfall>   ← only if there is one
```

The `First step:` line starts with a slash command. If there is no `/` in it, the
block is not done — see the rules below.

Below it, outside the block, one line: `Run /clear first, then paste the block.` With a start
button (Workflow step 6) the reference line takes the place of the block and of this line.

## Rules

- **Absolute paths.** A link or path to a file that exists only on the worktree branch
  must be the full `<root>/<name>/...` path (`<root>` is `lighthouse config worktree.root`, made absolute) —
  the fresh session starts in the main checkout and a relative path points at nothing there.
- **No history.** Do not retell what happened; the next session reads
  the issue and `git log`. Hand-off = forward, not back.
- **Context is what the anchor does not carry.** Decisions of the user, findings and
  trade-offs from this session that the next session needs, but that are not (yet) in the
  issue, the spec or the plan. Short, or a reference (issue comment, path). If everything is
  already in the anchor, write `Context: in the anchor.` It is not a report: what
  happened does not belong in this line, what the next session must know does.
- **Trace of automatic choices.** Only in a controller run (if present): under `Context:` one
  line per choice the run made itself (`[controller]` `auto_aanbevolen` in `lighthouse.toml`), in the form
  `Auto: <category> — <question in one sentence> → <chosen option>`. No choices = no lines.
- **One goal per hand-off.** Two goals = two blocks = two sessions.
- **No assumptions about the branch.** If the branch is behind `origin/<default branch>`, say
  so with the command that fits the update rule in *Lighthouse: core*: `git merge
  origin/<default branch>` when the branch is on origin, `git rebase origin/<default branch>`
  when it is not. Check with `git ls-remote --exit-code --heads origin <branch>` (exit 0 =
  pushed). Do not pretend it will be fine.
- **Uncommitted work is a blocker.** Report it, or commit it first — a fresh
  session that finds a dirty tree starts guessing.
- **Every hand-off carries a command.** The `First step:` line contains a slash command
  (usually a `superpowers:` skill, see the table in step 4). A hand-off without a
  command produces a session that starts the work without a skill — exactly what the
  hand-off was meant to prevent. No exceptions: if you do not know the command, the
  first step is not decided yet.

## Example

Input: `/lighthouse-write-handoff`

Output:

```
Work in worktree /srv/src/widgets-trees/issue-537-feed-curation
(branch issue-537-feed-curation). Goal: execute the spec of #537.

Anchor: /srv/src/widgets-trees/issue-537-feed-curation/.lighthouse/work/specs/2026-08-17-issue-537-feed-curation-design.md
Context: in the review the user chose curation per feed, not per category; that is not in the spec yet.
State: spec is a work file, adversarial review converged after 2 rounds, nothing uncommitted.
artefact: spec version 3 posted, 1 parts → https://github.com/acme/widgets/issues/537#issuecomment-1
First step: /superpowers:writing-plans on that spec, then execute.
Watch out: on the always-on host the feed service is reached directly, no SSH.
```

Run /clear first, then paste the block.
