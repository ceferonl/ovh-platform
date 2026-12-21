# AGENTS.md: rules for AI coding assistants in SRDP

SRDP is a composable, open-source data stack in one Git repository.
Its core is Dagster, DuckLake and FastAPI.
It runs on two targets, Docker Compose and Kubernetes (Helm).
The goal is a secure platform that one command deploys with the settings in `srdp.toml`.

## Demo repository

This repository is a demo copy of SRDP for HHs.
It runs on local stacks with synthetic data only.
`DEMO-CHANGES.md` lists every change from SRDP.

### Work autonomously

- Do the full task without approval between steps.
- Commit, push and open a pull request for every change.
- Squash-merge your own pull request when all checks are green.
- Create, update and close issues and comments on GitHub yourself.
- Do console steps yourself in the browser, such as in the Zitadel console.
- Ask the user only for a decision that changes the scope or the design.
- Other sessions can use the same Compose stack. Check this before you stop or restart it.

### Demo secrets

- Create demo secrets yourself, such as passwords, client secrets and tokens.
- Store each secret outside the repository, in a file in `~/.config/srdp-hhs/` with mode 600.
- Store the client ID or user name on the line next to its secret.
- Give each key a name that tells its account, such as `CLIENT_SECRET_WITH_ROLE`.
- Do not name a file `.env` or `credentials*`, because agent rules block reads of those names.
- Replace a lost or unknown demo secret with a new one. Do not ask the user for it.
- Never put a secret in the chat, a commit, a log, an issue or a pull request.
- Name the file and the key of each new secret in the pull request.

## The most important rules

- Keep the platform secure by default. Only an explicit setting in `srdp.toml` makes a rule weaker.
- Change Docker Compose and Kubernetes together, because they must not diverge.
- Keep SRDP inside its own unit, which is the Compose host or the SRDP namespace.
- Put no cloud provider name in platform code, values or defaults.
- Never commit a secret, also not as a dev example. Never hardcode credentials, IP addresses or hostnames.
- Read every credential from its secret with a fixed name in `deploy/secrets.toml`. Put no secret in `srdp.toml`.
- Report only what you tested. Name the target, the version, and fresh install or upgrade.

## Repository layout

| Path | Contents |
|:---|:---|
| `src/srdp/` | The platform library, used by every project |
| `projects/<name>/` | One client project with its pipelines, apps and Dockerfile |
| `services/` | Generic runtimes that every project can use unchanged |
| `deploy/docker/`, `deploy/kubernetes/` | The Compose stack and the Helm chart |
| `docs/` | The documentation site (Zensical) |

## Tools

- Use `uv` for Python and `just` for tasks. Never use `pip`, `conda` or `requirements.txt`.
- Read `pyproject.toml` before you write code. It sets the rules for ruff, ty and pytest.
- Build every runtime image on a hardened base image (`dhi.io`), pinned by digest. A build stage can use another pinned image.

## Review

Check every script, workflow and manifest for these four problems.

- Injection: quote every dynamic value in shell, queries and templates.
- Least privilege: give containers, credentials and grants the minimum access.
- State consistency: change mirrored values together.
- Failure order: validate before you change anything.

## Git

- Name a branch `<type>/<issue-number>-<slug>`, with a Conventional Commits type.
- Open an issue first for a feature or a fix. A chore needs no issue and uses `chore/<slug>`.

## Detailed instructions

Follow the file for the files you change.
Claude Code imports them through the lines below.

@.github/instructions/python.instructions.md
@.github/instructions/dagster.instructions.md
@.github/instructions/deploy.instructions.md
@.github/instructions/markdown.instructions.md

| File | Applies to |
|:---|:---|
| [`python.instructions.md`](.github/instructions/python.instructions.md) | All `*.py` files |
| [`dagster.instructions.md`](.github/instructions/dagster.instructions.md) | Dagster assets, definitions and IO managers |
| [`deploy.instructions.md`](.github/instructions/deploy.instructions.md) | Deploy manifests, services and the Justfile |
| [`markdown.instructions.md`](.github/instructions/markdown.instructions.md) | All `*.md`, `*.mdx` and `*.qmd` files |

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
