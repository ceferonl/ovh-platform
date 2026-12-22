# Pad A: SRDP lokaal met de HR-keten voor de HHs-demo (ontwerp)

*Ontwerp, 19 december 2026, herzien na de spec-review van dezelfde dag. Bouwt voort op de haalbaarheidsnotitie Demo-UC1-SRDP-OVH (in de ceda-plus-notities) (haalbaarheid en metingen, §6), HR-gold-model (in de ceda-plus-notities) (canoniek model) en spike-uc1 (in de ceda-plus-notities) (wegwerpcode, getest op SRDP `5512ad0`).*

## Kern

- **Doel:** een lokaal draaiende demo van het dataplatformblok van de HHs (UC1 plus het API-deel van UC2), met een fictieve HR-keten van bron tot API. Klaar op **15 januari 2027**, start 21 december 2026.
- **Wie:** Corneel alleen, met lighthouse als tweede bouwer. Hoe lighthouse werkt (CI, gates, board) legt deze spec niet vast: dat volgt uit `lighthouse init` en bekijken we daarna (§6).
- **Volgorde:** eerst lighthouse installeren, dan issues aanmaken, dan de onzekerheden invullen, dan configs en inlogs regelen en testen, en pas dan de hele keten bouwen en aansluiten (§7).
- **Scope:** de kern plus Entra ID (handmatige rollen) en quarantaine. Stretch: eventing met Kafka (UC1.8), dezelfde broker als pad D. OpenMetadata als catalogus is naar pad C verplaatst (#31).
- **Niet in pad A:** OVHcloud (pad B), hardening voor een publieke URL (pad B), het integratieplatform en UC3, CDC (gesimuleerd met `mutatiedatum`), Iceberg (DuckLake, met migratiepad), automatische omzetting van Entra-groepen naar rollen.
- **Inspanning:** ~17 pd zonder buffer. Met de 20 % buffer uit de haalbaarheidsnotitie ~20,5 pd. Beschikbaar: 13 werkdagen met kerstvakantie, 18 zonder. **Dat past niet, ook niet zonder kerstvakantie.** De review vond werk dat eerst ontbrak: het project in de compose hangen, de route van dlt naar brons, en de auth-route langs Traefik. Valt er iets af, dan in deze volgorde: stretch, monitoring, Entra (terug naar Zitadel-login).
- **Besluit 20-12:** we beginnen gewoon, zonder nu te schrappen. De echte deadline is de 24e; daar moet iets ingeleverd worden, en dan kijken we hoe ver we zijn.

## 1. Beslissingen

| # | Beslissing | Waarom |
|---|---|---|
| B1 | Kopie van SRDP onder `ceferonl`, geen GitHub-fork, bevroren op `5512ad0`; **tijdelijk publiek**, onder deze naam | Publiek, omdat GitHub-hosted runners dan gratis zijn. Geen fork, zodat de repo los staat van `srdp-hub` (geen PR-knop naar upstream, eigen issues, later privé te zetten). Geen upstream-sync tot de demo: de deadline is vroeg en SRDP is pre-1.0. PR's naar SRDP zijn nu niet nodig |
| B2 | Eigen code in `projects/hhs-hr/`, naar het voorbeeld van `projects/cbs-example`, en via een compose-override in de stack gehangen | Dat is de projectstructuur van SRDP zelf. De compose en de Dagster-workspace staan vast op `cbs-example` (`deploy/docker/docker-compose.yml:357`, `:448`; `config/dagster/workspace.yaml`); een override houdt die bestanden ongewijzigd |
| B3 | Zilver, goud en platinum als Polars-assets in Dagster met SRDP's DuckLake-IO-manager, niet dbt. Brons schrijft dlt rechtstreeks, buiten de IO-manager (B9) | Zo werkt SRDP, zo is het in de spike getest, en alleen Polars-assets krijgen lineage per kolom. De IO-manager schrijft alleen `CREATE OR REPLACE TABLE` (`src/srdp/io/ducklake.py:565`); voor append-only brons kan hij niet |
| B4 | API via `create_app(extra_routers=[router])` | Het tenantmechanisme van SRDP; getest in de spike. Geen wijziging in de SRDP-API nodig |
| B5 | API in OEAPI v6-vorm: `Person` met `affiliations=employee`, `Organisation`, plus profiel `x-ceda-hr`. Elke response valideert tegen de vastgepinde v6-schema's | OEAPI dekt persoon en organisatie, niet het dienstverband (HR-gold-model §2.3). Verplicht in `Person` zijn `personId` (een uuid), `primaryCode`, `activeEnrolment` en één van `surname`, `givenName` of `preferredName`; `email` is niet verplicht (`source/schemas/PersonId.yaml`, `PersonProperties.yaml`, tag `v6.0-rc.3`). Wat de bron mist, vullen we: `personId` is een vaste uuid per medewerker, afgeleid van het personeelsnummer; `primaryCode` is het personeelsnummer (`codeType: identifier`); `activeEnrolment` is `false` voor medewerkers *(eigen keuze na spec-review, A-f5; verplichte velden nagelopen in F3)*. `x-ceda-hr` is geldig maar niet interoperabel; dat zeggen we in de demo |
| B6 | Laagnamen van de HHs letterlijk: `bronze`, `silver`, `gold`, `platinum`, `quarantine`; tabellen `hr_<entiteit>` | HR-gold-model, advies voor de demo |
| B7 | Wijzigingen in SRDP-bestanden minimaal, elk vermeld in `DEMO-CHANGES.md` | Houdt de diff met SRDP leesbaar; wat generiek is kan later als PR naar upstream |
| B8 | References in de repo, geen globale skills | Kennis die Context7 niet heeft, staat als bestand in de repo met een pointer in `CLAUDE.md`. Skills komen pas bij herhaalde handelingen (`ceda-reflect:reflect-skills`) |
| B9 | Brons via dlt's `ducklake`-destination, met SRDP's eigen catalogusinstellingen: metadataschema `public`, dezelfde `DATA_PATH`, de schrijversrol, schema `bronze` dat alleen dlt schrijft, `write_disposition="append"`. Terugval: een `append`-modus in de IO-manager als SRDP-wijziging (upstream #80) *(keuze na spec-review, A-f3/B-f1; bevestigd door Corneel op 20-12)* | SRDP heeft geen dlt-integratie (ADR-0012:80, "None of this exists yet"). Met de standaardinstellingen schrijft dlt in een aparte catalogus die SRDP niet ziet (ADR-0012:73). De `filesystem`-destination op het datapad breekt DuckLake (ADR-0012:71). Bewezen op 2026-12-20 met de probe in `projects/hhs-hr/probes/` (dlt 1.33.0, DuckDB 2.0.0): na de eerste load 3 rijen in `ducklake.bronze`, gelezen via SRDP's `setup_ducklake()`, na de tweede incrementele load 4 (append). Postgres houdt één catalogus (alleen schema `public`), `DATA_PATH` blijft `s3://ducklake/`. dlt zet zijn eigen tabellen `_dlt_loads`, `_dlt_pipeline_state` en `_dlt_version` ook in `bronze` |
| B10 | De OEAPI-paden krijgen een eigen Traefik-router zonder `zitadel-errors` en zonder forwardAuth; de router valideert het token zelf | De API-router van SRDP zet een request zonder geldig token om in een 302 naar de inlogpagina en vervangt de body van een 403 (`config/traefik/dynamic/srdp.yml:58-63`, `:160-167`). Een OEAPI-client moet 401 en 403 met een OEAPI-foutbody krijgen *(eigen keuze na spec-review, A-f4/B-f3)* |

## 2. Repo-opzet

**Naam:** `ceferonl/srdp-hhs-demo`, tijdelijk publiek (B1). Na de demo weer privé, of archiveren.

**Aanmaken:**

1. Publieke repo `ceferonl/srdp-hhs-demo` aanmaken, leeg, niet via "Fork".
2. `srdp-hub/srdp` lokaal clonen, `main` resetten naar `5512ad0`, en die geschiedenis naar de nieuwe repo pushen.
3. Remote `upstream` = `srdp-hub/srdp`, alleen lezen: `git remote set-url --push upstream DISABLED`.
4. Tag `srdp-base-5512ad0` op de uitgangscommit, zodat `git diff srdp-base-5512ad0` altijd alle demowijzigingen toont.
5. De workflows van SRDP die publiceren of secrets van `srdp-hub` nodig hebben, uitzetten: `images.yml`, `mirror.yml`, `publish.yml`, `release.yml`, `renovate.yml`, `scans.yml` en `docs.yml` (die pushen naar `ghcr.io/srdp-hub`, vragen DHI- en Renovate-secrets, of deployen Pages). `ci.yml` blijft, tot `lighthouse init` iets anders neerzet. Uitzetten in de GitHub-instellingen, niet verwijderen: `tests/deploy/test_pinning.py:120` en `tests/deploy/test_chart.py:358` lezen `images.yml`. Actions staan uit tot dit gedaan is, zodat de eerste push niets start. In `DEMO-CHANGES.md`.

**Bovenaan de README:** "Kopie van srdp-hub/srdp @ 5512ad0, geen fork. Demo met een fictieve HR-keten. Niet onderhouden, niet voor productie."

**Licentie:** SRDP is MPL-2.0. Gewijzigde SRDP-bestanden blijven MPL-2.0, met hun kop en `LICENSE`. Nieuwe code- en configbestanden krijgen de kop `SPDX-License-Identifier: MPL-2.0` *(eigen keuze na plan-review)*. Een publieke repo is verspreiding; MPL-2.0 vraagt dan dat de broncode van gewijzigde MPL-bestanden beschikbaar is, en dat is ze in de repo zelf.

**Omdat de repo publiek is:** geen secrets in de repo (alles via GitHub Actions-secrets of een lokale `.env` die in `.gitignore` staat), geen echte persoonsgegevens (de seed is fictief), en geen stukken uit de aanbesteding (marktconsultatie, usecase-PDF's, antwoorden). Die blijven in `ceda-plus`. Een secret-scan (GitHub push protection aan) hoort bij de eerste commit.

**Nieuwe bestanden:**

```
projects/hhs-hr/
  seed/          generator voor de bron-Postgres
  src/etl/       ingest.py, silver.py, gold.py, platinum.py, quarantine.py, rules.py, definitions.py
  src/api/       oeapi.py (router)
  contracts/     ODCS-YAML per goudtabel
  Dockerfile     code-location-image, naar projects/cbs-example/Dockerfile
  api/Dockerfile API-image met de OEAPI-router, naar projects/cbs-example/api/Dockerfile
  tests/
deploy/docker/
  docker-compose.hhs.yml   override: bron-Postgres, code location hhs-hr, API-build, Postgres max_connections
config/dagster/
  workspace.hhs.yaml       workspace met de code location hhs-hr
config/traefik/dynamic/
  hhs-oeapi.yml            router voor de OEAPI-paden (B10)
docs/reference/
  oeapi-v6/      spec-YAML van open-education-api/specification, tag v6.0-rc.3, vastgepind (§4)
  oeapi-mapping.md
  hr-model.md    uit HR-gold-model, incl. HR2Day (§2.4)
  srdp.md        vastgepinde commit, uitbreidpunten, bekende valkuilen, DuckDB-versie per omgeving
docs/specs/      deze spec
e2e/
DEMO-CHANGES.md
CLAUDE.md        pointers naar docs/reference/
```

**Gewijzigde SRDP-bestanden** (elk in `DEMO-CHANGES.md`): `pyproject.toml` en `uv.lock` (een extra of dependency group met `dlt[ducklake]`), `src/srdp/io/ducklake.py` (pool-fix, §5), `Justfile` (recepten `hhs-up` en `hhs-down`, en `docker-tls`, dat de mkcert-root-CA kopieert, §5). Voor de JWT-validatie komt er een JWT-bibliotheek bij als directe dependency in `pyproject.toml` en `uv.lock`, in de extra die de API-image installeert *(eigen keuze na spec-review, r1-f2)*. De workflows (stap 5) staan uit in de instellingen; hun bestanden blijven ongewijzigd. De bron-Postgres is een eigen container in de override, los van de Postgres van het platform.

Wat `lighthouse init` daarbij neerzet (config, CI-workflows, hooks) komt erbij en staat hier niet uitgeschreven.

## 3. Datamodel

Volgt HR-gold-model (in de ceda-plus-notities); hier alleen wat de bouw stuurt.

- **Bron (Postgres):** `EMPLOYEE`, `CONTRACT`, `ORGANISATION_UNIT`, elk met `mutatiedatum` als `timestamptz`, met de bronkenmerken uit het usecase-document.
- **Brons:** bronrecords zoals geleverd, append-only, met laadtijdstip en run-id. Geschreven door dlt (B9), niet door de IO-manager.
- **Zilver:** getypeerd en geschoond, één rij per bronrecordversie. OEAPI-namen voor persoon en organisatie (kostenplaats in `otherCodes`), eigen klasse `hr_employment` voor het dienstverband.
- **Goud:** HR Employee, HR Contract, HR Organisation met HORA-termen. Historie als SCD2 (`valid_from`, `valid_to`). Afleidingen die de bron niet heeft: leidinggevende via de afdeling, status uit de contracten, kostenplaats met terugval op de afdeling. Velden `employer_id` en `fte_total` zijn er, ook al zijn ze triviaal. `hr_employee` krijgt een `modified_at` op persoonsniveau: het maximum over de eigen versie en die van zijn contracten, in UTC. Eén ODCS-contract per tabel.
- **Platinum:** `fte_per_ou` en actieve medewerkers op een peildatum.
- **Actief-regel:** één functie in `etl/rules.py`, met de peildatum als parameter en de einddatum inclusief (`>=`). Goud (status) en platinum roepen allebei die functie aan *(eigen keuze na spec-review, B-f12)*.
- **Herberekening:** zilver, goud en platinum worden bij elke run volledig opnieuw berekend uit alle versies in brons. SCD2 volgt uit de versies; geen asset leest zijn eigen eerdere output. Bij 2.000 medewerkers is dat goedkoop.
- **Validatie per laatste versie:** zilver valideert elke bronversie, maar alleen de **laatste versie per bedrijfssleutel** bepaalt of een record nu afgekeurd is. Een eerdere foute versie blijft in brons staan (audit), maar telt niet meer zodra er een nieuwere, geldige versie is. Goud bouwt SCD2 alleen uit geldige versies.
- **Quarantaine:** `quarantine.hr_<entiteit>`, met de afgekeurde rij, de regel die faalde en de run-id: de sleutels waarvan de laatste versie afgekeurd is. Ook die tabel wordt elke run opnieuw berekend: hij toont wat nu afgekeurd is *(eigen keuze na spec-review, r2-f1)*.

**Demomutatie:** één FTE-wijziging op één contract. Na de volgende run staan in goud de oude en de nieuwe versie, en verandert `fte_per_ou`.

## 4. Componenten

| Unit | Doet | Interface | Hangt af van |
|---|---|---|---|
| `seed/` | Vult de bron-Postgres. Vaste seed, dus reproduceerbaar. Commando's: `seed reset` (bron leeg, de schema's `bronze` t/m `quarantine` weg, dlt-staat weg), `seed init <n>`, `seed mutate-fte`, `seed inject-bad`, `seed fix-bad` (herstelt de foute rij in de bron). De drie laatste zetten `mutatiedatum = now()` op de rij die ze wijzigen, zodat dlt hem altijd oppikt | CLI | bron-Postgres |
| `etl/ingest.py` | dlt, incrementeel op `mutatiedatum`, append naar `bronze` (B9). dlt's `table_name` is `hr_<entiteit>` en de asset key is `["bronze", "hr_<entiteit>"]`: de IO-manager leidt de tabel af uit de asset key (`src/srdp/io/ducklake.py:489-509`), dus zilver leest zo `ducklake.bronze.hr_<entiteit>` en de lineage-bridge ziet dezelfde tabel *(r2-f2)* | Dagster-asset per brontabel, samen één `multi_asset` met één dlt-load, omdat de drie tabellen de staat van één pipeline delen | seed |
| `etl/silver.py` | Typeren, schonen, valideren; splitst in geldig en afgekeurd | Dagster-assets | brons |
| `etl/quarantine.py` | Schrijft afgekeurde rijen weg; asset check met severity `WARN`. Herstel gebeurt in de bron en komt via de gewone run binnen; er is geen aparte replay-job *(eigen keuze na spec-review, B-f8)* | Dagster-assets en -check | silver |
| `etl/gold.py` | SCD2 en afleidingen | Dagster-assets | zilver |
| `etl/platinum.py` | Rapporttabellen | Dagster-assets | goud |
| `api/oeapi.py` | `GET /persons?affiliations=employee` (met `changed_since` en paginering, zie *OEAPI-namen* hieronder), `GET /persons/{id}`, `GET /organisations`, `GET /organisations/{id}`. `x-ceda-hr` met `fte` (som van de actieve contracten) en `contracts[]` (per actief contract `fte`, `costCentre`, `contractType`); nul actieve contracten geeft `fte: 0` en een lege lijst. Elke handler gebruikt `with get_connection() as cur:` (upstream #203). Leest met de lezerssleutel, `READ_ONLY` | HTTP, OpenAPI | goud, Zitadel |
| JWT-validatie | In de router: handtekening, issuer, audience en verloop, sleutels met een JWKS-client op `https://auth.<domein>/oauth/v2/keys`, binnen het Docker-netwerk `app` via de Traefik-alias `auth.<domein>`, met TLS geverifieerd tegen de mkcert-root-CA en zonder discovery-call (de issuer staat vast in de instellingen en wordt in het token gecontroleerd); het certificaat heet `selfsigned.crt` maar is door de mkcert-CA getekend (`just docker-tls`); fail closed. Van de eisen van upstream #55 gelden handtekening, issuer, audience, verloop en fail closed; de OIDC-discovery die #55 noemt, vervalt hier *(eigen keuze na spec-review, r1-f4)*. Audience is het project-id van `srdp` (scope `urn:zitadel:iam:org:project:id:{projectid}:aud`). Rol uit de claim `urn:zitadel:iam:org:project:{projectid}:roles` (scope `urn:zitadel:iam:org:projects:roles`, volgens de Zitadel-docs), rolsleutel `hr-reader` in project `srdp` | code in `api/` | Zitadel |
| Zitadel | De API-app krijgt `accessTokenRoleAssertion` en project role assertion aan; SRDP's `_ensure_app` zet die niet (`src/srdp/setup/local_secrets.py:351-366`). Met de hand in de console, beschreven in `docs/`; `_sync_app_config` laat handmatige instellingen staan | configuratie | — |
| Entra ID | Zitadel met Entra als upstream-IdP (`POST /management/v1/idps/azure`); rollen met de hand toegekend in Zitadel | configuratie, gedocumenteerd in `docs/` | test-tenant |
| `e2e/` | Het demoscript: de stappen uit §6 | script | alles |

**OEAPI-namen (tag `v6.0-rc.3`):** paginering met `pageNumber` (vanaf 1) en `pageSize` (10, 20, 50, 100 of 250; standaard 10); de lijstresponse draagt `pageSize`, `pageNumber`, `hasPreviousPage`, `hasNextPage` en `items` (`source/parameters/pageNumber.yaml`, `pageSize.yaml`, `source/schemas/Pagination.yaml`). Het filter heet `affiliations`, met de waarde `employee` (`source/paths/PersonCollection.yaml`, `source/enumerations/personAffiliation.yaml`). Een filter "gewijzigd sinds" heeft v6 niet: `changed_since` blijft een eigen parameter, inclusief, op `modified_at` van de persoon, en is dus niet interoperabel. Het generieke `filter_query[<veld>][gt_date]` (`source/parameters/filterQuery.yaml`) vervangt hem niet: het is optioneel, strikt groter-dan, en `Person` heeft geen wijzigingsveld. Media type van de succesvolle responses: `application/vnd.oeapi+json`. Een fout heeft `application/problem+json` met een `Problem`-body; een ongeldige parameter, zoals `pageSize=7`, geeft 400, niet de 422 van FastAPI *(eigen keuze na spec-review, r1-f5)*.

**Waarom `v6.0-rc.3` en niet `v6.0`:** `v6.0-rc.3` is de nieuwste v6-release (30 september 2026). De tag `v6.0` bestaat ook, maar is een oudere momentopname (7 januari 2026, vóór `v6.0-rc1`) zonder release: nog `application/json`, en een typfout in de verplichte velden van `Person` (`givenname`). De namen hierboven zijn in beide tags gelijk.

**Lineage:** de OpenLineage-bridge van SRDP, met de run-status-sensor zoals in `cbs-example`, naar de Marquez die de compose meelevert (`deploy/docker/docker-compose.yml:526`, `:550`). Kolomlineage op de assets met één upstream (`column_lineage_metadata` neemt één `upstream_asset_key`); voor goud, dat twee of drie upstreams joint, alleen lineage per asset.

**Opslag:** S3 met Garage (`COMPOSE_PROFILES=s3`), zoals in de metingen; niet de lokale standaard.

## 5. Foutafhandeling en bekende valkuilen

- **Ongeldige bronrijen** stoppen de keten niet: ze gaan naar `quarantine`, de asset check meldt `WARN`, en goud bevat alleen geldige rijen.
- **Mislukte ingestie:** dlt houdt de incrementele staat bij; een herhaalde run laadt dezelfde rijen niet dubbel. `mutatiedatum` is een timestamp en `mutate-fte` zet `now()`, zodat een mutatie altijd na de laatste cursorwaarde valt.
- **API:** 400 bij een ongeldige parameter; 404 bij een onbekend id; 401 zonder of met een ongeldig token; 403 zonder de juiste rol; 503 als de JWKS-bron onbereikbaar is of TLS faalt, zodat een geldig token tijdens een herstart van Zitadel niet als ongeldig leest *(eigen keuze na spec-review, r1-f3)*. Foutbody in OEAPI-vorm (`application/problem+json`). Dat kan alleen via de eigen Traefik-router (B10).
- **Pool-fix (verplicht):** `SET pg_pool_max_connections = 64` vóór de ATTACH. Zonder die fix zakt de API in vanaf ~16 gelijktijdige aanroepen (gemeten, demonotitie §6). Staat in `DEMO-CHANGES.md` als SRDP-wijziging. **Let op:** in de spike had de catalogus een eigen Postgres. In de compose deelt één Postgres de catalogus met Zitadel, Dagster en Marquez, met de standaard `max_connections = 100` (upstream #204). Daarom zet de override `max_connections = 200`.
- **Wachtwoord in de ATTACH-string:** op `5512ad0` staat het Postgres-wachtwoord van de catalogus in de `ATTACH`, en DuckDB toont het in `duckdb_databases()` en in catalogusfouten. Geen exceptiontekst in een API-response. Is upstream PR #208 vóór F5 gemerged, dan cherry-picken we `8f928a0`.
- **LazyFrame-crash:** een LazyFrame teruggeven dat is afgeleid van een input van de IO-manager crasht ("connection is busy with another call"); gezien met DuckDB 2.0.1 in de spike, de kopie pint 2.0.0 (`uv.lock`). Altijd eerst `.collect()` op inputs. Staat in `docs/reference/srdp.md`.
- **Bouwen uit broncode** vraagt `docker login dhi.io`: elk Dockerfile begint met `FROM dhi.io/python` (`CHANGELOG.md:51`).
- **JWKS over TLS:** de API haalt de sleutels op `https://auth.<domein>/oauth/v2/keys`, via de Traefik-alias in het netwerk `app`, en verifieert TLS tegen de mkcert-root-CA. `just docker-tls` kopieert die CA naar `deploy/docker/certs/mkcert-root-ca.pem`, en Compose mount hem read-only in de API.
  Het certificaat heet `selfsigned.crt` maar is door de mkcert-CA getekend, dus verificatie werkt zonder `insecure`.
  Het interne adres van Zitadel is geen alternatief: Zitadel serveert ook intern alleen TLS met hetzelfde certificaat (`ZITADEL_TLS_ENABLED`), `zitadel` staat niet in de SAN's, en Zitadel kiest de instance op de Host-header.
  Een intern adres zou dus alleen werken met TLS-verificatie uit, en dat is zwakker *(planreview #26, r1-f4)*.
- **Catalogusroutes:** dezelfde API-image serveert ook de `/catalog`-routes van SRDP, achter forwardAuth zonder rolcheck. Een ingelogde gebruiker zonder `hr-reader` ziet daar de goud-tabellen van HR. De demo accepteert dat met synthetische data; de rolcheck geldt alleen voor de OEAPI-paden *(eigen keuze na spec-review, r1-f6)*.
- **Entra:** de groups-claim moet in de app-registratie aan. In de demo kennen we rollen met de hand toe, dus dit raakt alleen een latere automatische omzetting.

## 6. Testen

Deze spec schrijft geen testopzet voor. Eerst `lighthouse init` draaien en bekijken wat dat aan CI en gates neerzet; daarna beslissen we wat erbij moet, als issue. Wel vast staat wat de demo moet laten zien. Dat is de acceptatie, en het demoscript (pakket 14) loopt het na:

0. `seed reset`, zodat elke doorloop van dezelfde staat begint.
1. `seed init` → materialize → de API geeft medewerkers en organisaties in OEAPI-vorm, en elke response valideert tegen de v6-schema's.
2. `seed mutate-fte` → materialize → goud heeft de oude en de nieuwe versie, `changed_since` (vlak vóór de mutatie) geeft precies die persoon, `fte_per_ou` verandert.
3. `seed inject-bad` → materialize → de rij staat in quarantaine en niet in goud; de asset check meldt `WARN`.
4. `seed fix-bad` → materialize → de rij staat in goud en niet meer in quarantaine.
5. Zonder token 401, met een token zonder de rol 403, beide met een OEAPI-foutbody; met Entra-login en rol 200.

## 7. Volgorde en werkpakketten

Vijf fasen, in deze volgorde. Een fase begint pas als de vorige klaar is; binnen fase 5 volgen de pakketten hun afhankelijkheden.

| Fase | Wat | Klaar als |
|---|---|---|
| F1 | Repo aanmaken (§2, met de workflows uit), `lighthouse init` draaien en bekijken wat het neerzet | lighthouse draait op de repo, CI is groen; wat het aan CI en gates geeft is bekeken |
| F2 | Issues aanmaken: één per werkpakket hieronder, plus één per open punt uit §9 | elk pakket en elk open punt heeft een issue |
| F3 | Onzekerheden invullen die geen draaiende stack vragen: dlt's `ducklake`-destination op SRDP's catalogus met DuckDB 2.0.0 (B9), de tag v6.0 en de parameters van OEAPI, de beschikbaarheid van een Entra-test-tenant | die punten in §9 hebben een uitkomst in de spec |
| F4 | Configs en inlogs regelen en testen (§8): GitHub-repo en secrets, `docker login dhi.io`, Entra-test-tenant met app-registratie, Zitadel met role assertion, Garage-sleutels, Docker-geheugen. Elk met een rooktest: de volledige compose start met de override, inloggen via Entra lukt, het token draagt de rolclaim, de run-status-sensor draait via de daemon | elke inlog en elke dienst is één keer met de hand bewezen; de punten in §9 die de stack nodig hebben, hebben een uitkomst |
| F5 | De keten bouwen en aansluiten: pakketten 2 t/m 14 | het demoscript (§6) loopt twee keer door |

| # | Pakket | pd | Hangt af van |
|---|---|---:|---|
| 1 | Repo-opzet (§2) met workflows uit, `lighthouse init`, compose-override met code location en API-build, workspace, Dockerfiles, dlt-afhankelijkheid, SRDP-compose lokaal draaiend, `CLAUDE.md` (F1 en F4) | 2 | — |
| 2 | References: OEAPI v6-YAML en mapping, `hr-model.md`, `srdp.md` | 0,5 | 1 |
| 3 | Seed-generator, met `reset` en `fix-bad` | 1 | 1 |
| 4 | Ingestie met dlt, incrementeel, append naar brons (B9) | 2 | 3 |
| 5 | Zilver en validatie | 1 | 4 |
| 6 | Quarantaine | 1,5 | 5 |
| 7 | Goud met SCD2, `modified_at` op persoonsniveau en ODCS | 1,5 | 5 |
| 8 | Platinum | 0,5 | 7 |
| 9 | Orchestration: schedule en run-status-sensor | 0,5 | 4–8 |
| 10 | Lineage naar Marquez | 0,5 | 9 |
| 11 | OEAPI-router, JWT-validatie, eigen Traefik-router (B10), pool-fix | 2,5 | 2, 7 |
| 12 | Monitoring: freshness checks op goud en platinum, en zichtbare run-fouten in Dagster (UC1.12) | 0,5 | 9 |
| 13 | Entra ID als upstream van Zitadel, handmatige rollen | 1 | 1, test-tenant |
| 14 | Demoscript, twee doorlopen | 2 | alles |
| | **Totaal** | **17** | |
| S1 | Stretch: eventing met Kafka (UC1.8) | 2,5 | 7 |
| S2 | Verplaatst naar pad C (#31): OpenMetadata-server via REST en OpenLineage (getest in de spike; ~2,8 GB geheugen) | — | — |

Pakket 2 hoort vóór 11, zodat de OEAPI-YAML en de mapping er zijn voordat de router gebouwd wordt.

## 8. Wat er vooraf moet zijn

**Pad A:**

- [ ] Rechten om in `ceferonl` een publieke repo aan te maken, en lighthouse met schrijfrechten op die repo.
- [ ] Lighthouse geïnstalleerd en `lighthouse init` gedraaid (F1).
- [ ] Een account op `dhi.io` (Docker Hardened Images), lokaal ingelogd en als Actions-secret als CI images bouwt.
- [ ] Een test-tenant voor Entra ID met een app-registratie (pakket 13). Niet gecontroleerd: of de Microsoft 365-dev-sandbox beschikbaar is. Alternatief: een eigen Entra ID-tenant via een Azure-account.
- [ ] Docker met genoeg geheugen voor de SRDP-compose met Marquez en Garage.
- [ ] Lokale tools: uv en Docker zijn er. Context7 dekt de docs van dlt, Dagster, Polars en DuckLake.

**Pad B (later, niet in deze spec):** een OVHcloud-account met een Public Cloud-project, `tofu`, API-credentials met een IAM-policy op één project, een bucket voor de state, een budgetalert, en de OVHcloud-MCP (`https://mcp.eu.ovhcloud.com/mcp`, OAuth2 op OVH IAM) om te kijken en te debuggen. De infra zelf gaat via OpenTofu.

## 9. Risico's en open punten

- **De volledige SRDP-compose is niet lokaal getest.** De spike draaide zonder Zitadel, Traefik en de Dagster-daemon. F4 moet dat als eerste aantonen; mislukt het, dan schuift alles.
- **Getest op 2026-12-21 (F4, #14):** de rolclaim in het access token. Met de scope `urn:zitadel:iam:org:projects:roles` plus de audience-scope van het project draagt het token `urn:zitadel:iam:org:project:{projectid}:roles`, voor een service account op tokentype JWT en voor een gebruiker via oauth2-proxy. De stappen staan in `docs/reference/zitadel-entra.md`.
- **Getest op 2026-12-22 (P9, #24):** de run-status-sensor via de daemon. Op de Compose-stack van de Beelink (rootless Podman, upgrade van een draaiende stack, Dagster 1.13.20) startte de SchedulerDaemon run `32ad72a8-6b99-4c36-89b3-c777f6bb0330` voor `hhs_hr_chain_schedule`. De run eindigde in SUCCESS en de SensorDaemon meldde dat `hhs_hr_run_success_sensor` op die run reageerde. `just hhs-check-orchestration` eindigde met exit 0 en meldde 1 SUCCESS-tick.
- **Getest op 2026-12-22 (P10, #25):** de lineage van `hhs-hr` naar Marquez. Op de Compose-stack van de Beelink (rootless Podman, upgrade van een draaiende stack, Marquez 0.51.1) eindigde de handmatig gestarte run `7ce2e200-636b-4aa8-a4f7-c1b7bdab92d6` van `hhs_hr_chain_job` in SUCCESS. `just hhs-check-lineage` eindigde met exit 0 en meldde `jobs found: 16 of 16` en `datasets found: 16 of 16`. De kolomlineage van `ducklake.silver.hr_person` in Marquez noemt `ducklake.bronze.hr_employee`.
- **Getest op 2026-12-22 (P12, #27):** de freshness checks en de run-failure-sensor via de daemon. Op de Compose-stack van de Beelink (rootless Podman, upgrade met de bestaande volumes, Dagster 1.13.20) startte de SchedulerDaemon run `3da04b89-80ba-4afd-9e23-c9778d902b51` voor `hhs_hr_chain_schedule`, en die run eindigde in SUCCESS. Na de deploy startte `hhs_hr_freshness_sensor` run `553a16a0-99b2-4070-ae7a-f625acaa20ff` om de freshness checks te evalueren. `just beelink-run hhs-check-orchestration` eindigde met exit 0 en meldde tick-ids voor `hhs_hr_run_success_sensor`, `hhs_hr_freshness_sensor` en `hhs_hr_run_failure_sensor`, zonder regel `MISSING:`. Een rode check na 30 minuten zonder update is niet op de stack getest, want daarvoor moet de schedule stil; `test_stale_table_fails_red` bewijst dat gedrag. Een mislukte run is niet op de stack getest; `test_failure_sensor_logs_failed_run` bewijst de foutregel.
- **De schatting past niet** (zie Kern). Met 13 werkdagen past alleen de kern zonder Entra en monitoring als er niets tegenvalt.
- **Testopzet nog open:** wat `lighthouse init` aan CI en gates neerzet, weten we pas na F1. Is dat te weinig voor deze keten, dan komt er werk bij dat nog niet in de schatting zit.
- **Publieke repo:** concurrenten in de aanbesteding kunnen meekijken, ook naar de naam `hhs`. Bewust geaccepteerd (B1).

## 10. Wat SRDP-branches en -forks al hebben

*Bekeken op 19 december 2026: alle branches van `srdp-hub/srdp` en van de drie forks (`tieskeklump`, `corvanessen-timformatie`, `AE-EVKA`), plus de open issues en PR's. Vergeleken met `5512ad0`, dat gelijk is aan `main` van vandaag.*

**Niemand heeft iets voor HR, OEAPI, quarantaine of Entra gebouwd.** De forks zijn de werkkopieën van SRDP-bijdragers; hun werk gaat als PR naar upstream. Wat ze vóór hebben op `5512ad0` is CI, images, documentatie en een portaalpagina. Vijf open punten upstream raken deze spec; ze staan hierboven verwerkt:

| Bron | Wat | Waar verwerkt |
|---|---|---|
| Issue #80 | De IO-manager kent alleen `CREATE OR REPLACE TABLE`; `append` en `merge` uit ADR-0004 bestaan nog niet. De haalbaarheidsnotitie (UC1.2, "de IO-manager kent `replace`, `append` en `merge`") klopt hier niet | B3, B9, §3 |
| Issue #204 | Upstream wil de catalogusverbindingen van een lezer begrenzen (`pg_pool_max_connections = 8`, `acquire_mode = 'wait'`) omdat één Postgres alles bedient; "this is not measured yet". Onze meting is precies wat dat issue vraagt | §5 pool-fix |
| Issue #203 | Een tenant-router die `get_connection()` zonder `with` aanroept, lekt per request een DuckDB-verbinding | §4 `api/oeapi.py` |
| PR #208 | Het catalogus-wachtwoord staat in de `ATTACH`-string en lekt in foutmeldingen; de PR zet het in een DuckDB-secret | §5 |
| Issue #55 | `srdp.auth` (gedeelde tokenvalidatie) bestaat nog niet; de eisen nemen we over in onze eigen validatie | §4 JWT-validatie |

**Nog geen contact met SRDP.** Wat upstream kan (de poolmeting voor #204, de route naar brons voor #80 en ADR-0012, de cherry-pick van PR #208), wordt eerst een issue in `ceferonl/srdp-hhs-demo` (label upstream-kandidaat). Of en wanneer het naar `srdp-hub/srdp` gaat, besluiten we later.

**Kleiner, niet nodig voor pad A:** de branches `docs/docker-desktop-local-setup` en `docs/macos-gotchas` (juni, niet gemerged; de mDNSResponder-tip voor `/etc/hosts` is bruikbaar als de compose op hostnamen draait), PR #143 (portaalpagina, stretch), PR #205, #206 en #210 en `fix/134-emudhra-ca` (CI en images), en de branch `DEMO` (juli, 286 commits achter, achterhaald).

## Open voor het plan

- Hoe de compose-override en `workspace.hhs.yaml` precies samengaan met `just docker-up` (een eigen `just`-recept of `COMPOSE_FILE`).
- Of SRDP's deploy-tests (`tests/deploy/test_chart.py`) op de override reageren; zo ja, die test overslaan of de override erin opnemen.
- `docs/reference/srdp.md` (*JWKS over TLS*) schrijft nog het interne adres van Zitadel voor; pakket 11 zet die tekst om naar `auth.<domein>` met de mkcert-CA, zoals §5 *(spec-review #26, r1-f1)*.
