# Generieke namen: implementatieplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** De repo heet `ceferonl/polder`, en `hhs` staat alleen nog op de plekken van sectie 5.7 van de spec.

**Architecture:** Stap A hernoemt de repo, de mappen en de configuratie buiten de repo, met één kleine PR voor de verwijzingen naar de reponaam en de paden. Stap B is één branch met één PR, die per gebied commit. Een script buiten de repo past de naamtabel mechanisch toe. Gelijke uitvoer van `docker compose config` en `helm template` voor en na bewijst dat er niets anders verandert. Na de merge wordt de Beelink-stack opnieuw gebouwd en gevuld.

**Tech Stack:** Python met uv en pytest, Just, Docker Compose onder rootless Podman, Helm, GitHub Actions, Maven via `just integration-mvn`, Dagster, dlt, DuckLake.

**Spec:** `docs/specs/2026-12-24-generieke-namen-design.md`. Issue: #355.

## Global Constraints

- Reponaam `ceferonl/polder`, hoofdcheckout `~/repositories/polder`, stack-clone `~/repositories/polder-stack`, secrets-map `~/.config/platform/`. Taak 1 tot en met 3 zijn uitgevoerd met de tussennaam `ovh-platform` en houden die naam als verslag. De map `~/.local/state/ovh-platform-rename/` met de nulmeting houdt zijn naam.
- De naamtabel van sectie 5 van de spec wint van de regels in sectie 4. Een naam die er niet in staat, volgt de regels 0 tot en met 9.
- Niet aanraken: `docs/specs/`, `docs/research/`, `docs/adr/`, `deploy/opentofu/`, `deploy/gitops/`, hostnamen met `.hhs.`, de stringwaarden `hhs-demo-client`, `hhs-demo-norole`, `hhs-demo-viewer` en `hhs-padc-`.
- `git diff --stat origin/main -- deploy/opentofu deploy/gitops docs/specs docs/research docs/adr` is leeg in elke PR van dit plan.
- Op de Beelink verandert de stack alleen via `beelink-*`-recepten. Geen `docker compose up`, geen `docker restart`, geen `docker-*`-recepten.
- Geen volume wordt verwijderd.
- Elke PR volgt `lighthouse-write-pr`, wordt squash-gemerged en draait `lighthouse imports check` naast de test-gate.
- Elke tekst in docs volgt `.github/instructions/markdown.instructions.md`.

## Review Focus

1. Een vervanging raakt een hostnaam, zoals `dev.hhs.demo-platform.eu`. Verwacht: hostnamen blijven gelijk. Taak 4 telt `.hhs.` voor en na.
2. Een korte token wordt vóór een lange vervangen. Dan wordt `hhs-hr` bijvoorbeeld `hr-hr` in plaats van `hr`. Verwacht: de langste token gaat eerst. Taak 4 zoekt na de run naar `hr-hr`, `hr_hr`, `platform-platform` en `-hhs`/`hhs-` restjes.
3. `beelink_compose_files` in de Justfile laat een overlay stil weg als het bestand niet bestaat (`path_exists`). Verwacht: de Beelink-set bevat `docker-compose.platform.yml`, `docker-compose.hr.yml` en `docker-compose.integration.yml`. Taak 5 voegt de test toe.
4. Een CI-shard in `.github/workflows/ci.yml` wijst naar een pad dat niet meer bestaat, en draait dan nul tests. Verwacht: elke shard verzamelt meer dan nul tests. Taak 7 meet dat.
5. Een container houdt na de rename van de stack-clone het oude `working_dir`, waarna `beelink-run` weigert met `containers outside the owner`. Verwacht: na `beelink-up` is er geen vreemde container. Taak 3 controleert dat met `just beelink-status`.

---

## Taak 0: Het onderhoudsvenster openen en de nulmeting

Geen code. Dit gebeurt op de Beelink, in een worktree van `main`.

- [ ] **Stap 1:** Stop de dispatch: `systemctl --user stop lighthouse-tick.timer`. Verwacht: `systemctl --user is-active lighthouse-tick.timer` geeft `inactive`.
- [ ] **Stap 2:** Wacht tot `systemctl --user list-units 'paia-forge-*' --state=running` leeg is, of tot elke lopende run zijn PR heeft gemerged of geparkeerd.
- [ ] **Stap 3:** Leg de nulmeting vast in `~/.local/state/ovh-platform-rename/` (buiten de repo):
  - `docker compose config` voor de drie sets van de Justfile: `hhs_compose`, `pad_d_compose` en `beelink_compose_files`, met `SRDP_DOMAIN` en `SRDP_LOGIN_PUBLIC_HOST` zoals de recepten ze zetten;
  - `helm template srdp deploy/kubernetes/srdp-chart` voor elke set values-bestanden die `tests/deploy/` en de Justfile gebruiken, minstens `LOCAL_HHS` en de set van `values-hhs.yaml`;
  - het aantal rijen per tabel in de DuckLake-schema's `bronze`, `silver`, `gold`, `platinum` en `ods`. Kies de query zelf en bewaar hem in dezelfde map, zodat Taak 11 exact dezelfde query draait;
  - `git grep -ic hhs` per bestand, en `git grep -oE '\.hhs\.' | wc -l`;
  - `docker volume ls --format '{{.Name}}'` via `DOCKER_HOST` van de Podman-socket.

## Taak 1: PR met de verwijzingen naar de reponaam en de paden

**Files:**
- Modify: `lighthouse.toml` (`[forge] repo`), `Justfile:293` (`stack_owner`), `e2e/conftest.py:13`, `docs/06-deployment.md:556`, `docs/demo/beelink-runbook.md`, `docs/demo/draaiboek.md:186`, `docs/reference/lighthouse-init.md:9`, `DEMO-CHANGES.md`, `AGENTS.md`, `CLAUDE.md`, en elk bestand met `~/.config/srdp-hhs` of `.config/srdp-hhs` (135 treffers)
- Test: `tests/deploy/test_beelink_stack.py`

Deze PR wordt gemaakt vóór Taak 2, maar pas gemerged direct na de GitHub-rename in Taak 2.

- [ ] **Stap 1: Pas de test aan.** In `tests/deploy/test_beelink_stack.py` verwacht de test op regel 683 `f"{tmp_path}/repositories/ovh-platform-stack"`. De rijen op regel 163-164 gebruiken `ovh-platform-stack` en `ovh-platform`.
- [ ] **Stap 2:** Run `uv run pytest tests/deploy/test_beelink_stack.py -q`. Verwacht: FAIL op de standaard van de stack-eigenaar.
- [ ] **Stap 3:** Zet `stack_owner` in de Justfile op `home_directory() / "repositories" / "ovh-platform-stack"`. Vervang `srdp-hhs-demo-stack` door `ovh-platform-stack` en `.config/srdp-hhs` door `.config/ovh-platform` in alle bestanden buiten de uitsluitingen van de Global Constraints.
- [ ] **Stap 4:** Vervang `ceferonl/srdp-hhs-demo` door `ceferonl/ovh-platform` in `lighthouse.toml`, `e2e/conftest.py` en `docs/reference/lighthouse-init.md`. De cosign-instructie in `docs/06-deployment.md` noemt beide identities: de oude voor releases `hhs-v*`, de nieuwe voor `platform-v*`. De tofu-variabelen met de Flux-URL blijven staan.
- [ ] **Stap 5:** Voeg in `DEMO-CHANGES.md` één regel toe: de repo heet sinds deze PR `ceferonl/ovh-platform`, en was `ceferonl/srdp-hhs-demo` (#355).
- [ ] **Stap 6:** Run `uv run pytest -q tests/deploy` en `lighthouse imports check`. Verwacht: PASS.
- [ ] **Stap 7:** Commit, push, open de PR met `Refs #355`. Niet mergen.

## Taak 2: De GitHub-repo, de hoofdcheckout en de configuratie buiten de repo

Geen code in deze repo. Elk commando draait op de Beelink.

- [ ] **Stap 1:** `gh repo rename ovh-platform --repo ceferonl/srdp-hhs-demo --yes`. Verwacht: `gh repo view ceferonl/ovh-platform --json name -q .name` geeft `ovh-platform`.
- [ ] **Stap 2:** Merge de PR van Taak 1 met een squash-merge, zodra de checks groen zijn.
- [ ] **Stap 3:** Zet `origin` op `https://github.com/ceferonl/ovh-platform.git` in de hoofdcheckout en in `~/repositories/srdp-hhs-demo-stack`.
- [ ] **Stap 4:** Stop de Remote Control-unit: `systemctl --user stop claude-remote-control-ovh-platform`. Verplaats `~/repositories/srdp-hhs-demo` naar `~/repositories/ovh-platform`. Run `git worktree repair` in de nieuwe map. Verwacht: `git worktree list` toont negen worktrees onder `~/repositories/ovh-platform/.claude/worktrees/`, en geen `prunable`.
- [ ] **Stap 5:** Hernoem in `~/.claude/projects/` elke map `-home-corneel-repositories-srdp-hhs-demo*` naar de vorm met `-home-corneel-repositories-ovh-platform`.
- [ ] **Stap 6:** Zet in `claude-remote-control-ovh-platform.service` `WorkingDirectory=%h/repositories/ovh-platform` en haal de regel over het oude pad uit het commentaar. Run `systemctl --user daemon-reload` en start de unit. Verwacht: de journal toont `Connecting · ovh-platform`.
- [ ] **Stap 7:** Vervang in `~/.config/lighthouse/host.toml` het pad in `[dispatch] repos` door `/home/corneel/repositories/ovh-platform`. Run `lighthouse config forge.repo` in de hoofdcheckout. Verwacht: `ceferonl/ovh-platform`.
- [ ] **Stap 8:** Zet in `~/.kenn/forge/config.toml` de repo `name = "ovh-platform"`. Lees in de documentatie van kenn-forge hoe een repo onder een nieuwe naam opnieuw wordt gekloond, en doe dat. Verwacht: `kenn_forge_list_repos` toont `ceferonl/ovh-platform`.
- [ ] **Stap 9:** Verplaats `~/.config/srdp-hhs/` naar `~/.config/ovh-platform/`, met de rechten intact (`stat -c %a` geeft `600` per bestand).
- [ ] **Stap 10:** Maak in `~/repositories/personal_ai_agent` een PR die `forge_agent.sh:689-691` naar `~/.config/ovh-platform` laat wijzen en `deploy/beelink/env-templates/kenn-forge-config.toml:455` op `ovh-platform` zet. Volg de regels van die repo.

## Taak 3: De stack-clone en de Beelink-stack

- [ ] **Stap 1:** Lees `scripts/beelink_stack.py` rond `foreign_containers` (regel 272) en `up` (regel 589). `up` draait `_beelink-up` met `--force-recreate --remove-orphans` (`UP_ARGS`, regel 30).
- [ ] **Stap 2:** Verplaats `~/repositories/srdp-hhs-demo-stack` naar `~/repositories/ovh-platform-stack`.
- [ ] **Stap 3:** Run `just beelink-up 9` vanuit een worktree van `main`. Verwacht: exit 0. Bij exit 75 rond je eerst ander werk af en probeer je het daarna opnieuw.
- [ ] **Stap 4:** Run `just beelink-status`. Verwacht: geen vreemde container. Elke `srdp`-container draagt `working_dir` `~/repositories/ovh-platform-stack/deploy/docker`.
- [ ] **Stap 5:** Vergelijk `docker volume ls` met de nulmeting. Verwacht: gelijk.

## Taak 4: Het rename-script

**Files:**
- Create: `~/.local/state/ovh-platform-rename/rename.py` en `~/.local/state/ovh-platform-rename/names.tsv` (buiten de repo, niet gecommit)

**Interfaces:**
- Produces: `uv run --no-project python rename.py --repo <pad> --paths <pathspec>... [--dry-run]`. Het script hernoemt paden met `git mv` en vervangt tokens in de inhoud. Het print per token het aantal vervangingen en de lijst van overgebleven `hhs`-treffers.

- [ ] **Stap 1:** Zet in `names.tsv` één regel per token, `oud<TAB>nieuw`, uit sectie 5 van de spec, aangevuld volgens de regels van sectie 4 voor elke token uit `git grep -ohi -E '[A-Za-z0-9_.-]*hhs[A-Za-z0-9_.-]*'`. Elke regel is een letterlijke string. Hoofdletters zijn aparte regels (`HHS_`, `Hhs`, `HHs`).
- [ ] **Stap 2:** Schrijf `rename.py`. Het sorteert de tokens van lang naar kort. Het slaat elk pad over dat onder de uitsluitingen van de Global Constraints valt. Het vervangt nooit binnen een match van `[a-z0-9-]+\.hhs\.` of binnen `hhs-demo-client`, `hhs-demo-norole`, `hhs-demo-viewer` of `hhs-padc-`. Mappen worden hernoemd vóór de bestanden erin.
- [ ] **Stap 3:** Run met `--dry-run` op de hele repo. Verwacht: geen treffer van `hr-hr`, `hr_hr`, `platform-platform`, `org.example.example` of een token dat met `-` of `_` begint of eindigt. Het aantal `.hhs.`-treffers is gelijk aan de nulmeting.

## Taak 5: Compose, Traefik en de Dagster-workspace

**Files:**
- Rename en split: `deploy/docker/docker-compose.hhs.yml` → `docker-compose.platform.yml` + `docker-compose.hr.yml`; `deploy/docker/docker-compose.pad-d.yml` → `docker-compose.integration.yml`, met de HR-delen in `docker-compose.hr.yml` of `docker-compose.hr-integration.yml`
- Rename: `deploy/docker/hhs-kafka-init.sh`, `deploy/docker/hhs-kafka-connect/`, `deploy/docker/hhs-cdc-source.sql`, `config/traefik/dynamic/hhs-*.yml`, `config/dagster/workspace.hhs.yaml`
- Modify: `deploy/docker/docker-compose.beelink.yml`, `deploy/docker/docker-compose.override.yml`, `Justfile` (`beelink_compose_files`, `hhs_compose`, `pad_d_compose`)
- Test: `tests/deploy/test_compose*.py`, `tests/deploy/test_compose_beelink.py`

- [ ] **Stap 1:** Run `rename.py` op `deploy/docker config tests/deploy Justfile`, zonder `tests/deploy/test_beelink_stack.py`. Dat bestand en `scripts/beelink_stack.py` gaan mee in Taak 9, samen met de lijst van toegestane recepten.
- [ ] **Stap 2:** Splits `docker-compose.platform.yml` zoals sectie 4.2 van de spec het voorschrijft. `docker-compose.hr.yml` krijgt `hr-source`, `dagster-code-hr`, `streamlit` en hun volumes. Kies voor `hr-source-cdc-init` en de override van `dagster-code-hr` uit de integratielaag op grond van `depends_on`.
- [ ] **Stap 3:** Werk de sets in de Justfile bij. `platform_compose` laadt `docker-compose.yml`, `docker-compose.override.yml`, `docker-compose.platform.yml` en `docker-compose.hr.yml`. De set van de integratielaag voegt daar `docker-compose.integration.yml` aan toe. `beelink_compose_files` bevat alle vijf plus `docker-compose.beelink.yml` als laatste.
- [ ] **Stap 4: Schrijf de test van Review Focus 3** in `tests/deploy/test_compose_beelink.py`.

```python
def test_beelink_set_has_every_overlay():
    """The Beelink compose set loads the platform, hr and integration overlays."""
    files = beelink_compose_files().split(":")
    assert {"docker-compose.platform.yml", "docker-compose.hr.yml", "docker-compose.integration.yml"} <= set(files)
    assert files[-1] == "docker-compose.beelink.yml"
```

`beelink_compose_files()` leest de waarde uit `just --evaluate beelink_compose_files`.

- [ ] **Stap 5:** Vergelijk `docker compose config` van elke set met de nulmeting. Vervang in de oude uitvoer de oude namen door de nieuwe met `names.tsv`, sorteer beide en diff ze. Verwacht: geen verschil.
- [ ] **Stap 6:** Run `uv run pytest tests/deploy -q` en `uv run pytest tests/deploy/test_compose_beelink.py`. Verwacht: PASS.
- [ ] **Stap 7:** Commit.

## Taak 6: Chart, registry en release

**Files:**
- Rename en split: `deploy/kubernetes/srdp-chart/values-hhs.yaml` → `values-platform.yaml` + `values-hr.yaml`; `values-local-hhs.yaml` → `values-local-platform.yaml` + `values-local-hr.yaml`
- Modify: `deploy/kubernetes/srdp-chart/templates/_helpers.tpl:269-287`, `deploy/kubernetes/srdp-chart/values.yaml` (`global.hhsRegistry`, `hhs: true`, `srdp-hhs-setup`, `hhs-hr`), `srdp.toml:9-12`
- Rename: `.github/workflows/hhs-release.yml` → `platform-release.yml`, `scripts/hhs_release.py` → `scripts/platform_release.py`, `tests/deploy/test_hhs_release.py` → `test_platform_release.py`
- Modify: `.github/workflows/images.yml`
- Test: `tests/deploy/test_helm*.py`, `tests/deploy/test_platform_release.py`

**Interfaces:**
- Produces: image-vlag `project: true`, `global.projectRegistry`, `srdp.toml` `[deploy] project_registry`, workflow-trigger `tags: ["platform-v*"]`, images `srdp-oeapi-api`, `srdp-hr-dashboard`, `hr`, `srdp-platform-setup`.

- [ ] **Stap 1:** Run `rename.py` op `deploy/kubernetes srdp.toml .github scripts tests/deploy`.
- [ ] **Stap 2:** In `_helpers.tpl` heet de variabele `$project`, en de fout luidt `image %s is both platform and project`.
- [ ] **Stap 3:** Splits de values-bestanden. `values-hr.yaml` krijgt de instellingen van `hr-source`, de HR-codelocatie en het HR-dashboard. `values-platform.yaml` krijgt de rest.
- [ ] **Stap 4:** Vergelijk `helm template` van elke set met de nulmeting, op dezelfde manier als Taak 5 stap 5. Een set die nu `values-hhs.yaml` laadt, laadt na de rename `values-platform.yaml` en `values-hr.yaml`. Verwacht: geen verschil.
- [ ] **Stap 5:** Run `uv run pytest tests/deploy -q`. Verwacht: PASS. De test die het registry tegen `srdp.toml` controleert, leest `project_registry`.
- [ ] **Stap 6:** Commit.

## Taak 7: Het Python-project, de pakketten en CI

**Files:**
- Rename: `projects/hhs-hr/` → `projects/hr/`, `tests/projects/hhs_hr/` → `tests/projects/hr/`
- Modify: `pyproject.toml:52,83,228`, `uv.lock`, `lighthouse.toml:30`, `.github/workflows/ci.yml:66-100`, `src/srdp/setup/local_secrets.py:537-640`, `src/srdp/setup/padc_oidc.py`, `projects/hr/src/**`, `e2e/**`, `scripts/**`
- Test: de hele testset

- [ ] **Stap 1:** Run `rename.py` op `projects tests src e2e scripts pyproject.toml lighthouse.toml .github/workflows/ci.yml`, zonder `scripts/beelink_stack.py` en `tests/deploy/test_beelink_stack.py` (Taak 9).
- [ ] **Stap 2:** Run `uv lock`. Verwacht: `uv.lock` noemt de extra `platform` en niet meer `hhs`.
- [ ] **Stap 3:** Controleer de namen met staat uit sectie 4.4 van de spec: `hr_ingest`, `hr_cdc`, `oeapi/`, `uc3/`, `uc3_delivery_sensor`, de codelocatie `hr` en de `hr_*`-jobs, schedules en sensoren.
- [ ] **Stap 4:** Run de test-gate met de nieuwe extra: `uv run --extra ducklake --extra openlineage --extra api --extra dbt --extra platform pytest -q`. Verwacht: PASS met evenveel tests als op `main`.
- [ ] **Stap 5: Review Focus 4.** Run `uv run pytest --collect-only -q <args>` voor de `args` van elke shard in `ci.yml`. Verwacht: elke shard verzamelt meer dan nul tests, en samen evenveel als de hele set.
- [ ] **Stap 6:** Run `uv run ruff check`, `uv run ruff format --check`, `uv run ty check` en `lighthouse imports check`. Verwacht: geen fout.
- [ ] **Stap 7:** Commit.

## Taak 8: Java

**Files:**
- Rename: `integration/*/src/*/java/nl/hhs/` → `integration/*/src/*/java/org/example/`, en `spikes/camel-kafka` op dezelfde manier
- Modify: `integration/pom.xml`, `integration/*/pom.xml` (`groupId`), elke verwijzing naar een Java-klasse in Compose en de Justfile, en het Maven-volume `srdp-hhs-m2` in `Justfile:2581` → `srdp-integration-m2`

- [ ] **Stap 1:** Run `rename.py` op `integration spikes deploy/docker Justfile`.
- [ ] **Stap 2:** Run `just integration-mvn -q verify`. Verwacht: BUILD SUCCESS met evenveel tests als op `main`.
- [ ] **Stap 3:** Commit.

## Taak 9: Justfile-recepten, docs en instructies

**Files:**
- Modify: `Justfile`, `scripts/beelink_stack.py:31,774,786`, `README.md`, `DEMO-CHANGES.md`, `AGENTS.md`, `CLAUDE.md`, `.github/instructions/*.md`, de living docs in `docs/` buiten de uitsluitingen, `zensical.toml` als een pad in de navigatie verandert
- Test: `tests/deploy/test_beelink_stack.py`

De recepten krijgen deze namen. Een recept dat al bestaat, krijgt het voorvoegsel `platform-`.

| Nu | Nieuw |
|---|---|
| `hhs-up`, `hhs-down`, `hhs-demo` | `platform-up`, `platform-down`, `platform-demo` |
| `hhs-zitadel` | `demo-accounts` |
| `hhs-soap-send`, `hhs-events`, `hhs-kafka`, `hhs-check-kafka-access` | `soap-send`, `events`, `kafka`, `check-kafka-access` |
| `hhs-soap-events` | `hr-contract-events` |
| `hhs-seed`, `hhs-cdc-drop-slot` | `hr-seed`, `hr-cdc-drop-slot` |
| `hhs-check-orchestration`, `hhs-check-lineage`, `hhs-check-openmetadata`, `hhs-check-uc3` | `check-orchestration`, `check-lineage`, `check-openmetadata`, `check-uc3` |
| `hhs-uc3`, `hhs-uc3-replay`, `hhs-uc3-schedule`, `hhs-uc3-chain`, `hhs-uc3-dlt`, `hhs-uc3-files`, `hhs-uc3-reset` | `uc3`, `uc3-replay`, `uc3-schedule`, `uc3-chain`, `uc3-dlt`, `uc3-files`, `uc3-reset` |
| `hhs-openmetadata-env`, `-setup`, `-stop`, `-start`, `-remove` | `openmetadata-env`, `-setup`, `-stop`, `-start`, `-remove` |
| `hhs-record`, `hhs-record-viewer`, `hhs-presentation` | `demo-record`, `demo-record-viewer`, `demo-presentation` |
| `hhs-entra-check` | `entra-check` |
| `pad-d-up`, `pad-d-down` en andere `pad-d-*` | `integration-up`, `integration-down`, `integration-*` |
| `local-deploy-hhs`, `kind-load-hhs-images` | `local-deploy-platform`, `kind-load-project-images` |

`beelink-run` laat nu elk recept met het voorvoegsel `hhs-` draaien (`scripts/beelink_stack.py:786`). Daarom gaat de lijst van toegestane recepten in dezelfde commit mee.

**Interfaces:**
- Produces: `ALLOWED_RECIPES: frozenset[str]` in `scripts/beelink_stack.py`, en `_recipe_allowed(recipe: str) -> bool`, dat `recipe in ALLOWED_RECIPES` teruggeeft. `FORBIDDEN_RECIPES` vervalt.

- [ ] **Stap 1: Schrijf de falende tests** in `tests/deploy/test_beelink_stack.py`.

```python
def test_allowed_recipes_exist_in_justfile():
    """Every allowed recipe is a recipe of the Justfile."""
    recipes = set(re.findall(r"^([a-z][a-z0-9-]*)\b[^\n:=]*:", JUSTFILE.read_text(), re.M))
    assert beelink_stack.ALLOWED_RECIPES <= recipes

def test_stack_lifecycle_not_allowed():
    """beelink-run refuses the recipes that start, stop or provision the stack."""
    for recipe in ("platform-up", "platform-down", "demo-accounts"):
        assert not beelink_stack._recipe_allowed(recipe)

def test_hr_seed_is_allowed():
    """beelink-run accepts a stack recipe."""
    assert beelink_stack._recipe_allowed("hr-seed")
```

- [ ] **Stap 2:** Run `uv run pytest tests/deploy/test_beelink_stack.py -q`. Verwacht: FAIL, omdat `ALLOWED_RECIPES` niet bestaat.
- [ ] **Stap 3:** Run `rename.py` op `Justfile README.md DEMO-CHANGES.md AGENTS.md CLAUDE.md .github/instructions docs scripts/beelink_stack.py tests/deploy/test_beelink_stack.py`.
- [ ] **Stap 4:** Zet `ALLOWED_RECIPES` op de nieuwe namen uit de tabel, behalve `platform-up`, `platform-down` en `demo-accounts`. De help-tekst op regel 774 wordt `run a stack recipe on the stack`. Oude tests die het voorvoegsel `hhs-` verwachten, gaan mee.
- [ ] **Stap 5:** Run `uv run pytest tests/deploy/test_beelink_stack.py -q`. Verwacht: PASS.
- [ ] **Stap 6:** Herschrijf de zinnen waarin "HHs" de organisatie is naar "de instelling", en "de HHs-demo" naar "het platform". Het script doet dat niet goed, dus dit gebeurt met de hand, per bestand.
- [ ] **Stap 7:** Zet de regex van het UC3-bestand in `Justfile:298` op `^hr-medewerkers-[0-9a-f-]+\.csv$`, en de synthetische codes op `ORG-ICT`, `ORG-FIN` en `ORG-HRM`.
- [ ] **Stap 8:** Run `just --list`. Verwacht: geen recept met `hhs` in de naam.
- [ ] **Stap 9:** Commit.

## Taak 10: De rename-PR

- [ ] **Stap 1:** Run `git grep -i hhs -- . ':!docs/specs' ':!docs/research' ':!docs/adr'`. Verwacht: alleen de plekken van sectie 5.7 van de spec. Elke andere treffer wordt alsnog hernoemd, of krijgt een reden in de PR-body.
- [ ] **Stap 2:** Run `git diff --stat origin/main -- deploy/opentofu deploy/gitops docs/specs docs/research docs/adr`. Verwacht: leeg.
- [ ] **Stap 3:** Run de volledige test-gate, `just integration-mvn -q verify` en `uv run pytest tests/deploy/test_compose_beelink.py`. Verwacht: PASS.
- [ ] **Stap 4:** Push en open de PR met `/lighthouse-write-pr`, met `Refs #355`. De body bevat de naamtabel, de treffers voor en na, de diff van `docker compose config` en `helm template` (leeg), en de lijst van overgebleven treffers.
- [ ] **Stap 5:** Squash-merge als alle checks groen zijn.

## Taak 11: De Beelink opnieuw bouwen en vullen, en het venster sluiten

- [ ] **Stap 1:** Run `just beelink-up 9` vanuit een worktree van `main`. Verwacht: exit 0, en `just beelink-status` toont geen `srdp-dagster-code-hhs` meer.
- [ ] **Stap 2:** Bepaal welke staat van de oude namen nog bestaat: de dlt-staat van `hhs_hr_ingest` en `hhs_hr_cdc` in het volume `dlt-state`, de rijen in de HR-schema's van DuckLake, de jobs `hhs_*` in Marquez en OpenMetadata, en de cursors van de oude sensoren in Dagster. Ruim die op binnen de diensten zelf, met `just beelink-run hr-seed reset` en waar nodig `just beelink-run openmetadata-remove`. Verwijder geen volume.
- [ ] **Stap 3:** Vul de stack opnieuw met `just beelink-run platform-demo`. Verwacht: exit 0.
- [ ] **Stap 4:** Tel de rijen per tabel opnieuw. Verwacht: gelijk aan de nulmeting van Taak 0 en geen dubbele sleutels. Zet de cijfers als commentaar op #355.
- [ ] **Stap 5:** Maak een tag `platform-v0.1.0-rc.7` op `main` en push hem. Het volgnummer sluit aan op de laatste oude tag `hhs-v0.1.0-rc.6`. Verwacht: `platform-release.yml` slaagt, en de images `srdp-oeapi-api`, `srdp-hr-dashboard`, `hr` en `srdp-platform-setup` staan in `ghcr.io/ceferonl`. Flux blijft op `0.1.0-rc.5` tot #356.
- [ ] **Stap 6:** Start de dispatch weer: `systemctl --user start lighthouse-tick.timer`. Verwacht: `is-active` geeft `active`.
- [ ] **Stap 7:** Sluit #355 met `/lighthouse-close-issue 355`.
