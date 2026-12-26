# Wat `lighthouse init` neerzette (2026-12-20)

`lighthouse v0.29.0-dev.6`, eerste init met `lighthouse init --labels --create-labels`, op `9e07c6b`.

## Bestanden

| Pad | Soort | Wat |
|:---|:---|:---|
| `lighthouse.toml` | nieuw | `level = "standard"` (eerst `light`), `language = "nl"` (init zette `en`), forge `ceferonl/polder`, labels, `[test_gate] command = "uv run pytest -q"` |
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

Achteraf aangepast: `[paths] specs` in `lighthouse.toml`.
Bij de init werd dat `docs/specs`, omdat spec en plan daar stonden (standaard was `docs/developer/planning/specs`).
Sinds 2026-12-26 is het `.lighthouse/work/specs`, zodat een nieuwe spec een werkbestand is dat git negeert (#464).
De bestaande specs staan nog in `docs/specs`, tot #464 ze verwerkt.

Labels op GitHub: `blocked-issue`, `blocked-external`, `needs-session`, `needs-action` (met `lighthouse labels migrate` hernoemd van `needs-mind` en `needs-hands`). `area:`-labels nog niet.

## Verplichte checks in CI

Init voegde geen workflow toe (level `light`). De CI is dus alleen `ci.yml` uit SRDP:

| Workflow | Jobs |
|:---|:---|
| `ci.yml` | `pre-commit`, `secrets`, `test`, `architecture` |

De andere SRDP-workflows staan uit in de GitHub-instellingen (taak 3).

## Wat ontbreekt voor deze keten

- Geen job die de compose start: F4 en de rooktests draaien alleen lokaal.
- Geen contracttests voor `projects/hr/`.
- Op 2026-12-20 naar level `standard` (`lighthouse init --upgrade --level standard`): `commit-test-gate`, `ruff-format-check`, `ty-gate` en de skills `write-issue` en `fix-pr` staan nu aan. `review-spec` en `review-plan` staan nog uit. Het pack is van `v0.29.0-dev.6`; de binary is `v0.29.0-dev.152`.
- `language` stond op `"en"`; op `"nl"` gezet, omdat spec, plan, issues en commits Nederlands zijn.

## Besluit

Genomen in O7 (#16) op 2026-12-20.

- Contracttests komen erbij, in issue #39.
  Een offline pytest valideert de antwoorden van de OEAPI-router (P11) tegen de v6-schema's uit P2.
  Die test draait in de bestaande CI-job `test`.
- Een compose-job in CI komt er niet.
  Zo'n job vraagt een dhi.io-token als repo-secret en veel runner-tijd, en de demo wordt niet onderhouden.
- De rooktest van de hele stack blijft lokaal, met `just platform-up` (O4, #13) en de twee doorlopen van het demoscript (P14, #29).

## Issues (taak 5)

Eén issue per werkpakket en per open punt (plan, taak 5). Afhankelijkheden staan als `blocked_by`-relatie en label `blocked-issue` op GitHub; de U-issues dragen `upstream-kandidaat`.

| Code | Issue | Titel |
|:---|:---|:---|
| O1 | #10 | Bewijs dat dlt's `ducklake`-destination in SRDP's catalogus schrijft (B9) |
| O2 | #11 | Controleer OEAPI v6.0: tag, wijzigingsfilter, paginering, `affiliations` |
| O3 | #12 | Regel een Entra-test-tenant met app-registratie |
| O4 | #13 | Volledige SRDP-compose lokaal met de override |
| O5 | #14 | Rollen in het Zitadel-token voor de API |
| O6 | #15 | Entra als upstream-IdP van Zitadel |
| O7 | #16 | Testopzet na `lighthouse init` |
| P2 | #17 | References: OEAPI v6-YAML en mapping, `hr-model.md`, `srdp.md` |
| P3 | #18 | Seed-generator met `reset`, `init`, `mutate-fte`, `inject-bad`, `fix-bad` |
| P4 | #19 | Ingestie met dlt, incrementeel, append naar brons |
| P5 | #20 | Zilver en validatie op de laatste versie per sleutel |
| P6 | #21 | Quarantaine met asset check `WARN` |
| P7 | #22 | Goud met SCD2, `modified_at` op persoonsniveau en ODCS |
| P8 | #23 | Platinum en de gedeelde actief-regel |
| P9 | #24 | Schedule en run-status-sensor via de daemon |
| P10 | #25 | Lineage naar Marquez |
| P11 | #26 | OEAPI-router, JWT, eigen Traefik-router, pool-fix |
| P12 | #27 | Freshness checks en zichtbare run-fouten (UC1.12) |
| P13 | #28 | Entra-login in de demo, handmatige rollen |
| P14 | #29 | Demoscript, twee doorlopen |
| S1 | #30 | Stretch: Kafka-eventing (UC1.8) |
| S2 | #31 | Stretch: OpenMetadata |
| U1 | #32 | Upstream-kandidaat: poolmeting voor SRDP-issue 204 |
| U2 | #33 | Upstream-kandidaat: brons append-only, SRDP-issue 80 en ADR-0012 |
| U3 | #34 | Upstream-kandidaat: catalogus-wachtwoord in de ATTACH, SRDP-PR 208 |
