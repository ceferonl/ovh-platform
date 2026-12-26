# AGENTS.md: rules for AI coding assistants in the SRDP Platform

This repository is a demo copy of SRDP for institutions in higher education.
SRDP is a data stack with Dagster, DuckLake and FastAPI.
The demo runs on Docker Compose with synthetic data only.
`DEMO-CHANGES.md` lists every change from SRDP.

Start with `docs/architecture/README.md` to learn how the platform works.
Read the document of an area before you change its code.
Update that document in the same pull request.

## Work autonomously

- Do the full task without approval between steps.
- Commit, push and open a pull request for every change.
- Squash-merge your own pull request when all checks are green.
- Create, update and close issues and comments on GitHub yourself.
- Do console steps yourself in the browser, such as in the Zitadel console.
- Ask the user only for a decision that changes the scope or the design.
- On the Beelink, change the Compose stack only through the `beelink-*` recipes.
- Do not run `docker compose up`, `docker restart` or the `docker-*` recipes on the Beelink stack.
- When a `beelink-*` recipe exits with 75, finish other work first.
- Then retry with `just beelink-up 9`.
- Clear a stuck Beelink lease yourself, when the session of its holder no longer runs. Follow `docs/demo/beelink-runbook.md`.

## Test runs on a cloud

- Make a demo video of every test run on a cloud. A test run without a video is not complete.
- Use the `demo-video` skill from [cedanl/.github](https://github.com/cedanl/.github/tree/main/.claude/skills/demo-video).
- Record the video after the test set and before the teardown.
- Follow the section "Demo-video van de run" in `docs/demo/testset-cloudrun.md`.

## Demo secrets

- Create demo secrets yourself, such as passwords, client secrets and tokens.
- Store each secret outside the repository, in a file in `~/.config/platform/` with mode 600.
- Store the client ID or user name on the line next to its secret.
- Give each key a name that tells its account, such as `CLIENT_SECRET_WITH_ROLE`.
- Do not name a file `.env` or `credentials*`, because agent rules block reads of those names.
- Replace a lost or unknown demo secret with a new one. Do not ask the user for it.
- Never put a secret in the chat, a commit, a log, an issue or a pull request.
- Name the file and the key of each new secret in the pull request.

## Platform rules

- Keep the platform secure by default. Only an explicit setting in `srdp.toml` makes a rule weaker.
- Change Docker Compose and Kubernetes together in SRDP files. A demo overlay, such as `docker-compose.platform.yml` or `docker-compose.hr.yml`, is Compose only.
- The Beelink runs the Compose stack under rootless Podman, with `docker-compose.beelink.yml` loaded last.
- In a controller-run, use the `docker` CLI for the stack. It reaches Podman through `DOCKER_HOST`.
- Do not use the `podman` CLI in a controller-run, because the unit sandbox blocks the Podman user namespace.
- Run `uv run pytest tests/deploy/test_compose_beelink.py` after each Compose change.
- Fix a red Beelink test in `docker-compose.beelink.yml`. Put the override of an integration service in `docker-compose.beelink-integration.yml`. Keep the Mac files unchanged for the Beelink.
- Keep SRDP inside its own unit, which is the Compose host or the SRDP namespace.
- Never commit a secret, also not as a dev example. Never hardcode credentials, IP addresses or hostnames.
- Read every credential from its secret with a fixed name in `deploy/secrets.toml`. Put no secret in `srdp.toml`.
- Report only what you tested. Name the target, the version, and fresh install or upgrade.

## Tools

- Use `uv` for Python and `just` for tasks. Never use `pip`, `conda` or `requirements.txt`.
- Build every runtime image on a hardened base image (`dhi.io`), pinned by digest. A build stage can use another pinned image.

## Detailed instructions

Follow the file for the files you change.
Claude Code imports them through the lines below.

@.github/instructions/python.instructions.md
@.github/instructions/dagster.instructions.md
@.github/instructions/deploy.instructions.md
@.github/instructions/markdown.instructions.md
@.github/instructions/names.instructions.md

<!-- lighthouse:begin core -->
## Lighthouse: core

- Nothing lands on `main`: work in `git worktree add "$ROOT/<name>"` with `ROOT=$(lighthouse config worktree.root)` (default `.claude/worktrees`); `main-commit-gate` blocks `main` commits and pushes.
- Every change goes through a PR and is squash-merged; `/lighthouse-write-pr` writes the PR body.
- `commit-test-gate` runs `[test_gate] command` per `[test_gate] on`; fix red in a new commit.
- Never `--no-verify`.
- Update a branch with `origin/<default branch>` by `git merge` once it is on origin, never by rebase plus force-push; rebase only a branch that is not pushed yet.
- Artefacts (issues, PRs, comments, commit messages) are in `[project] language`; chat too, unless `en`.
- With `[project] code_language` set, names, comments, docstrings, file names and everything under `code_language_paths` are English.
- Finish what you are authorised to do; an offer is not done.
- `heading:<key>` in a skill names a contract heading in `.lighthouse/headings.toml`. Write what `lighthouse headings <key>` prints, not the literal `heading:<key>`; reading accepts every language variant.
- `lighthouse config` exits 1 with `unknown command`: binary too old. Stop and say so; not "not set".
- Domain terms: `lighthouse config paths.glossary`.
<!-- lighthouse:end core -->

<!-- lighthouse:begin python -->
## Lighthouse: python

- Before a commit, run `lighthouse imports check` next to `[test_gate] command`.
<!-- lighthouse:end python -->
