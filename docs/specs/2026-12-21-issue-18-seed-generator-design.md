# Seed-generator voor de bron-Postgres (P3, #18)

Datum: 21 december 2026.
Issue: #18.
Hoort bij: [pad A](2026-12-19-pad-a-srdp-hhs-hr-design.md), §3 Datamodel, §4 Componenten (`seed/`) en §6 Demo.
Blocker: #13 (O4).
Het plan begint pas als #13 gemerged is, of als deze branch erop gestapeld wordt.

## 1. Doel

De generator vult de bron-Postgres van de demo met fictieve HR-data.
Dezelfde seed geeft altijd dezelfde rijen.
Vijf commando's brengen de bron in de toestanden die het demoscript nodig heeft: `reset`, `init`, `mutate-fte`, `inject-bad` en `fix-bad`.

Acceptatiecriterium van #18: elk commando werkt op de bron-Postgres, en `init` met dezelfde seed geeft dezelfde rijen.

## 2. Beslissingen

| # | Beslissing | Waarom |
|---|---|---|
| S1 | `init` levert alleen geldige rijen. `inject-bad` voegt de drie foute contracten toe, `fix-bad` herstelt ze. | De demo laat zo de overgang van schoon naar quarantaine en terug zien (pad A §6, stap 3 en 4). |
| S2 | `seed` draait in de container `dagster-code-hhs`, via `just hhs-seed <cmd>`. | Die container heeft de writer-env van DuckLake al en bereikt `hr-source:5432` direct. Er komt geen nieuw secret bij en er staan geen credentials op de host. |
| S3 | De code staat in `projects/hhs-hr/src/seed/`, als package `seed`. Pad A §2 noemt `projects/hhs-hr/seed/`. | Het runtime-image van #13 kopieert alleen `projects/hhs-hr/src` en zet `PYTHONPATH=/app/projects/hhs-hr/src` (`projects/hhs-hr/Dockerfile` op de branch van #13). Zo werkt `python -m seed` zonder wijziging aan de Dockerfile. |
| S4 | Faker (`nl_NL`) maakt de namen, met de vaste seed `20270118`. | Dit volgt het HR-gold-model (ceda-plus, §6). Een vaste namenlijst in de repo kost honderden regels data. |
| S5 | `init` heeft geen argument `<n>`. Pad A §4 noemt `seed init <n>`. | De vaste punten van §4 hieronder gelden alleen bij 200 medewerkers. Een grotere set wordt een eigen issue als hij nodig is. |
| S6 | `fix-bad` maakt de drie contracten geldig en actief. | De fte in platinum stijgt daardoor met een vast bedrag. Het aantal medewerkers blijft gelijk, omdat het extra contracten van actieve medewerkers zijn. |
| S7 | De bron heeft primaire sleutels en geen foreign keys. | De controle op verwijzingen hoort bij zilver (P5). `inject-bad` moet een onbekende kostenplaats kunnen schrijven. |

## 3. Brontabellen

De tabellen en kolommen volgen het HR-gold-model (ceda-plus, §4.1 tot en met §4.3).
De bronnamen zijn Nederlands, omdat de bron een HR2Day-achtig systeem nabootst.
Zilver vertaalt ze naar OEAPI- en HORA-namen.

| Tabel | Kolom | Type | Sleutel |
|---|---|---|---|
| `organisation_unit` | `org_unit_id` | `text` | PK |
| | `naam` | `text` | |
| | `afkorting` | `text` | |
| | `parent_id` | `text` | |
| | `type` | `text` (`root`, `faculty`, `department`) | |
| | `kostenplaats` | `text` | |
| | `leidinggevende_id` | `text` | |
| | `mutatiedatum` | `timestamptz` | |
| `employee` | `employee_id` | `text` | PK |
| | `voornaam` | `text` | |
| | `tussenvoegsel` | `text` | |
| | `achternaam` | `text` | |
| | `status` | `text` (`A`, `U`, `T`) | |
| | `mutatiedatum` | `timestamptz` | |
| `contract` | `contract_id` | `text` | PK |
| | `employee_id` | `text` | |
| | `org_unit_id` | `text` | |
| | `kostenplaats` | `text` | |
| | `contracttype` | `text` (`V`, `T`, `vast`, `tijdelijk`) | |
| | `fte` | `numeric(5,4)` | |
| | `startdatum` | `date` | |
| | `einddatum` | `date` | |
| | `mutatiedatum` | `timestamptz` | |

`contract.fte` mag leeg zijn, zodat `inject-bad` een ontbrekend verplicht veld kan schrijven.
Alle andere kolommen behalve `tussenvoegsel`, `parent_id`, `afkorting` en `einddatum` zijn `NOT NULL`.

## 4. Data

De verdelingen komen uit het HR-gold-model (ceda-plus, §6.1 tot en met §6.3).
Eén constante `REFERENCE_DATE = 2027-01-04` stuurt alle datumregels.
De generator gebruikt geen klok: ook `mutatiedatum` volgt uit de seed.

De tests leggen deze vaste punten vast.

- `organisation_unit` heeft 21 rijen: 1 `root` (`DH`), 5 `faculty` en 15 `department`. Elke eenheid heeft een unieke kostenplaats van vier cijfers en een leidinggevende uit `employee`.
- `employee` heeft 200 rijen, `100001` tot en met `100200`: 186 met status `A`, 9 met `U` en 5 met `T`.
- 8 medewerkers hebben een vuile naam, met extra spaties of in hoofdletters.
- `contract` heeft 212 rijen. 188 medewerkers hebben één contract, 6 hebben twee tegelijk lopende contracten in twee afdelingen van dezelfde faculteit, en 6 hebben eerst een tijdelijk en daarna een vast contract.
- Contracten verwijzen alleen naar afdelingen (`type = 'department'`).
- Ongeveer 70 % heeft `contracttype` `V` en 30 % `T`. Bij 5 rijen staat `vast` of `tijdelijk` voluit. Elk `T`-contract heeft een einddatum.
- Op `REFERENCE_DATE` zijn er 186 actieve medewerkers, met de actief-regel van pad A §3 (einddatum inclusief, `fte > 0`).
- 2 tijdelijke contracten eindigen precies op `REFERENCE_DATE`.
- `100042-1` is een vast contract van 0,6 fte in `TEC-ICT`.
- Elke `mutatiedatum` ligt tussen 2025-01-01 en 2026-11-30 UTC. Zo valt elke `now()` tijdens de demo na de cursor van dlt.

### 4.1 De drie foute contracten

Het zijn extra contracten van bestaande actieve medewerkers.
Elk schendt één harde regel van het HR-gold-model (ceda-plus, §5).

| `contract_id` | Fout bij `inject-bad` | Herstel bij `fix-bad` |
|---|---|---|
| `100017-9` | `fte` is leeg | `fte = 0.4` |
| `100063-9` | `startdatum` 2026-09-01, `einddatum` 2026-03-01 | `einddatum` 2027-08-31 |
| `100121-9` | `kostenplaats = '9999'` | de kostenplaats van de eigen afdeling |

De overige velden van de drie rijen liggen vast in `bad_rows.py`.

## 5. Commando's

Elk commando controleert eerst de toestand van de bron en schrijft pas daarna.
Bij een fout logt het een melding en eindigt het met exitcode 1.
Elk commando dat een bronrij wijzigt of toevoegt, zet `mutatiedatum = now()` op die rij.

| Commando | Doet | Faalt als |
|---|---|---|
| `reset` | Wist de lokale dlt-pipelinemap, dropt de schema's `bronze`, `silver`, `gold`, `platinum` en `quarantine` in DuckLake, en dropt de drie brontabellen. | Nooit door de toestand: op een lege stand doet het niets. |
| `init` | Maakt de drie tabellen aan en laadt 21, 200 en 212 rijen in één transactie. | Er staan al rijen in een brontabel. De melding zegt `run reset first`. |
| `mutate-fte` | Zet `fte = 1.0` op `100042-1`. | `100042-1` bestaat niet of heeft geen fte 0,6. |
| `inject-bad` | Voegt de drie foute contracten van §4.1 toe. | Een van de drie bestaat al. |
| `fix-bad` | Zet de herstelwaarden van §4.1. | Een van de drie bestaat niet of is al hersteld. |

De volgorde in `reset` (eerst de lakehouse-kant, dan de bron) zorgt dat een halve reset nooit een lege bron naast een gevulde brons laat staan.
Een tweede `reset` slaagt altijd.

### 5.1 dlt-staat

De pipelinenaam is de constante `HR_PIPELINE_NAME = "hhs_hr_ingest"` in `seed`.
Ingestie (#19) importeert die constante, zodat `reset` en ingestie dezelfde naam gebruiken.
De staat in de bestemming (`bronze._dlt_*`, zie pad A §2) verdwijnt met het schema `bronze`.
`reset` wist ook de lokale werkmap van de pipeline in de container.
Het plan zoekt de juiste dlt-aanroep op in de documentatie van dlt.

## 6. Modules

| Module | Taak | I/O |
|---|---|---|
| `seed/generate.py` | Pure functies van seed naar Polars-frames voor de drie tabellen | geen |
| `seed/bad_rows.py` | De drie foute contracten en hun herstelwaarden als constanten | geen |
| `seed/source.py` | DDL, laden, controleren en wijzigen in de bron-Postgres, met geparametriseerde SQL | Postgres |
| `seed/lakehouse.py` | Dropt de vijf DuckLake-schema's en wist de dlt-werkmap | DuckLake |
| `seed/settings.py` | `SourceSettings(BaseSettings)` met `env_prefix="HR_SOURCE_"`, `dsn: Secret[str]` en `hide_input_in_errors=True` | env |
| `seed/__main__.py` | CLI met `argparse`, logging via `logging` | stdout |

`lakehouse.py` gebruikt de bestaande `DuckLakeSettings` (`src/srdp/io/ducklake.py:36`) en de writer-attach `attach_catalog` (`src/srdp/io/ducklake.py:335`).
Een schemanaam in SQL komt alleen uit de vaste lijst van vijf namen.
Voor Postgres gebruikt de code `psycopg2-binary`, dat al gelockt is in de extra `ducklake` (`pyproject.toml:31`).

## 7. Tests

De tests staan onder `tests/projects/hhs_hr/seed/` en spiegelen de bronboom.

- `test_generate.py` draait offline. Twee aanroepen met dezelfde seed geven gelijke frames. De vaste punten van §4 hebben elk een test.
- `test_source.py` gebruikt de wegwerp-Postgres van `tests/conftest.py:49` (fixture `postgres`). Elk commando krijgt een test voor de gewone weg en een voor zijn foutmelding. Eén test doet `init`, `reset` en weer `init`, en vergelijkt de rijen.
- `test_lakehouse.py` maakt een DuckLake met de catalogus op dezelfde wegwerp-Postgres en lokale datafiles, maakt de vijf schema's aan en controleert dat `reset` ze dropt. Een tweede `reset` slaagt ook.

De Docker-tests skippen zonder Docker, zoals de bestaande tests in `tests/conftest.py`.
De CI-runner `ubuntu-24.04` heeft Docker, dus daar draaien ze wel.

Het bewijs in de echte stack staat in de PR: `just hhs-up`, daarna elk `just hhs-seed`-commando, met target en versie.

## 8. Wijzigingen aan SRDP-bestanden

Elke wijziging krijgt een regel in `DEMO-CHANGES.md`.

| Bestand | Wijziging | Waarom |
|---|---|---|
| `pyproject.toml` | `faker` in de extra `hhs` | S4 |
| `pyproject.toml:129` | `seed` in `known-first-party` | ruff sorteert de imports dan goed |
| `pyproject.toml:197` | `pythonpath = ["projects/hhs-hr/src"]` in `[tool.pytest.ini_options]` | de tests importeren `seed` |
| `uv.lock` | Faker | volgt uit `pyproject.toml` |
| `.github/workflows/ci.yml:81` | `--extra hhs` in de `uv sync` van de job `test` | Zonder Faker zouden de tests stil overslaan, en dat telt als een gemiste meting. |
| `Justfile` | recept `hhs-seed *args`, dat `{{hhs_compose}} exec dagster-code-hhs python -m seed {{args}}` draait | S2. Het bouwt op de variabele `hhs_compose` van #13. |

## 9. Buiten deze spec

- Ingestie, zilver, quarantaine en de validatieregels zelf (#19 en verder). De seed levert alleen bronrijen.
- De compose-override, de Dockerfiles en `HR_SOURCE_DSN` (#13).
- Een grotere dataset met een instelbaar aantal medewerkers (S5).
