# Wijzigingen ten opzichte van SRDP

Basis: `srdp-hub/srdp` @ `5512ad0` (tag `srdp-base-5512ad0`). Licentie van gewijzigde SRDP-bestanden: MPL-2.0. Nieuwe code- en configbestanden: `SPDX-License-Identifier: MPL-2.0`.

| Bestand | Wijziging | Waarom | Upstream? |
|---|---|---|---|
| `.github/workflows/{images,mirror,publish,release,renovate,scans,docs}.yml` | uitgezet in de GitHub-instellingen, bestand ongewijzigd | publiceren naar `ghcr.io/srdp-hub` en vragen secrets van `srdp-hub`; de bestanden blijven omdat twee tests `images.yml` lezen | nee |
| `README.md` | kop bovenaan | zeggen dat dit een kopie is | nee |
| `.github/dependabot.yml` | verwijderd | de demo blijft op `5512ad0`; Dependabot opende bij de eerste push zes bump-PR's (gesloten). `lighthouse init` en `init --upgrade` zetten hem terug; telkens weer verwijderd, het laatst na de upgrade naar v0.29.0-dev.152 (CorneeldH/lighthouse#1057) | nee |
| `.github/pull_request_template.md` | vervangen door de lighthouse-template | `lighthouse init`; `/lighthouse-write-pr` schrijft de PR-body | nee |
| `AGENTS.md` | blokken `lighthouse:core` en `lighthouse:python` onderaan | `lighthouse init` | nee |
| `AGENTS.md` | regel "Never commit, push or write to GitHub without explicit permission for each action" verwijderd; secties "Work autonomously" en "Demo secrets" erbij; intro, repository-indeling, review-checklist, Git-regels, cloudprovider-regel, `pyproject.toml`-regel en de tabel met instructiebestanden weg; Compose/Kubernetes-regel geldt alleen voor SRDP-bestanden | De demo werkt autonoom en maakt zelf testsecrets aan. Per actie toestemming vragen remde elke sessie af, en in #14 moest de gebruiker wachtwoorden typen en secrets plakken. | nee |
| `.claude/settings.json` | lighthouse-hooks en permissies erbij | `lighthouse init` | nee |
| `.claude/settings.json` | de prompt-hook voor schrijfstijl krijgt `continueOnBlock: true` en het antwoordformaat `{"ok": ...}` uit de Claude Code-docs | Zonder die vlag beëindigt een afkeuring op `PostToolUse` de hele beurt. Claude ziet de reden dan nooit en de sessie valt stil tot de gebruiker iets typt. | ja |
| `pyproject.toml` | `.lighthouse/` en `.claude/hooks/lighthouse/` in `[tool.ruff] exclude` | SRDP's ruff (`select = ["ALL"]`) faalt op de scripts die lighthouse meelevert; die zijn niet van ons en `init --upgrade` overschrijft ze | nee |
| `pyproject.toml`, `uv.lock` | `pydantic>=2.13.4` als directe dependency | `src/srdp/io/ducklake.py` en `src/srdp/setup/` importeren pydantic, dat alleen transitief binnenkwam; de imports-gate van lighthouse (DEP003) blokkeert daarop | ja |
| `CLAUDE.md` | nieuw: `@AGENTS.md` en verwijzingen naar spec, `DEMO-CHANGES.md` en `docs/reference/` | SRDP heeft alleen `AGENTS.md` | nee |
| `lighthouse.toml`, `.lighthouse/`, `.claude/{hooks,skills,agents}/`, `docs/developer/`, `.gitattributes` | nieuw | `lighthouse init`; zie `docs/reference/lighthouse-init.md` | nee |
| `.gitignore` | regel `.agents` verwijderd, `.agent` blijft | Lighthouse spiegelt de skills naar `.agents/skills/` voor Codex en OpenCode, en de manifest volgt die bestanden. Zonder deze wijziging weigert `init --upgrade` in elke verse worktree (CorneeldH/lighthouse#1056). | nee |
| `.agents/skills/` | nieuw | `lighthouse init`; de spiegel van `.claude/skills/`. `lighthouse-python-standard` noemt ty 0.0.100, net als de `.claude`-versie (CorneeldH/lighthouse#1055). | nee |
| `.pre-commit-config.yaml` | `docs/reference/oeapi-v6/source/` uitgesloten van `trailing-whitespace`, `end-of-file-fixer`, `check-yaml` en `check-added-large-files` | De map is een ongewijzigde kopie van de OEAPI-specificatie op tag `v6.0-rc.3`. De whitespace-hooks herschreven die bestanden en `check-yaml` faalde op twee upstream-bestanden. Vijf gebundelde upstream-bestanden zijn groter dan 500 KB. De kopie moet gelijk blijven aan de bron. | nee |
| `Justfile` | recepten `hhs-up` en `hhs-down` | de stack met de override starten en stoppen | nee |
| `pyproject.toml`, `uv.lock` | extra `hhs` met `dlt[ducklake]` | ingestie naar brons (B9) | nee |
| `deploy/docker/docker-compose.hhs.yml` (nieuw) | override; `postgres` krijgt `max_connections=200`, `dagster-code` een healthcheck met `start_period: 120s` en `timeout: 10s` | code location `hhs-hr`, bron-Postgres, pool-fix past (spec §5); twee code servers die tegelijk starten, haalden het standaardvenster van één minuut niet | nee |
| `deploy/docker/docker-compose.hhs.yml` | `oauth2-proxy` krijgt `OAUTH2_PROXY_SCOPE` met de audience van het project (`SRDP_PROJECT_ID` in `.env`) en `urn:zitadel:iam:org:projects:roles` | De HHs-API leest de rol `hr-reader` uit het access token. Zonder deze scopes heeft het token geen rolclaim (spec §4, `docs/reference/zitadel-entra.md`). | nee |
| `deploy/docker/docker-compose.beelink.yml` | nieuw | De demo-stack draait op de Beelink onder rootless Docker en mag alleen op loopback binden. Traefik bindt op `SRDP_BIND_ADDRESS`, standaard `127.0.0.1`, en `!override` laat ook dashboardpoort 8080 vallen. | nee |
| `Justfile` | variabele `beelink_compose_files` en recepten `beelink-up`, `beelink-oidc` en `beelink-down` | De recepten zetten `COMPOSE_FILE` op basis, dev-override, Beelink-override en de HHs-override zodra die bestaat. Daarna roepen ze `docker-up`, `docker-oidc` en `docker-down` aan. | nee |
| `tests/deploy/test_compose_beelink.py` | nieuw | De test bewijst dat de bestanden die de recepten laden alleen op loopback publiceren, dat de bestanden in de juiste volgorde staan en dat de drie Beelink-recepten `COMPOSE_FILE` zetten. | nee |
| `tests/deploy/test_pinning.py` | `ComposeLoader` leest de Compose-tags `!override` en `!reset`, een lege waarde erachter wordt `None` | `yaml.safe_load` kent die tags niet en faalde op `docker-compose.beelink.yml`. | ja |
| `docs/demo/beelink-runbook.md` | nieuw | Het runbook beschrijft de hoststappen, het starten en stoppen, en de tunnel vanaf de Mac. | nee |
| `.pre-commit-config.yaml` | check-yaml slaat `deploy/docker/docker-compose.beelink.yml` over | De hook kent de Compose-tag `!override` niet, en `test_pinning.py` leest het bestand met `ComposeLoader`. | nee |
