# Ontwerp: generieke namen in plaats van hhs

Issue: #355. Plan: `docs/specs/2026-12-24-generieke-namen-plan.md`.
Status: goedgekeurd door de maintainer op 2026-12-24.
Deze spec bevat geen implementatie en geen plan.

> **Wijziging op 2026-12-24, na stap A.** De maintainer koos een andere naam voor de repo, omdat het platform niet alleen op OVHcloud draait.
> De repo heet `ceferonl/polder`, de hoofdcheckout `~/repositories/polder` en de stack-clone `~/repositories/polder-stack`.
> De map met demo-secrets heet `~/.config/platform/`, zodat een volgende reponaam die map niet raakt.
> Polder is een naam en `platform` blijft het woord voor de stack in de code.
> Waar hieronder `ovh-platform` staat, gelden deze namen.

## 1. Doel en waarom

De repo `ceferonl/srdp-hhs-demo` is publiek.
De maintainer wil er zelf op voortbouwen en wil dat anderen dat ook kunnen.
De maintainer wil HHs bovendien laten zien dat het platform generiek is.
Een repo waarin `hhs` op ruim 2.700 plekken staat, vertelt het omgekeerde verhaal.

Het doel is dat elke naam zegt wat het ding doet.
De naam van een klant of een aanbestedingsperceel hoort er niet in.

De maintainer gaf een toets voor elke naam.
Als er een tweede domein bij komt, zoals onderwijsdata, komt dat dan in dezelfde map of hetzelfde bestand?
Een generiek ding neemt het nieuwe domein op, en een domeinding krijgt een broertje ernaast.

De repo en de lokale map heten na dit werk `ovh-platform`.

## 2. Afbakening

### 2.1 Doelen

- De GitHub-repo wordt `ceferonl/ovh-platform`, de hoofdcheckout `~/repositories/ovh-platform` en de stack-clone `~/repositories/ovh-platform-stack`.
- Code, bestandsnamen, Justfile-recepten, Compose, de chart, de workflows, de tests en de living docs krijgen namen volgens de regels van sectie 4.
- De Remote Control-server `ovh-platform` werkt na de rename vanuit de nieuwe map.
- De Beelink-stack draait na de rename vanuit de nieuwe stack-clone. De volumes blijven, en de demo-staat wordt opnieuw gevuld (sectie 4.4).

### 2.2 Buiten deze spec

Elk punt hieronder krijgt een eigen issue, zie sectie 9.

- Alles onder `deploy/gitops/`. Flux op de clusters leest `main`, en `deploy/gitops/srdp/base/helmchart.yaml` noemt `values-hhs.yaml`, de HelmRepository `srdp-hhs` en een cosign-regex op `ceferonl/srdp-hhs-demo/.github/workflows/hhs-release.yml@refs/tags/hhs-v.*`. De leaves pinnen chart `0.1.0-rc.5`, en die gepubliceerde chart bevat `values-hhs.yaml` nog. Zolang gitops niet verandert, blijft Flux dus werken. De eerste `platform-v*`-release vraagt dat de pins, `valuesFiles` en de regex tegelijk meegaan. Dat doet het infra-issue.
- Namen van live cloud-resources: de tofu-resourcenamen (`srdp-hhs-dev`, `srdp-hhs-headscale`, `srdp-hhs-dns-*`, IAM-users), de state-bucket `srdp-hhs-tfstate-*`, de map `deploy/opentofu/ovhcloud/pad-c/` met state-key `pad-c/<env>.tfstate` en de Flux-URL in de tofu-variabelen.
- De namen van de GitHub Apps (`srdp-hhs-agent`, `srdp-hhs-atlantis-*`) en van de Entra-app-registratie `srdp-hhs-demo-zitadel`, met de bestandsnamen van hun sleutels in `~/.config/ovh-platform/`. De naam van een GitHub App staat publiek op elke commit en elk commentaar van die app.
- De hostnamen. `<env>.hhs.<zone>` en elke andere URL met `hhs` blijven voorlopig staan.
- De Zitadel-accounts `hhs-demo-client`, `hhs-demo-norole` en `hhs-demo-viewer` (`e2e/record_viewer.py`), de secrets-bestanden `hhs-padc-<env>-accounts` (`src/srdp/setup/padc_oidc.py`) en het bestand met de secrets van de demo-accounts. Die zijn van buiten niet zichtbaar en kunnen veel later.
- De opsplitsing van `projects/hhs-hr` in generieke platformcode in `src/srdp/` en echte HR-logica (sectie 4.3).
- De splitsing van de Compose-overlay in een lakehouse-deel en een integratie-deel (sectie 4.2).
- Bestaande git-tags `hhs-v*`, gepubliceerde images en releases. Die zijn onveranderlijk en blijven bestaan.

### 2.3 Niet aanraken

- De historische specs in `docs/specs/` (981 keer `hhs` in 22 bestanden). Het zijn gedateerde verslagen van besluiten. Een spec die naar een hernoemd bestand verwijst, houdt de oude naam, omdat die naam toen klopte.
- Onderzoeksverslagen in `docs/research/`, om dezelfde reden.
- `docs/adr/`. Een ADR is ook een besluit op een moment.
- De GitHub-milestones, zoals "Pad A" tot en met "Pad D". Die zijn planning en geen code.

### 2.4 Wat dit werk mislukt maakt

- Een volume op de Beelink-stack gaat verloren, of de stack draait na het opnieuw vullen met dubbele of ontbrekende rijen.
- Live infra op OVHcloud verandert of wordt vernietigd, omdat tofu een hernoemde resource ziet.
- De repo blijft half hernoemd achter, met twee namen voor één ding.
- Lopende controller-runs gaan stuk zonder dat iemand het merkt.

## 3. Huidige situatie

De cijfers hieronder zijn op 2026-12-24 gemeten op `e6ab4ba`, met `git grep -i hhs`.

| Plek | Treffers | Bestanden |
|---|---|---|
| Alles behalve `docs/specs/` | ongeveer 1.740 | 195 |
| Historische specs | 981 | 22 |
| Living docs (`docs/` zonder specs) | 338 | 23 |
| Paden met `hhs` | 153 | |

Buiten de repo:

- `~/.config/lighthouse/host.toml` (`[dispatch] repos`), `~/.kenn/forge/config.toml` en de template daarvan in `personal_ai_agent/deploy/beelink/env-templates/kenn-forge-config.toml`.
- De kenn-forge-clone `~/.kenn/forge/clones/…/ceferonl/srdp-hhs-demo.git` met zijn worktrees onder `~/.kenn/forge/worktrees/github/github.com/ceferonl/srdp-hhs-demo/`.
- `personal_ai_agent/scripts/forge_agent.sh` bindt `~/.config/srdp-hhs` in de unit van een controller-run.
- De demo-secrets in `~/.config/srdp-hhs/`. Repo-bestanden verwijzen er 135 keer naar.
- De stack-clone `~/repositories/srdp-hhs-demo-stack`. Alle containers van de Compose-stack `srdp` dragen dat pad als `com.docker.compose.project.working_dir`.
- Negen lokale worktrees onder `.claude/worktrees/`, met absolute paden in hun `.git`-bestand.
- De Claude-projectmappen `~/.claude/projects/-home-corneel-repositories-srdp-hhs-demo*`, met de sessiegeschiedenis.
- De unit `~/.config/systemd/user/claude-remote-control-ovh-platform.service`, met `WorkingDirectory=%h/repositories/srdp-hhs-demo`.

Drie feiten bepalen het risico.

- De Compose-projectnaam is vast `srdp` (`deploy/docker/docker-compose.yml`), en geen enkel volume heeft `hhs` in de naam. Een rename van map of service raakt dus geen volumenaam. Binnen de volumes hangt wel staat aan namen, zie sectie 4.4.
- GitHub stuurt na een rename de oude URL door, zowel voor git als voor de API. De Flux-URL in tofu blijft daardoor werken tot het infra-issue hem aanpast.
- De chart kent al de vlag `platform: true` met `global.platformRegistry`, voor de upstream-images `srdp-setup`, `duckdb-ui` en `hub`. Het woord `platform` is in de chart dus al bezet.

## 4. Naamregels

### 4.1 De regels

0. De toets van sectie 1 gaat boven elke regel hieronder. Een bestand of map dat bij een tweede domein zowel generieke als HR-inhoud zou bevatten, wordt gesplitst.
1. Als de rest van de naam het ding al beschrijft, valt het voorvoegsel `hhs` weg. Voorbeelden zijn `hhs-kafka-init.sh` → `kafka-init.sh` en `hhs-login.yml` → `login.yml`.
2. `lakehouse` is het dataplatform zonder integratie: Dagster, DuckLake, de API, het dashboard en OpenMetadata.
3. `integration` is de integratielaag: Kafka Connect met Debezium, Camel SOAP en Gravitee. In de code heet dat nu "pad D".
4. `platform` is die twee samen: de hele stack en de release.
5. `hr` staat alleen op code met echte HR-logica, zoals het HR-model, de HR-assets, de mapping naar OEAPI en het HR-dashboard.
6. Waar `hhs` de organisatie aanduidt, wordt het in de docs "de instelling". In synthetische data wordt het een neutrale code.
7. Een URL of hostnaam met `hhs` blijft staan. De variabele eromheen krijgt wel een nieuwe naam.
8. In de chart komt `platform` niet terug als vlag of registry, omdat `platform: true` al bestaat. Wat `hhs` daar aanduidt, zijn de images die deze repo zelf bouwt uit `projects/`. Dat wordt `project`.
9. Padnamen ("pad A", "pad D") in bestandsnamen gaan mee volgens regels 2 tot en met 4. In lopende tekst van de living docs mag "pad D" blijven als verwijzing naar de planning.

### 4.2 De overlays: per laag en per domein

`docker-compose.hhs.yml` bevat de HR-codelocatie, de HR-bron, de API, het dashboard, OpenMetadata en ook de Kafka-broker, `kafka-init` en `gold-event-listener`.
De HR-codelocatie leest van Kafka (`etl/cdc.py`, `etl/events.py`, `etl/event_sensor.py`).
Het bestand mengt dus twee lagen en een domein.

De rename-PR splitst het op domein, omdat de toets dat vraagt en het geen codewerk is.

- `docker-compose.platform.yml` krijgt de generieke services en de overrides van upstream-services: Postgres-instellingen, `dagster-code`, `dagster-webserver`, `dagster-daemon`, Kafka, `kafka-init`, `gold-event-listener`, de API, Traefik, de login en OpenMetadata.
- `docker-compose.hr.yml` krijgt de HR-services: `hr-source`, `dagster-code-hr` en `streamlit` als HR-dashboard.
- `docker-compose.pad-d.yml` wordt `docker-compose.integration.yml`. De HR-delen daarin, `hr-source-cdc-init` en de override van `dagster-code-hr`, gaan naar `docker-compose.hr.yml`, of naar een eigen `docker-compose.hr-integration.yml` als ze alleen met de integratielaag werken. De bouwer kiest dat op grond van de `depends_on`-ketens.
- Voor de chart geldt hetzelfde: `values-platform.yaml` en `values-hr.yaml`, en lokaal `values-local-platform.yaml` en `values-local-hr.yaml`.

Compose voegt de bestanden samen. Het bewijs dat er niets verandert, is dat `docker compose config` met de oude set bestanden gelijk is aan die met de nieuwe set, op de hernoemde namen na. Voor de chart geldt dat voor `helm template`.

De lakehouse en de integratielaag blijven in `docker-compose.platform.yml` samen, omdat de HR-codelocatie van Kafka leest.
Die splitsing is codewerk en krijgt een eigen issue.

### 4.3 De HR-codelocatie

`projects/hhs-hr` is vandaag de enige plek waar de generieke flow staat, en HR is de enige dataset die erdoorheen gaat.

| Soort | Modules |
|---|---|
| Echt HR | `ingest`, `silver`, `cdc_silver`, `gold`, `platinum`, `platinum_columns`, `gold_ods`, `quarantine`, `rules`, `uc3`, `seed/`, `contracts/hr_*.yaml`, `api/oeapi.py`, `api/mapping.py`, `api/models.py`, `report/` |
| Generiek | `cdc`, `events`, `event_sensor`, `event_listener`, `event_access_check`, `freshness`, `lineage`, `lineage_check`, `openmetadata`, `openmetadata_setup`, `openmetadata_check`, `orchestration*`, `ods`, `api/auth.py`, `api/ods.py`, `api/app.py` |

Het aparte issue toetst deze indeling opnieuw. `uc3` en `seed/` bevatten HR-data, maar mogelijk ook een generiek mechanisme.

In deze rename wordt het project `projects/hr`, de codelocatie `hr` en de service `dagster-code-hr`.
Die namen beschrijven het domein waarvoor de codelocatie draait.
Het aparte issue verhuist de generieke modules naar `src/srdp/`, waarna de naam ook de inhoud precies dekt.
Onderwijsdata wordt dan `projects/education` naast `projects/hr`, en beide gebruiken de code in `src/srdp/`.

De OEAPI-API staat nu in `projects/hhs-hr/api`.
OEAPI is de Open Education API, dus onderwijsdata komt in dezelfde API.
De API hoort daarom niet in het HR-project.
Het aparte issue verhuist hem. Alleen de HR-mapping naar OEAPI blijft bij HR.

### 4.4 Namen met staat

Sommige namen dragen staat op de Beelink-stack:

- de dlt-pipelines `hhs_hr_ingest` en `hhs_hr_cdc` (`seed/lakehouse.py`), met hun incrementele cursors in `dlt-state` en DuckLake;
- de asset keys `hhs_api/…` en `hhs_uc3/…` (`etl/uc3.py`), met hun materialisatiegeschiedenis in Dagster en hun jobs in Marquez en OpenMetadata;
- sensoren zoals `hhs_uc3_delivery_sensor`, waarvan de cursor een Kafka-offset is;
- de codelocatie `hhs-hr`, de jobs en de schedules.

De maintainer koos op 2026-12-24 voor hernoemen en opnieuw vullen.
De data is synthetisch, en juist deze namen zijn zichtbaar in de Dagster-UI en in OpenMetadata.
De run-geschiedenis van de demo tot nu toe gaat daarbij verloren.

Na de merge van stap B wordt de demo-staat op de Beelink opnieuw opgebouwd.
De bouwer bepaalt welke staat weg moet: de dlt-staat van de oude pipelines, de HR-schema's in DuckLake, de oude jobs in Marquez en OpenMetadata, en de sensorcursors.
Het resultaat moet gelijk zijn aan een verse installatie: dezelfde aantallen rijen per tabel, geen dubbele rijen, en `just platform-demo` slaagt.
Geen enkel volume wordt daarbij verwijderd. Opruimen gebeurt binnen de diensten zelf, of met `just hr-seed reset`.

## 5. Naamtabel

De tabel geeft elke naam die op meer dan één plek staat of die van buiten zichtbaar is.
Voor de rest past de bouwer de regels van sectie 4 toe.
Een naam die hier staat, wint van de regels.

### 5.1 Repo en paden buiten de repo

| Nu | Nieuw |
|---|---|
| `ceferonl/srdp-hhs-demo` | `ceferonl/ovh-platform` |
| `~/repositories/srdp-hhs-demo` | `~/repositories/ovh-platform` |
| `~/repositories/srdp-hhs-demo-stack` (Justfile `stack_owner`) | `~/repositories/ovh-platform-stack` |
| `~/.config/srdp-hhs/` | `~/.config/ovh-platform/` |
| `lighthouse.toml` `repo` | `ceferonl/ovh-platform` |

### 5.2 Compose, Traefik en Dagster

| Nu | Nieuw |
|---|---|
| `deploy/docker/docker-compose.hhs.yml` | `docker-compose.platform.yml` en `docker-compose.hr.yml` (sectie 4.2) |
| `deploy/docker/docker-compose.pad-d.yml` | `docker-compose.integration.yml`, met de HR-delen apart (sectie 4.2) |
| `deploy/docker/hhs-kafka-init.sh` | `kafka-init.sh` |
| `deploy/docker/hhs-kafka-connect/` | `kafka-connect/` |
| `deploy/docker/hhs-cdc-source.sql`, mount `/etc/hhs/` | `hr-cdc-source.sql`, mount `/etc/hr-source/` |
| `config/traefik/dynamic/hhs-{login,oeapi,gateway,monitoring,openmetadata}.yml` | `{login,oeapi,gateway,monitoring,openmetadata}.yml` |
| `config/dagster/workspace.hhs.yaml` | `workspace.platform.yaml` |
| service `dagster-code-hhs`, container `srdp-dagster-code-hhs` | `dagster-code-hr`, `srdp-dagster-code-hr` |
| `location_name: hhs-hr` | `hr` |

### 5.3 Justfile

| Nu | Nieuw |
|---|---|
| `hhs-up`, `hhs-down`, `hhs-demo` | `platform-up`, `platform-down`, `platform-demo` |
| `hhs-soap-send`, `hhs-events`, `hhs-kafka` | `soap-send`, `events`, `kafka` |
| `hhs-soap-events` (leest `srdp.hr.contract.changed`) | `hr-contract-events` |
| `hhs-seed` (draait in de HR-codelocatie), `hhs-cdc-drop-slot` (slot `hr_cdc`) | `hr-seed`, `hr-cdc-drop-slot` |
| `hhs-check-*` | `check-*` |
| `hhs-openmetadata-*` | `openmetadata-*` |
| `hhs-uc3*` | `uc3*` |
| `local-deploy-hhs`, `kind-load-hhs-images` | `local-deploy-platform`, `kind-load-project-images` |
| variabelen `hhs_compose`, `hhs_registry`, `hhs_login_public_host` | `platform_compose`, `project_registry`, `login_public_host` |

Een nieuw recept mag niet botsen met een bestaand upstream-recept.
Een botsing krijgt het voorvoegsel `platform-`.

`scripts/beelink_stack.py` laat `beelink-run` nu elk recept met het voorvoegsel `hhs-` draaien, behalve die in `FORBIDDEN_RECIPES`.
Zonder gemeenschappelijk voorvoegsel werkt die regel niet meer.
Het wordt een expliciete lijst van toegestane recepten in `beelink_stack.py`, met een test die elke naam in de lijst tegen de Justfile controleert.
Dat is de keuze van de ontwerper: een voorvoegsel `platform-` op elk stack-recept zou de namen minder beschrijvend maken.

### 5.4 Chart, registry en release

| Nu | Nieuw |
|---|---|
| `values-hhs.yaml`, `values-local-hhs.yaml` | `values-platform.yaml` en `values-hr.yaml`, lokaal `values-local-platform.yaml` en `values-local-hr.yaml` (sectie 4.2) |
| image-vlag `hhs: true`, `global.hhsRegistry` | `project: true`, `global.projectRegistry` |
| `srdp.toml` `[deploy] hhs_registry` | `project_registry` |
| `.github/workflows/hhs-release.yml`, tags `hhs-v*` | `platform-release.yml`, tags `platform-v*` |
| `scripts/hhs_release.py` | `platform_release.py` |
| image `srdp-hhs-api` | `srdp-oeapi-api` |
| image `srdp-hhs-streamlit` | `srdp-hr-dashboard` |
| image `hhs-hr` | `hr` |
| image `srdp-hhs-setup` (`project: true`) | `srdp-platform-setup`, omdat `srdp-setup` al een upstream-image met `platform: true` is |
| ConfigMap `srdp-hhs-oeapi`, `srdp-hhs-oeapi-ca` | `srdp-oeapi`, `srdp-oeapi-ca` |

De upstream-workflow `release.yml` gebruikt `v*`. Daarom houdt de eigen release een voorvoegsel.

### 5.5 Python, Java en omgevingsvariabelen

| Nu | Nieuw |
|---|---|
| `projects/hhs-hr/`, `tests/projects/hhs_hr/` | `projects/hr/`, `tests/projects/hr/` |
| extra `hhs` in `pyproject.toml` | `platform` |
| Dagster-namen `hhs_hr_*` (job, schedule, sensors) | `hr_*` |
| dlt-pipelines `hhs_hr_ingest`, `hhs_hr_cdc` | `hr_ingest`, `hr_cdc` |
| asset-prefixen `hhs_api/`, `hhs_uc3/`, sensor `hhs_uc3_delivery_sensor` | `oeapi/`, `uc3/`, `uc3_delivery_sensor` |
| env-prefix `HHS_OEAPI_` | `OEAPI_` |
| `HHS_ROLE`, `HHS_IDP`, `HHS_ACCOUNTS`, `HhsSetup`, `provision_hhs`, `ensure_kind_hhs`, `ensure_compose_hhs` | `HR_READER_ROLE`, `LOGIN_IDP`, `DEMO_ACCOUNTS`, `DemoSetup`, `provision_demo_accounts`, `ensure_kind_demo_accounts`, `ensure_compose_demo_accounts` |
| `FakeHhsZitadel`, `_KindHhs` | `FakeZitadel`, `_KindDemoAccounts` |
| tests `test_*hhs*` | dezelfde test met het nieuwe woord |
| Java `nl.hhs.integration` (`soap`, `soap.stub`, `soap.contract`, `uc3`), `nl.hhs.spike` | `org.example.integration` met dezelfde subpackages, `org.example.spike` |
| UC3-bestand `hhs-hr-medewerkers-<run_id>.csv` | `hr-medewerkers-<run_id>.csv` |
| synthetische codes `HHS-ICT`, `HHS-FIN`, `HHS-HRM` | `ORG-ICT`, `ORG-FIN`, `ORG-HRM` |

De stringwaarden van de Zitadel-accounts blijven staan (sectie 2.2). Alleen de Python-namen eromheen veranderen.
`OEAPI_` mag niet botsen met de bestaande constanten `OEAPI_MEDIA_TYPE`, `OEAPI_SPEC_PATH`, `OEAPI_ORGANISATION_TYPES` en `OEAPI_PREFIXES`. Dat zijn geen omgevingsvariabelen, maar de bouwer controleert het.

### 5.6 Docs en instructies

- De living docs, `README`, `DEMO-CHANGES.md`, `AGENTS.md`, `CLAUDE.md` en `.github/instructions/` volgen de tabel.
- "HHs" als organisatie wordt "de instelling". "De HHs-demo" wordt "het platform".
- `docs/reference/lighthouse-init.md` noemt de forge-naam en gaat mee.
- `DEMO-CHANGES.md` krijgt één regel over de rename, met de oude en nieuwe reponaam.

### 5.7 Wat overblijft

Na stap B staat `hhs` nog op deze plekken, en nergens anders.
De cijfers zijn gemeten op `e0b269a`.

| Plek | Treffers | Tot wanneer |
|---|---|---|
| `docs/specs/`, `docs/research/`, `docs/adr/` | 981, enkele, 48 | Blijvend, het zijn verslagen |
| `deploy/opentofu/` | 166 in 62 bestanden | Infra-issue |
| `deploy/gitops/` | 56 in 12 bestanden | Infra-issue |
| Hostnamen `*.hhs.demo-platform.eu`, `mesh.hhs.*` | enkele tientallen | Hostnamen-issue |
| Zitadel-accounts `hhs-demo-*`, bestanden `hhs-padc-<env>-accounts` | 72 | Zitadel-issue |
| De regel over de rename in `DEMO-CHANGES.md` en de oude cosign-identity in `docs/06-deployment.md` | enkele | Blijvend |
| Buiten de repo: de GitHub Apps `srdp-hhs-agent` en `srdp-hhs-atlantis-*` en de Entra-app `srdp-hhs-demo-zitadel` | | Issue GitHub Apps en Entra-app |
| Oude tags `hhs-v*` en oude images | | Blijvend |

Bij stap B (#418) bleken er nog vier soorten te zijn, die deze tabel eerst niet noemde.
De cijfers zijn regels op `bc352330`, buiten `deploy/opentofu/` en `deploy/gitops/`.

| Plek | Regels | Tot wanneer |
|---|---|---|
| Namen in de cloud die code, tests en docs noemen, zoals `srdp-hhs-demo`, `srdp-hhs-dev`, statebestanden, spikes en de Scaleway-testrun | 80 | Infra-issue (#356) |
| Zitadel-account `hhs-uc3-camel` | in de 57 van de Zitadel-accounts | Zitadel-issue (#361) |
| Mappen `~/.config/srdp-hhs` (symlink) en `~/.local/share/srdp-hhs` (bestaande data) | 8 | De symlink tot het infra-issue (#356), de datamap blijvend |
| Links naar `2026-12-19-pad-a-srdp-hhs-hr-design.md`, en oude paden in `.gitleaksignore` | 10 | Blijvend, ze wijzen naar historische bestanden en commits |

`hr` blijft staan op wat echt HR is.
Dat zijn de HR-tabellen (`hr_employee`, `hr_contract`, `hr_organisation`, `silver.hr_*`, `gold.hr_*`), de bron `hr-source` met database `hr`, de topics `srdp.hr.contract.changed` en `hr-cdc.*`, de rol `hr-reader`, de gebruiker `hr-demo`, de contracten `hr_*.yaml`, `docs/reference/hr-model.md`, `projects/hr`, `dagster-code-hr`, `docker-compose.hr.yml`, `values-hr.yaml`, de recepten `hr-*`, het image `hr` en `srdp-hr-dashboard`.

Op drie plekken is `hr` na stap B nog te breed, tot het HR-split-issue klaar is:

- de generieke modules in `projects/hr` (sectie 4.3);
- de generieke sensoren met een `hr_`-naam: run-success, run-failure, freshness, lineage, OpenLineage, OpenMetadata en het gold-event;
- de OEAPI-API in `projects/hr/api`.

## 6. Aanpakken

Er waren drie aanpakken.

1. **Twee stappen.** Stap A hernoemt de repo en de mappen en past alle configuratie buiten de repo aan. Stap B is één mechanische rename-PR in de repo. Stap A is klein en goed te herstellen. Stap B is groot maar mechanisch, en wordt gereviewd via de naamtabel en de tests.
2. **Alles in één keer.** A en B in één onderhoudsmoment. Dat geeft één keer conflicten, maar een fout in stap A komt in een enorme PR terecht, en het herstel wordt lastig.
3. **Per gebied.** Aparte PR's voor Compose en de Justfile, Python, Java, de chart en de release, en de docs. Elke PR is klein, maar lopende branches krijgen vijf keer conflicten, en tussendoor bestaan twee namen naast elkaar. Dat raakt anti-doel 2.4.

De maintainer heeft aanpak 1 niet tegengesproken. Deze spec gaat ervan uit.

## 7. Stap A: repo en mappen

Volgorde, met de dispatch stil (sectie 8):

1. Hernoem de GitHub-repo naar `ceferonl/ovh-platform`.
2. Pas `origin` aan in de hoofdcheckout, de stack-clone en de kenn-forge-clone.
3. Hernoem `~/repositories/srdp-hhs-demo` naar `ovh-platform`, en draai `git worktree repair` voor de negen lokale worktrees.
4. Verplaats de Claude-projectmappen naar de naam die bij het nieuwe pad hoort, zodat de sessiegeschiedenis blijft.
5. Pas `~/.config/lighthouse/host.toml`, `~/.kenn/forge/config.toml` en de template in personal_ai_agent aan. De kenn-forge-clone en zijn worktrees moeten onder de nieuwe naam terechtkomen. Hoe dat het veiligst gaat, bepaalt de bouwer met de documentatie van kenn-forge.
6. Hernoem `~/.config/srdp-hhs/` naar `~/.config/ovh-platform/`. Pas `forge_agent.sh` in personal_ai_agent aan, met een eigen PR daar.
7. Pas `WorkingDirectory` aan in de Remote Control-unit en herstart die.
8. Hernoem de stack-clone naar `~/repositories/ovh-platform-stack`. Bouw de stack opnieuw met `just beelink-up`, zodat elke container het nieuwe `working_dir` draagt. De volumes blijven, omdat de projectnaam `srdp` blijft.

Stap A wijzigt in de repo zelf alleen de verwijzingen naar de reponaam en de paden: `lighthouse.toml`, de Justfile-default `stack_owner`, `~/.config/srdp-hhs` in docs en scripts, `e2e/conftest.py`, de cosign-identity in `docs/06-deployment.md` en de testverwachtingen in `tests/deploy/test_beelink_stack.py`.
Dat gaat in een kleine eigen PR, die direct na de GitHub-rename wordt gemerged.
De Flux-URL in de tofu-variabelen blijft staan voor het infra-issue.

## 8. Stap B: de rename-PR

- Een script in de worktree, buiten de repo, past de naamtabel toe met `git mv` voor paden en een vervanging per token voor de inhoud. Het script slaat `docs/specs/`, `docs/research/`, `docs/adr/` en de URL's van regel 7 over.
- De PR-body bevat de naamtabel, het aantal treffers voor en na, en de lijst van overgebleven `hhs`-treffers met de reden per treffer.
- De PR-body toont dat `docker compose config` en `helm template` voor en na gelijk zijn, op de hernoemde namen na.
- Na de PR geeft `git grep -i hhs -- . ':!docs/specs' ':!docs/research' ':!docs/adr'` alleen URL's, Zitadel-accountnamen, live resourcenamen en tags uit sectie 2.2.
- De volledige testset, ruff, ty, `lighthouse imports check`, de Java-build en `uv run pytest tests/deploy/test_compose_beelink.py` zijn groen.
- Na de merge bouwt `just beelink-up` de stack opnieuw vanaf `main`. `dagster-code-hr` vervangt `dagster-code-hhs`, en de oude container is weg.
- Daarna wordt de demo-staat opnieuw gevuld volgens sectie 4.4. De bouwer meldt de aantallen rijen per HR-tabel voor en na.
- Na de merge publiceert een tag `platform-v<versie>` de images onder hun nieuwe namen.

### 8.1 Het moment

Stap A en stap B gebeuren in één onderhoudsvenster.

1. Stop `lighthouse-tick.timer`, zodat er geen nieuwe controller-runs starten.
2. Wacht tot alle lopende runs klaar zijn, of tot hun PR gemerged of geparkeerd is.
3. Doe stap A, dan stap B.
4. Zet `lighthouse-tick.timer` weer aan.

Een branch die daarna nog openstaat, wordt bijgewerkt met `git merge origin/main`. De conflicten lost de bouwer op met dezelfde naamtabel.

## 9. Aparte issues

| Issue | Inhoud | Wanneer |
|---|---|---|
| Live namen op OVHcloud (#356) | Tofu-resourcenamen, state-bucket, `pad-c/` en de state-key, de Flux-URL en `deploy/gitops/` | Op een rustig moment, met een state-migratie en een nieuwe uitrol |
| GitHub Apps en Entra-app (#357) | `srdp-hhs-agent`, `srdp-hhs-atlantis-*`, `srdp-hhs-demo-zitadel`, de namen van hun sleutelbestanden en de verwijzingen in docs en scripts | Na stap A |
| Hostnamen (#358) | `<env>.hhs.<zone>` en andere URL's met `hhs` | Samen met of na het infra-issue |
| HR-project opsplitsen (#359) | Generieke modules uit `projects/hr` naar `src/srdp/`, en de OEAPI-API uit het HR-project | Na stap B |
| Lakehouse en integratie scheiden (#360) | Kafka uit `docker-compose.platform.yml` naar `docker-compose.integration.yml`, de lakehouse start zonder Kafka | Na het HR-issue |
| Zitadel-accounts (#361) | `hhs-demo-client`, `hhs-demo-norole` en hun secrets-bestand | Veel later |

## 10. Risico's

- **Stack-eigenaar.** `beelink-up` controleert de `working_dir` van bestaande containers. Containers met het oude pad kunnen als vreemd gelden. De bouwer leest die controle eerst en kiest de volgorde die geen data raakt.
- **Zelfverwijzende tests.** Tests die bestandsnamen of reponamen vergelijken, zoals `test_hhs_registry_matches_srdp_toml` en `test_hhs_images_match_build_matrix`, moeten mee. Een test die na de rename nog groen is met een oude naam, test niets meer.
- **Gepubliceerde images.** Wie nu `ghcr.io/ceferonl/srdp-hhs-api` gebruikt, krijgt geen nieuwe versies meer onder die naam. De release-notes van de eerste `platform-v*` noemen de oude en nieuwe namen.
- **Cosign.** Handtekeningen van oude releases dragen de oude repo-identity. De verificatie-instructie in `docs/06-deployment.md` noemt beide identities.
- **Lighthouse-staat.** `~/.local/state/lighthouse/dispatch/runs/` bevat oude paden. Afgeronde runs hoeven niet mee. Een geparkeerde run moet na stap A nog terug te vinden zijn.

## 11. Aan de bouwer

- De naam van elk token dat niet in sectie 5 staat, volgens de regels van sectie 4.
- De volgorde van de stappen binnen stap A, zolang de dispatch stil is en de stack geen data verliest.
- Het script van stap B.
- Hoe de kenn-forge-clone naar de nieuwe naam verhuist.
