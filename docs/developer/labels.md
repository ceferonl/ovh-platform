# Labels

## Blockers

A blocker label marks what blocks the next step of an issue, not what is merely mentioned in
it. It is a state, not a property: it goes on when the work reaches the human step and comes
off again afterwards.

The test: can this simply be said to the agent? If so, there is no label, however much work it
is. No label means the issue can be picked up.

Three axes. `needs-session` and `needs-action` stand apart: each can sit next to any other label. On
the wait axis at most one label stands, and `blocked-issue` wins only over `blocked-external`.

| Axis | Label | Color | Binds when |
|---|---|---|---|
| think | `needs-session` | `FBCA04` | The maintainer has to think: what and why are not sharp yet, or one choice by the maintainer blocks |
| wait | `blocked-issue` | `D93F0B` | Waits on another issue in this repository |
| wait | `blocked-external` | `D93F0B` | Waits on a third party, API, vendor or delivery |
| do | `needs-action` | `FBCA04` | The maintainer must configure, enter, connect, purchase, run or test something, or judge whether the build does what was meant |

Amber means the ball is with the maintainer, red means it is outside.

## Later work

Work that only a future event makes necessary goes to the [roadmap](../reference/roadmap.md).
Such an event is a first customer, an institution in production or a second institution.

- Add a line to the roadmap under the event that makes the work necessary.
- Write an issue only when the work needs details that do not fit in that line.
- Close that issue as `not planned`, and add a comment with a link to the roadmap.
- Reopen the issue when the event happens, and remove the line from the roadmap.

Keep an issue open with `blocked-external` in these cases:

- The work has a fixed date, such as a check before the demo.
- A third party must answer an open question.
- The work restores a security control before an environment gets real data.

## Status

This repository has no project board.
`[forge] status = "labels"` in `lighthouse.toml` keeps the status of an issue in one label.
An issue carries at most one status label.
A closed issue counts as done and has no status label.

| Label | Color | Status |
|---|---|---|
| `to-do` | `EDEDED` | To do |
| `in-progress` | `0E8A16` | In progress |
| `controller` | `5319E7` | Controller: the lighthouse controller picks up the issue |

## Areas

This repository has no area axis.
`lighthouse.toml` sets no `[labels] area_prefix`, so an issue needs no `area:` label.
Add the key and the rows below together, when the repository gets areas.

| Label | Color | Rule of thumb |
|---|---|---|

<!-- | `area:docs` | `C4B5FD` | documentation for users | -->
