# Demoscript in `e2e/`, twee doorlopen (P14, #29)

Datum: 22 december 2026.
Issue: #29.
Hoort bij: [pad A](2026-12-19-pad-a-srdp-hhs-hr-design.md), §4 Componenten (`e2e/`), §5 Foutafhandeling en §6 Testen.
Blockers: #64 (service accounts en rol `hr-reader`), #25 (lineage), #26 (OEAPI-router) en #27 (freshness checks).
Die vier issues zijn gebouwd en gesloten, net als #72 (gedeelde Beelink-stack) en #39 (contracttests).
§10 noemt wat deze spec van hun resultaat gebruikt, met de plek in de code.

## 1. Doel

Het demoscript loopt stap 0 tot en met 5 van pad A §6 na op een draaiende Compose-stack.
Het doet dat twee keer na elkaar, zonder handmatige stap.
Een groene uitkomst is de acceptatie van pad A, met uitzondering van de Entra-login.
Die login test #28 met de hand, en de uitvoer van het script zegt dat.

Het script wist de demodata van de stack, want elke doorloop begint met `seed reset`.
Na afloop staat de stack in de toestand van na stap 4.

## 2. Vaste besluiten

De maintainer heeft deze punten op 2026-12-22 in #29 besloten.

| # | Besluit |
|---|---|
| V1 | Een pytest-suite in `e2e/` met één test per stap, twee keer gedraaid via een `just`-recept. |
| V2 | Materialize gaat via de GraphQL-API van Dagster, met `launchRun` en pollen op de run-status. |
| V3 | Stap 5 gebruikt de Zitadel-service accounts uit #64 en geen Entra-login. |
| V4 | `openapi-core` valideert de responses tegen de vastgepinde spec in `docs/reference/oeapi-v6`. |

## 3. Opzet

De suite draait op de host waar de stack draait, dus op de Beelink of op de Mac.
Ze bereikt de stack langs twee wegen.

| Weg | Waarvoor |
|---|---|
| `docker exec` op een vaste containernaam | seed-commando's, GraphQL, de klok en leesquery's op DuckLake |
| HTTPS via Traefik | tokens van Zitadel en alle aanroepen van de OEAPI-router, zoals een echte client |

De containernamen `srdp-dagster-code-hhs` (`deploy/docker/docker-compose.hhs.yml:46`) en `srdp-api` (`deploy/docker/docker-compose.yml:454`) liggen vast.
Daardoor heeft de suite geen Compose-bestanden nodig en is het aanroepen op de Mac en de Beelink gelijk.
Op de Beelink praat de Docker CLI via `DOCKER_HOST` met de Podman-socket (`docs/demo/beelink-runbook.md:7`).

De HTTP-client verbindt alleen over IPv4.
Op een Mac met Tailscale geeft `[::1]:443` een reset, en de repo lost dat voor curl op met `curl -4` (`docs/reference/zitadel-entra.md:124`).
Traefik bindt op de Beelink standaard alleen op `127.0.0.1`, dus IPv4 werkt op beide hosts.
*(own choice after spec review, r1-f10)*

### 3.1 Bestanden

| Bestand | Taak |
|---|---|
| `e2e/test_demo.py` | De zes tests, `test_step_0_reset` tot en met `test_step_5_access`, in deze volgorde |
| `e2e/conftest.py` | Settings en fixtures, de pauze van de schedule en de melding over Entra |
| `e2e/stack.py` | `docker exec`, GraphQL, `materialize` en de leesquery |
| `e2e/oeapi.py` | De HTTP-client voor de API en de validatie met `openapi-core` |
| `tests/e2e/test_oeapi.py` | Offline tests van de validator |
| `tests/e2e/test_stack.py` | Offline tests van het pollen, met een nagemaakte GraphQL-functie |

De verwachte waarden komen uit de bestaande code, zodat ze op één plek staan:

- `MUTATION_CONTRACT_ID` (`projects/hhs-hr/src/seed/generate.py:13`) en `generate()` voor de medewerkers en eenheden;
- `MUTATION_FTE_BEFORE` en `MUTATION_FTE_AFTER` (`projects/hhs-hr/src/seed/source.py:17-18`);
- `BAD_CONTRACTS` (`projects/hhs-hr/src/seed/bad_rows.py:71`);
- `CHAIN_JOB_NAME` en `CHAIN_SCHEDULE_NAME` (`projects/hhs-hr/src/etl/orchestration.py:8-9`);
- `CODE_LOCATION_NAME` en `REPOSITORY_NAME` (`projects/hhs-hr/src/etl/orchestration_check.py:19-20`).

`pyproject.toml:205` zet `projects/hhs-hr/src` al op het pad van pytest.

### 3.2 Het recept

`just hhs-demo` draait `pytest e2e -x -vv --tb=short` twee keer.
Het recept stopt met een exitcode ongelijk aan 0 zodra een doorloop faalt, en start dan geen tweede doorloop.
Vóór elke doorloop schrijft het `Demo run 1 of 2` of `Demo run 2 of 2`.

Het recept geeft twee waarden mee, net als `docker-oidc` in het `Justfile` doet:

- `SSL_CERT_FILE="$(mkcert -CAROOT)/rootCA.pem"`, zodat httpx het certificaat van de stack vertrouwt;
- `SRDP_DOMAIN='{{domain}}'`, zodat er geen hostnaam in de code staat.

De vlag `-vv` is nodig omdat `pyproject.toml:206` al `-q` zet.
Zo toont de uitvoer per stap een regel met `PASSED` of `FAILED`.

## 4. Dagster aansturen

### 4.1 De GraphQL-API bereiken

De webserver zit achter Traefik met `forwardAuth` naar oauth2-proxy (`config/traefik/dynamic/srdp.yml:40-45`).
De Compose-service publiceert geen poort op de host (`deploy/docker/docker-compose.yml:289-319`).

De suite stuurt een GraphQL-verzoek daarom met `docker exec -i srdp-dagster-code-hhs python -c <script>`.
Het JSON-verzoek gaat via stdin en het antwoord komt via stdout terug.
Het script in de container is een korte constante in `e2e/stack.py` die met `urllib` naar `http://dagster-webserver:3000/graphql` post.
`just hhs-check-orchestration` bereikt dezelfde URL al vanuit dezelfde container (`projects/hhs-hr/src/etl/orchestration_check.py:73`).

De login van de stack blijft zo ongewijzigd.
Wie `docker exec` mag draaien, kan de stack al volledig beheren, dus deze weg geeft geen nieuwe rechten.

Twee andere wegen vallen af:

- **Een Bearer-token via oauth2-proxy.** De proxy accepteert JWT's (`deploy/docker/docker-compose.yml:272-273`), maar alleen met de juiste audience. Of een token van een service account daaraan voldoet, is niet getest. Een demo-account voor de API kan dan bovendien Dagster-runs starten.
- **De poort van de webserver op loopback publiceren.** Dagster staat dan zonder login open voor elke gebruiker van de host, en de Compose-bestanden krijgen een extra wijziging.

### 4.2 `materialize`

`materialize()` doet deze stappen:

1. Start de job `hhs_hr_chain_job` met `launchRun`.
   De selector noemt location `hhs-hr`, repository `__repository__` en de jobnaam, en `runConfigData` is leeg.
   De job selecteert alle assets en checks behalve de freshness checks (`projects/hhs-hr/src/etl/orchestration.py:21-23`).
2. Faal meteen als het antwoord geen `LaunchRunSuccess` is, en noem het `__typename`.
3. Vraag elke 2 seconden `runOrError` op, tot de status `SUCCESS`, `FAILURE` of `CANCELED` is.
4. Faal bij elke andere eindstatus dan `SUCCESS`, en noem het run-id, de status en de namen van de gefaalde Dagster-stappen.
5. Controleer op vreemde runs (§8).
6. Geef het run-id terug.

Een foutmelding uit een Dagster-stap komt niet in de uitvoer, want een catalogusfout kan het wachtwoord uit de `ATTACH` bevatten (pad A §5).
Het run-id is genoeg om de fout in Dagster te openen.

De GraphQL-documenten voor `launchRun`, `runOrError`, `runsOrError`, `scheduleOrError`, `stopRunningSchedule`, `resetSchedule` en `assetCheckExecutions` zijn op 2026-12-22 offline gevalideerd tegen het schema van `dagster-graphql` 1.13.20.
Dat is de versie in `uv.lock`.
De aanroepen zelf zijn niet tegen een draaiende webserver getest.

### 4.3 Samen met de schedule en de sensoren

De schedule `hhs_hr_chain_schedule` start elke tien minuten een ketenrun en staat standaard aan (`projects/hhs-hr/src/etl/orchestration.py:26-32`).
Hij slaat een tick over zolang een run van dezelfde job actief is (`:42-46`), dus tijdens een run van de suite start hij niets.
Tussen twee runs van de suite kan hij wel starten.
Zo'n run kan botsen met `seed reset`, en dan faalt een doorloop door toeval.

De sensor `hhs_hr_run_success_sensor` start geen runs; hij logt alleen (`projects/hhs-hr/src/etl/orchestration.py:50-61`).
De suite laat hem daarom met rust.

De sensor `hhs_hr_freshness_sensor` uit #27 start wel runs (`projects/hhs-hr/src/etl/freshness.py:24-28`).
Hij vraagt een run aan met alleen de freshness checks, zodra een check nooit liep, over tijd is of faalde nadat het asset opnieuw is gematerialiseerd.
Zo'n run raakt geen tabel en botst dus niet met `seed reset`.
De suite laat ook deze sensor met rust, en telt zijn runs niet als vreemd (§8).

Een fixture met scope `session` pauzeert alleen de schedule:

1. Vraag het id van de schedule op via `scheduleOrError` en stop hem met `stopRunningSchedule`.
2. Wacht 30 seconden, zodat een tick die de daemon vlak voor het stoppen evalueerde zijn run al heeft aangemaakt.
   *(own choice after spec review, r1-f8)*
3. Wacht tot location `hhs-hr` geen actieve run meer heeft, met dezelfde statussen als `ACTIVE_RUN_STATUSES` (`projects/hhs-hr/src/etl/orchestration.py:13-19`).
4. Neem een momentopname van de run-id's van die location (§8).
5. Draai de tests.
6. Zet de schedule in de teardown terug met `resetSchedule`, ook als een test faalt.

`resetSchedule` geeft de schedule de stand uit de code, en dat is `RUNNING`.
Zo herstelt een volgende doorloop ook een schedule die na een harde afbreking uit bleef staan.
Een schedule die iemand met de hand had uitgezet, staat na de suite dus weer aan.

De fixture doet hetzelfde met `hhs_hr_cdc_schedule` uit #102.
Die schedule start elke tien minuten een CDC-run in dezelfde code location, en zo'n run zou als vreemd tellen (§8).
De Beelink laadt de overlay van pad D altijd, dus daar bestaat de schedule.
Zonder die overlay geeft Dagster `ScheduleNotFoundError`, en dan slaat de fixture alleen deze schedule over.
Tussen de twee doorlopen staat de schedule kort aan, en stap 3 van de fixture wacht dan op een run die daar begon.

De teardown staat in een `try/finally` rond stap 2 tot en met 5, zodat een timeout in stap 3 de schedule ook herstelt.

## 5. De stappen

Een stap leest DuckLake met `docker exec -i srdp-api python -c <script>`.
Dat script roept `setup_ducklake()` aan (`src/srdp/io/ducklake.py:317`) en voert één query met parameters uit.
De API-container heeft de rol `ducklake_reader` en `DUCKLAKE_READ_ONLY` (`deploy/docker/docker-compose.yml:41`, `:457`), dus een controle kan niets wijzigen.
Bij een DuckDB-fout schrijft het script alleen de naam van de foutklasse.

Een seed-commando draait als `docker exec srdp-dagster-code-hhs python -m seed <commando>`.
Dat is dezelfde opdracht in dezelfde container als `just hhs-seed` (`Justfile:180-181`), dat er `docker compose exec` voor gebruikt.
De test faalt als de exitcode niet 0 is.
De foutmelding noemt dan alleen het commando en de exitcode, en toont geen stderr.
Een traceback van `seed reset` kan een catalogusfout met het wachtwoord bevatten (`projects/hhs-hr/src/seed/__main__.py:35-45`, pad A §5).
Wie de fout wil zien, draait hetzelfde commando met `just hhs-seed`.
*(own choice after spec review, r1-f9)*

| Test | Doet | Controleert |
|---|---|---|
| `test_step_0_reset` | `seed reset` | De schema's `bronze`, `silver`, `gold`, `platinum` en `quarantine` bevatten samen 0 tabellen. |
| `test_step_1_init` | `seed init`, `materialize` | §5.1 |
| `test_step_2_mutate` | klok lezen, `seed mutate-fte`, `materialize` | §5.2 |
| `test_step_3_inject_bad` | `seed inject-bad`, `materialize` | §5.3 |
| `test_step_4_fix_bad` | `seed fix-bad`, `materialize` | §5.3 |
| `test_step_5_access` | API-aanroepen met drie soorten toegang | §5.4 |

### 5.1 Stap 1: de API

- `GET /persons?affiliations=employee` geeft over alle pagina's precies de medewerkers uit `generate()`, vergeleken op `primaryCode.code`. De seed heeft 200 medewerkers.
- `GET /organisations` geeft over alle pagina's precies de eenheden uit `generate()`. De seed heeft 21 eenheden.
- `GET /persons/{id}` en `GET /organisations/{id}` geven het eerste item van de lijst terug, met hetzelfde id.
- Elke persoon heeft `affiliations` gelijk aan `["employee"]`, en elk `organisationType` is `root`, `faculty` of `department`. Het schema controleert dit niet (§6).
- De drie quarantainetabellen zijn leeg en hun check `no_rejected_rows` slaagt.

De client haalt pagina's op met `pageSize=100` en volgt `hasNextPage`.
Met 200 medewerkers test dat ook de paginering.
Elke response gaat eerst door de validatie van §6.

### 5.2 Stap 2: de mutatie

1. Lees `platinum.fte_per_ou`.
2. Lees de klok in `srdp-dagster-code-hhs` als UTC-tijdstip `since`.
3. Draai `seed mutate-fte` en `materialize`.

`since` komt uit een container en niet van de host.
`mutate-fte` zet `mutatiedatum = now()` in de bron-Postgres (`projects/hhs-hr/src/seed/source.py:107-110`).
Containers op één Docker-host delen de klok, maar een Mac en zijn Docker-VM kunnen verschillen.
Alle andere bronrijen hebben een `mutatiedatum` van uiterlijk 2026-11-30 ([HR-model](../reference/hr-model.md#fictieve-dataset)), dus ze vallen vóór `since`.

De controles:

- `gold.hr_contract` heeft precies twee rijen voor `100042-1`: fte 0,6 met `is_current = false`, en fte 1,0 met `is_current = true`. De `valid_to` van de oude rij is gelijk aan de `valid_from` van de nieuwe.
- `GET /persons?affiliations=employee&changed_since=<since>` geeft precies één persoon, met `primaryCode.code` gelijk aan `100042`.
- In `platinum.fte_per_ou` stijgt `total_fte` met precies 0,4 voor de eenheid van het contract en al haar bovenliggende eenheden. Alle andere eenheden houden dezelfde waarde.

De voorouders volgen uit `parent_org_unit_id` in dezelfde tabel.
`fte_per_ou` rekent met de datum van vandaag in UTC (`projects/hhs-hr/src/etl/platinum.py:92`).
Verschilt `reference_date` tussen de twee metingen, dan faalt de test met de melding dat de doorloop over middernacht UTC liep.

### 5.3 Stap 3 en 4: de foute contracten

`inject-bad` voegt drie foute contracten toe.
Stap 3 controleert:

- `quarantine.hr_employment` bevat precies die drie `contract_id`'s, elk met zijn eigen `rejection_rule`: `fte_missing` voor `100017-9`, `end_before_start` voor `100063-9` en `cost_centre_unknown` voor `100121-9` (`projects/hhs-hr/src/etl/silver.py:360-370`);
- `gold.hr_contract` bevat geen van de drie;
- de laatste uitvoering van check `no_rejected_rows` op `quarantine.hr_employment` hoort bij het run-id van deze stap, met `success = false` en `severity = WARN` (`projects/hhs-hr/src/etl/quarantine.py:42-46`).

Stap 4 controleert:

- `gold.hr_contract` heeft voor elk van de drie precies één rij, met `is_current = true`;
- `quarantine.hr_employment` is leeg;
- de check hoort bij het run-id van deze stap en heeft `success = true`.

### 5.4 Stap 5: toegang

De test roept `/persons`, `/persons/{id}`, `/organisations` en `/organisations/{id}` aan met drie soorten toegang.
Zo valt een route op die de tokencontrole mist.

| Toegang | Status | Body |
|---|---|---|
| geen token | 401 | geldige OEAPI-foutbody, `application/problem+json` |
| token van `hhs-demo-norole` | 403 | geldige OEAPI-foutbody, `application/problem+json` |
| token van `hhs-demo-client` | 200 | geldige OEAPI-response, `application/vnd.oeapi+json` |

De client volgt geen redirects.
Een 302 naar de loginpagina telt dus als fout, en dat is precies wat er gebeurt als de aanroep via de standaardrouter van SRDP loopt (pad A, B10).

De Entra-login ontbreekt hier.
`e2e/conftest.py` schrijft daarom aan het eind van elke doorloop deze regel, ook als een test faalt:

```text
NOT TESTED: Entra login. It is a manual test, see https://github.com/ceferonl/srdp-hhs-demo/issues/28
```

De regel komt uit de hook `pytest_terminal_summary`, zodat `-q` of een geslaagde test hem niet verbergt.

## 6. Validatie met openapi-core

De keuze V4 werkt.
Een proef op 2026-12-22 laadde `docs/reference/oeapi-v6/source/spec.yaml` met `openapi-core` 0.23.1 op Python 3.13.
De spec is OpenAPI 3.1.1 en verwijst met relatieve `$ref`'s naar losse bestanden.
Het laden kostte 0,4 seconde en de verwijzingen werden gevolgd.

De proef liet drie punten zien waar de code rekening mee moet houden.

1. **De JSON-media types zijn onbekend.**
   `openapi-core` leest `application/vnd.oeapi+json` en `application/problem+json` standaard niet als JSON, en keurt dan ook een goede body af.
   De configuratie krijgt voor beide een deserializer in `extra_media_type_deserializers`.
   Die deserializer moet extra keyword-argumenten accepteren, want een `charset` in het media type komt als argument binnen.
2. **De server klopt niet.**
   De spec noemt alleen `https://demo01.eduapi.nl/v6`, en een andere host geeft `ServerNotFound`.
   De validator leest de spec en vervangt `servers` in het geheugen door `https://api.<domein>`.
   De vastgepinde bestanden blijven ongewijzigd.
3. **De uitbreidbare opsommingen worden niet gecontroleerd.**
   `affiliations` en `organisationType` zijn in het schema gewone strings met `x-ooapi-extensible-enum`.
   Een onbekende waarde is dus geldig, en daarom controleert stap 1 deze waarden zelf.

Met die aanpassingen gaf de proef het verwachte resultaat:

| Response | Uitkomst |
|---|---|
| lijst en detail van persoon en organisatie | geldig |
| persoon met extra veld `x-ceda-hr`, op het hoogste niveau of in `ext` | geldig |
| `Problem` bij 401, 403 en 404 | geldig |
| zonder `activeEnrolment`, zonder naamveld, zonder `hasNextPage` of met een `personId` dat geen uuid is | ongeldig |
| `Problem` zonder `title` | ongeldig |
| `application/json` als media type | ongeldig |

De inhoud van `x-ceda-hr` valt buiten het schema.
Pad A §6 vraagt er geen controle op, dus de suite doet dat ook niet.

`openapi-core` komt in de dependency group `test`, want ook de offline test in CI gebruikt het.
Een proef met `uv add` in een tijdelijke map loste op zonder een bestaande versie in `uv.lock` te veranderen.

#39 heeft offline contracttests tegen hetzelfde schema gebouwd, met `jsonschema` en `referencing` (`tests/projects/hhs_hr/api/conftest.py:8`, `:29-39`).
Die validator controleert alleen schema's, zonder media type of server.
De suite houdt onder V4 een eigen validator met `openapi-core`, omdat ze de hele HTTP-response controleert.
De repo heeft daarna twee validators voor hetzelfde schema, elk voor een eigen soort test.

## 7. Secrets en settings

De settings zijn `BaseSettings`-klassen met `hide_input_in_errors=True`.
De suite maakt ze één keer in een fixture.

| Waarde | Bron |
|---|---|
| `CLIENT_ID_WITH_ROLE`, `CLIENT_SECRET_WITH_ROLE`, `CLIENT_ID_NO_ROLE`, `CLIENT_SECRET_NO_ROLE` | het secretbestand van #64 in `~/.config/srdp-hhs/`, met mode 600 |
| `SRDP_PROJECT_ID` | de omgeving, en anders `deploy/docker/.env` |
| `SRDP_DOMAIN` | het recept |

#64 legt de vier keys en de bestandsnaam vast.
`just hhs-zitadel` schrijft ze in `~/.config/srdp-hhs/zitadel-service-accounts.secrets` (`src/srdp/setup/local_secrets.py:522-525`).
De suite leest standaard dat bestand.
De omgevingsvariabele `HHS_DEMO_CLIENTS_FILE` wijst een ander pad aan.

`SRDP_PROJECT_ID` is geen secret, maar het is wel nodig voor de scope van het token.
#64 schrijft het in `deploy/docker/.env` (`src/srdp/setup/local_secrets.py:718-720`).
De settings-klasse leest uit dat bestand alleen deze ene key en negeert de rest.
In een worktree zonder `.env` geeft de gebruiker de waarde via de omgeving mee.

De suite haalt per doorloop één token per account op met `grant_type=client_credentials`.
De scopes staan in `docs/reference/zitadel-entra.md` onder "Scopes en claim".

Deze regels houden secrets uit de uitvoer:

- Secrets en tokens zijn `SecretStr`, zodat een `repr` in een pytest-melding alleen sterretjes toont.
- Een ontbrekende key geeft een fout met de naam van de key, zonder waarde.
- Een mislukte tokenaanvraag meldt alleen de accountnaam en de statuscode.
- Een client secret gaat via HTTP Basic naar Zitadel, en nooit als argument van een proces.
- De suite logt geen request-headers en geen body's van het token-endpoint.

## 8. De gedeelde stack

Andere sessies kunnen dezelfde stack gebruiken.
Op de Beelink regelt de lease uit #72 dat ([spec van #72](2026-12-22-issue-72-gedeelde-compose-stack-design.md), `Justfile:200-230`, `scripts/beelink_stack.py`).
Op de Mac is er geen lease.

De suite merkt een andere gebruiker daarnaast zelf op via de runs van Dagster.
Dagster geeft elke run de tag `.dagster/repository`, met de waarde `__repository__@hhs-hr` voor deze code location.

- **Vooraf** wacht de suite tot die location geen actieve run heeft (§4.3).
  Duurt dat langer dan de run-timeout, dan stopt de suite vóór `seed reset`, met het run-id en de jobnaam.
  Daarna neemt de fixture een momentopname van alle run-id's van die location.
- **Tijdens de doorloop** vraagt `materialize` na elke run de runs van die location op.
  Een run die niet in de momentopname staat en die de suite niet zelf startte, is vreemd.
  Dan faalt de stap met `another session uses the stack` en het vreemde run-id.
  Een run met de tag `dagster/sensor_name` = `hhs_hr_freshness_sensor` telt niet als vreemd, want die sensor uit #27 start hem zelf (§4.3).
  De controle gebruikt geen klok, dus een verschil tussen de klok van de host en die van de containers speelt geen rol.
  *(own choice after spec review, r1-f7)*

Deze controle ziet geen seed-commando of herstart van een andere sessie.
Een vreemd seed-commando laat meestal een volgende stap falen, omdat elk commando de toestand van de bron controleert.
Een herstart breekt de lopende run of `docker exec` af, en dan faalt de stap.
De controle beschermt alleen de uitkomst van de suite.
Een andere sessie kan haar data nog steeds verliezen door `seed reset`.

Op de Beelink start de gebruiker het script met `just beelink-up` en daarna `just beelink-run hhs-demo`.
`beelink-run` vraagt de lease, staat elk `hhs-*`-recept toe behalve `hhs-up`, `hhs-down` en `hhs-zitadel` (`scripts/beelink_stack.py:31`, `:783-785`), en draait het recept in de eigenaar-clone op de uitgerolde commit.
Daar staan `deploy/docker/.env` met `SRDP_PROJECT_ID` en de stack van de lease.
De stack blijft zo vastgehouden voor beide doorlopen samen.
`just beelink-up` haalt de gecommitte HEAD van de aanroepende worktree in de eigenaar-clone en zet die commit uit (`scripts/beelink_stack.py:618-619`).
`beelink-run` draait daarna `hhs-demo` op die commit, dus vanuit de branch-worktree test het de branchversie al vóór de merge.
Op de Mac is `just hhs-demo` de aanroep.

Het recept `hhs-demo` controleert zelf geen lease, net als `hhs-seed`.
Wie het op de Beelink rechtstreeks uit een worktree start, omzeilt de lease en wist de data van de houder.
De runbook-paragraaf (§13) zegt daarom dat de Beelink alleen `just beelink-run hhs-demo` gebruikt.

## 9. Fouten, timeouts en de tweede doorloop

### 9.1 Een falende stap

Elke stap bouwt op de vorige, dus `-x` stopt de doorloop bij de eerste fout.
De suite probeert niets opnieuw en ruimt de data niet op, zodat de toestand te onderzoeken blijft.
Alleen de schedule gaat weer aan.
Een nieuwe `just hhs-demo` begint met `seed reset` en heeft dus geen herstel met de hand nodig.

### 9.2 Timeouts

| Wat | Grens |
|---|---|
| één run, inclusief de tijd in de wachtrij | 600 seconden |
| wachten op actieve runs vooraf | 600 seconden |
| pauze tussen twee statusvragen | 2 seconden |
| `docker exec` voor een seed-commando of een leesquery | 120 seconden |
| één HTTP- of GraphQL-verzoek | 30 seconden |

De grens van 600 seconden is gelijk aan het interval van de schedule.
Een keten die langer duurt, past ook niet bij die schedule.
De looptijd van een ketenrun op de Beelink is niet gemeten; het plan meet hem en verhoogt de grens als dat nodig is.
Bij een timeout noemt de fout het run-id en de laatste status.
De suite breekt de run niet af.
De status `QUEUED` wijst op een daemon die niet draait of op een volle wachtrij.

### 9.3 Wat de tweede doorloop bewijst

De eerste doorloop bewijst dat de keten werkt vanaf de toestand waarin de stack toevallig stond.
De tweede bewijst dat `seed reset` alles opruimt wat een volledige doorloop achterlaat:

- de brontabellen, want `seed init` faalt als er nog rijen staan (`projects/hhs-hr/src/seed/source.py:81-83`);
- de vijf schema's in DuckLake, want stap 0 telt de tabellen;
- de cursor van dlt, want met een oude cursor zou stap 1 geen oude rijen laden en de medewerkers missen;
- de goudhistorie, want stap 2 verwacht precies twee versies van `100042-1`.

Beide doorlopen vergelijken met dezelfde vaste verwachting.
Een aparte vergelijking tussen de doorlopen is daarom niet nodig.

## 10. Wat de suite gebruikt van de gebouwde blockers

| Issue | Feit | Plek |
|---|---|---|
| #64 | De vier keys staan als `KEY=waarde` in `zitadel-service-accounts.secrets`, en `SRDP_PROJECT_ID` staat in `deploy/docker/.env`. | `src/srdp/setup/local_secrets.py:522-525`, `:639-641`, `:718-720` |
| #26 | De OEAPI-paden staan direct onder `https://api.<domein>`, zonder prefix `/v6`. | `config/traefik/dynamic/hhs-oeapi.yml:11` |
| #26 | `changed_since` is een `datetime` en is inclusief (`modified_at >= ?`). | `projects/hhs-hr/src/api/oeapi.py:40`, `:203` |
| #25 | De lineage-sensor is een `run_status_sensor` en start geen runs. | `projects/hhs-hr/src/etl/lineage.py:56` |
| #27 | De ketenjob bevat de freshness checks niet, dus die laten een ketenrun niet falen. | `projects/hhs-hr/src/etl/orchestration.py:21-23` |

Eén punt blijft een aanname.
Een nieuwe request moet de nieuwste snapshot van DuckLake lezen, zonder herstart van de API.
De API houdt één gedeelde verbinding en opent per request een cursor (`src/srdp/api/main.py:40-52`).
Klopt de aanname niet, dan faalt stap 2 op de controle met `changed_since`, en het plan lost dat op.
De suite controleert geen lineage en geen freshness, want pad A §6 noemt ze niet.

## 11. Buiten CI en de commit-gate

De suite draait alleen via `just hhs-demo`.

- CI draait `uv run pytest tests` (`.github/workflows/ci.yml:83`) en ziet `e2e/` niet.
- `pytest` zonder argumenten gebruikt `testpaths = ["tests"]` (`pyproject.toml:204`).
- De commit-gate zoekt alleen testbestanden onder `tests` (`.lighthouse/scripts/gate_python.py`). Een wijziging in `e2e/oeapi.py` of `e2e/stack.py` start daar de bijbehorende offline test.

De offline tests in `tests/e2e/` draaien wel in CI, zonder netwerk, Docker of secrets.
Ze bewijzen dat de validator een kapotte response afkeurt, dat `materialize` faalt bij `FAILURE`, bij een timeout en bij een vreemde run, en dat een token niet in een foutmelding komt.

## 12. Acceptatiecriteria

| Criterium uit #29 | Meetbare controle |
|---|---|
| Stap 0 tot en met 5 zijn twee keer na elkaar groen, zonder handmatige stap. | `just hhs-demo` eindigt met exitcode 0 en toont twee keer `6 passed`, zonder `skipped`, en vraagt geen invoer. |
| Stap 5 gebruikt de service accounts uit #64. | `test_step_5_access` is groen met 401, 403 en 200 op vier paden, met de accounts uit het secretbestand. |
| De uitvoer noemt dat de Entra-login niet is getest en verwijst naar #28. | De uitvoer bevat twee keer de regel uit §5.4, met de link naar #28. |

Daarnaast gelden deze controles voor het ontwerp zelf:

- `uv run pytest tests/e2e` is groen zonder draaiende stack.
- `uv run pytest --collect-only` toont geen test uit `e2e/`.
- Na een geslaagde en na een gefaalde doorloop staat `hhs_hr_chain_schedule` op `RUNNING`.
- Een zoekactie in de volledige uitvoer op de twee client secrets geeft geen treffer.

De PR noemt het doel, de versie en of het een verse installatie of een upgrade was.

## 13. Wijzigingen buiten `e2e/`

| Bestand | Wijziging | Regel in `DEMO-CHANGES.md` |
|---|---|---|
| `Justfile` | recept `hhs-demo` | ja |
| `pyproject.toml` | `openapi-core` in de group `test`, `e2e` in `pythonpath`, en dezelfde ruff-uitzonderingen voor `e2e/**/*.py` als voor `tests/**/*.py` | ja |
| `uv.lock` | volgt uit `pyproject.toml` | ja |
| `docs/demo/beelink-runbook.md` | korte paragraaf over `just beelink-run hhs-demo`, met de waarschuwing dat het de demodata wist en dat `just hhs-demo` op de Beelink de lease omzeilt | nee, het bestand is van de demo |

httpx zit al in de extra `api` (`pyproject.toml:41`).
Het recept geeft de extra's `api`, `ducklake`, `hhs` en `openlineage` mee.
De suite importeert `seed`, `etl.orchestration` en `etl.orchestration_check`.
`etl.orchestration` laadt via `etl.freshness`, `etl.gold` en `etl.lineage` de client van OpenLineage (`src/srdp/lineage/openlineage_bridge.py:31`), en die zit alleen in de extra `openlineage`.
Er komt geen wijziging aan de Compose-bestanden en geen nieuwe image.

## 14. Zelf gekozen

| # | Keuze | Reden |
|---|---|---|
| Z1 | GraphQL via `docker exec` in `srdp-dagster-code-hhs` | De login blijft dicht en Compose blijft ongewijzigd. De bestaande check gebruikt dezelfde weg. |
| Z2 | Vaste containernamen in plaats van `docker compose exec` | Compose heeft per host andere bestanden en een `.env` nodig, en de namen liggen al vast. |
| Z3 | De schedule pauzeren en daarna terugzetten op de stand uit de code | Een geplande run kan met `seed reset` botsen. Terugzetten op de code herstelt ook een afgebroken doorloop. |
| Z4 | De sensoren niet aanraken, en runs van `hhs_hr_freshness_sensor` niet als vreemd tellen | `hhs_hr_run_success_sensor` start geen runs. De freshness-sensor start alleen runs met checks, en die raken geen tabel. |
| Z5 | Goud, platinum en quarantaine lezen met de lezersrol van de API-container | De API geeft geen SCD2-historie en geen quarantaine. De lezersrol kan niets wijzigen. |
| Z6 | Een momentopname van de run-id's van de code location om vreemde runs te vinden | Dit werkt ook op de Mac, waar geen lease is, en het gebruikt geen klok. |
| Z7 | `since` uit de klok van een container | De klok van een Mac kan afwijken van die van de Docker-VM. |
| Z8 | `servers` alleen in het geheugen vervangen | De vastgepinde spec blijft een ongewijzigde kopie. |
| Z9 | Stoppen bij de eerste fout, zonder nieuwe poging | De stappen bouwen op elkaar, en een nieuwe poging verbergt een instabiele keten. |
| Z10 | Een run-timeout van 600 seconden | Dit is het interval van de schedule. |
| Z11 | De naam `hhs-demo` voor het recept | Hij past bij `hhs-up` en `hhs-seed`. |

## 15. Open vragen

Geen.
