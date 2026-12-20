# Wat `lighthouse init` neerzette (2026-12-20)

`lighthouse v0.29.0-dev.6`, eerste init met `lighthouse init --labels --create-labels`, op `9e07c6b`.

## Bestanden

| Pad | Soort | Wat |
|:---|:---|:---|
| `lighthouse.toml` | nieuw | `level = "standard"` (eerst `light`), `language = "nl"` (init zette `en`), forge `ceferonl/srdp-hhs-demo`, labels, `[test_gate] command = "uv run pytest -q"` |
| `.lighthouse/` | nieuw | `components.toml`, `created.toml`, `headings.toml`, `manifest.toml`, `scripts/` |
| `.claude/hooks/lighthouse/` | nieuw | de hooks achter `run.sh` |
| `.claude/skills/lighthouse-*` | nieuw | close-issue, forge, migrate-memory, place-instruction, route-issue, start-issue, upgrade, write-handoff, write-pr |
| `.claude/agents/lighthouse-issue-impact-scout.md` | nieuw | subagent voor start-issue |
| `docs/developer/` | nieuw | `labels.md` en een map per skill |
| `.gitattributes` | nieuw | `*.sh` en de hooks met `eol=lf` |
| `.claude/settings.json` | SRDP, aangevuld | hooks (PreToolUse, PostToolUse, SessionStart, UserPromptSubmit, SubagentStop, Notification), `permissions.allow`, `autoMemoryEnabled` |
| `AGENTS.md` | SRDP, aangevuld | blokken `lighthouse:core` en `lighthouse:python` onderaan |
| `.github/pull_request_template.md` | SRDP, vervangen | de lighthouse-template met Evidence-tabel |
| `.github/dependabot.yml` | door init teruggezet, door ons weer verwijderd | zie `DEMO-CHANGES.md` |

Achteraf aangepast: `[paths] specs = "docs/specs"` in `lighthouse.toml`, omdat spec en plan daar staan (standaard was `docs/developer/planning/specs`).

Labels op GitHub: `blocked-issue`, `blocked-external`, `needs-session`, `needs-action` (met `lighthouse labels migrate` hernoemd van `needs-mind` en `needs-hands`). `area:`-labels nog niet.

## Verplichte checks in CI

Init voegde geen workflow toe (level `light`). De CI is dus alleen `ci.yml` uit SRDP:

| Workflow | Jobs |
|:---|:---|
| `ci.yml` | `pre-commit`, `secrets`, `test`, `architecture` |

De andere SRDP-workflows staan uit in de GitHub-instellingen (taak 3).

## Wat ontbreekt voor deze keten

- Geen job die de compose start: F4 en de rooktests draaien alleen lokaal.
- Geen contracttests voor `projects/hhs-hr/`.
- Op 2026-12-20 naar level `standard` (`lighthouse init --upgrade --level standard`): `commit-test-gate`, `ruff-format-check`, `ty-gate` en de skills `write-issue` en `fix-pr` staan nu aan. `review-spec` en `review-plan` staan nog uit. Het pack is van `v0.29.0-dev.6`; de binary is `v0.29.0-dev.152`.
- `language` stond op `"en"`; op `"nl"` gezet, omdat spec, plan, issues en commits Nederlands zijn.

## Besluit

Komt in issue O7 (taak 5).
