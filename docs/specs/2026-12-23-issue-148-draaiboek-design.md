# Ontwerp: draaiboek en generale repetitie van de demo (#148)

Datum: 23 december 2026.
Issue: #148 (milestone Demo).
Basis: `origin/main` op `578dd43`.
Hierop bouwt #144 (schermopname en presentatie), dat de indeling en de stap-id's uit §4 overneemt.

Een verwijzing `bestand:regel` geldt voor de basiscommit.
"Gemeten" verwijst naar een uitkomst in een eerdere pull request.
"Ontwerp" verwijst naar iets dat nog niet gebouwd is.
Voor deze spec is de stack niet gestart, dus §12 noemt wat de eerste doorloop nog moet bevestigen.

## 1. Doel en afbakening

Het resultaat is `docs/demo/draaiboek.md`, waarmee één presentator de demo van 30 minuten geeft.
Daarna volgen een doorloop van de stappen die nu werken en een generale repetitie van de hele keten.
De uitkomsten van beide staan als comment op #148.

Dit issue bouwt geen code, geen recepten en geen schermen.
De presentatie en de opname horen bij #144, en de controle van de Entra-login hoort bij #89.
De repo is publiek, dus het draaiboek citeert niets uit de marktconsultatie.

De demodatum en de omgeving staan nog open, en de maintainer kiest ze later.
Het draaiboek krijgt daarvoor invulpunten (§3).

## 2. Wat er nu is

| Onderdeel | Stand | Bron |
|---|---|---|
| Keten van bron tot platinum en ODS | werkt, een ketenrun duurde 34 tot 48 seconden (gemeten, PR #160) | `projects/hhs-hr/src/etl/orchestration.py:26` |
| API via de gateway, met twee versies en een portal | werkt | `docs/demo/api-gateway.md:10` |
| Goudevents op Kafka | werkt, #30 wacht alleen nog op de sluitcontrole | `docs/demo/kafka-events.md:1` |
| CDC met Debezium tot en met zilver | werkt, het vervolg naar goud is #150 | `docs/demo/beelink-runbook.md:118` |
| Lineage in Marquez | werkt | `Justfile:204` |
| CSV-levering met dead-letter en replay (usecase 3) | niet gebouwd: #98 staat open met het label `blocked-issue` op 23 december 2026 | `docs/specs/2026-12-22-issue-98-uc3-camel-design.md:15` |
| Dashboard op platinum | open in #145 | |
| Monitoring van gateway en servicebus | open in #147, de analytics van Gravitee staan uit | `deploy/docker/docker-compose.pad-d.yml:43` |
| Geautomatiseerde controle van pad A | werkt, twee doorlopen van 254 en 252 seconden (gemeten, PR #160) | `Justfile:228` |

## 3. Omgeving als invulpunt

Het draaiboek begint met deze tabel.
De stappen gebruiken alleen de namen uit de eerste kolom, zodat een andere omgeving alleen deze tabel wijzigt.

| Invulpunt | Beelink (generale repetitie) | OVHcloud |
|---|---|---|
| `<datum>` | in te vullen | in te vullen |
| `<domein>` | de uitvoer van `just --evaluate domain` | in te vullen |
| `<start>` | `just beelink-up` (`Justfile:244`) | in te vullen na #149 |
| `<run>` | `just beelink-run`, gevolgd door een `hhs-*`-recept (`Justfile:248`) | in te vullen na #149 |
| `<events>` | `just hhs-events`, zonder `beelink-run` (`docs/demo/kafka-events.md:34`) | in te vullen na #105 |
| `<exclusief>` | `just beelink-claim 480` (`Justfile:264`) | in te vullen |
| `<toegang>` | de SSH-tunnel en de CA uit `docs/demo/beelink-runbook.md:259` | in te vullen |

De schermen zijn `https://dagster.<domein>`, `https://duckdb.<domein>`, `https://marquez.<domein>` en `https://api.<domein>` (`config/traefik/dynamic/srdp.yml:42`, `:60`, `:66`, `:88`).
De gateway en de portal zijn `https://gateway.<domein>` en `https://portal.<domein>` (`config/traefik/dynamic/hhs-gateway.yml:11`, `:14`).

**De kolom OVHcloud is nu niet uitvoerbaar.**
De HHs-laag van de chart zet alleen de API-image, en `hr-source` en `hhs-hr` horen bij #130 (`deploy/kubernetes/srdp-chart/values-hhs.yaml:1`).
Een zoekopdracht naar Kafka en Gravitee in `deploy/kubernetes/` geeft geen resultaat, dus de blokken GW en SB hebben daar nog geen uitrol.
De keuze voor OVHcloud vraagt dus eerst #130 en #149, en voor de volle keten ook de uitrol van de integratielaag uit #105.
Daarna is er een nieuwe doorloop op die omgeving nodig, want een repetitie op de Beelink bewijst niets over een andere omgeving.

## 4. Vaste indeling

De demo begint op 0:00 en eindigt op 30:00.
De tijden zijn het geplande begin van de stap.

| Stap | Begin | Duur | Titel | Usecase | Wacht op |
|---|---|---|---|---|---|
| **TL** | **0:00** | **5:00** | **Toelichting** | | |
| TL-1 | 0:00 | 2:00 | De keten in één plaat | alle | #144 voor de presentatie |
| TL-2 | 2:00 | 3:00 | Bouwblokken, open source en wat de demo niet dekt | alle | #144 voor de presentatie |
| **DP** | **5:00** | **10:00** | **Dataplatform** | | |
| DP-1 | 5:00 | 1:00 | Beginstand: fte 0,6 | 1 | |
| DP-2 | 6:00 | 1:00 | De bronwijziging | 1 | |
| DP-3 | 7:00 | 2:30 | De ketenrun | 1 | |
| DP-4 | 9:30 | 2:30 | De wijziging door de lagen | 1 | |
| DP-5 | 12:00 | 1:30 | Quarantaine | 1 | |
| DP-6 | 13:30 | 1:30 | Rapportcijfers | 1 | #145 voor het dashboard |
| **GW** | **15:00** | **7:00** | **API via de gateway** | | |
| GW-1 | 15:00 | 1:30 | De developer portal | 2 | |
| GW-2 | 16:30 | 1:30 | Geen toegang zonder abonnement | 2 | |
| GW-3 | 18:00 | 2:00 | De gewijzigde medewerker opvragen | 2 | |
| GW-4 | 20:00 | 2:00 | Versies en rate limit | 2 | |
| **SB** | **22:00** | **6:00** | **Servicebus** | | |
| SB-1 | 22:00 | 1:30 | CDC: de wijziging uit het databaselog | 3 | |
| SB-2 | 23:30 | 1:30 | Het goudevent | 3 | |
| SB-3 | 25:00 | 1:00 | Een mislukte levering op de dead-letter-topic | 3 | #98 |
| SB-4 | 26:00 | 2:00 | Herstel, replay en de CSV | 3 | #98 |
| **ML** | **28:00** | **2:00** | **Monitoring en lineage** | | |
| ML-1 | 28:00 | 1:00 | Lineage van bron tot levering | alle | #98 voor het laatste deel |
| ML-2 | 29:00 | 1:00 | Runs, checks en monitoring | alle | #147 voor het dashboard |

De bloktijden komen uit het issue.
De verdeling binnen een blok is een eigen keuze (K1).

Voor #144 gelden drie regels.

- Een stap-id verandert niet meer na de merge van het draaiboek.
- Een vervallen id wordt niet opnieuw gebruikt, en een nieuwe stap krijgt het volgende nummer in zijn blok.
- De korte opname dekt DP-1 tot en met DP-5, ML-1 en GW-3, omdat #144 bronwijziging, lagen, quarantaine, lineage en API vraagt.

Vragen komen na 30:00.
Loopt een blok uit, dan kort de presentator in deze volgorde in: eerst GW-4, dan DP-6, dan ML-2.
Die stappen dragen de bronwijziging niet verder.

## 5. Eén bronwijziging door de hele keten

De bronwijziging is `hhs-seed mutate-fte`.
Het commando zet de fte van contract `100042-1` van 0,6 op 1,0 en zet `mutatiedatum` op `now()` (`projects/hhs-hr/src/seed/source.py:18`, `:119`).
Het contract hoort bij medewerker `100042` van afdeling `TEC-ICT` (`projects/hhs-hr/src/seed/generate.py:13`, `:14`, `:25`).

Tijdens de demo verandert er verder niets in de bron.
De foute rijen voor DP-5 staan er al vóór het begin (§7).

| Stap | Waar de wijziging zichtbaar is |
|---|---|
| TL-1 | De plaat noemt contract `100042-1` en de sprong van 0,6 naar 1,0 als rode draad. |
| TL-2 | De bouwblokken staan in de volgorde waarin de wijziging erlangs komt. |
| DP-1 | Goud toont één versie met fte 0,6. |
| DP-2 | De uitvoer meldt fte 1,0 op contract `100042-1` (`projects/hhs-hr/src/seed/source.py:122`). |
| DP-3 | Het run-id van deze run is het spoor voor SB-2, SB-3, SB-4 en ML-2. |
| DP-4 | Brons en zilver tonen twee versies, en goud sluit de oude versie af. |
| DP-5 | Contract `100042-1` staat niet in quarantaine, en drie andere contracten wel. |
| DP-6 | `TEC-ICT`, `TEC` en `DH` hebben elk 0,4 fte meer (`e2e/test_demo.py:198`). |
| GW-1 | De specificatie toont `GET /persons`, de aanroep waarmee GW-3 de wijziging opvraagt. |
| GW-2 | Dezelfde aanroep zonder abonnement geeft de wijziging niet vrij. |
| GW-3 | `changed_since` geeft precies medewerker `100042`, met fte 1,0 (`e2e/test_demo.py:192`). |
| GW-4 | Versie 1 geeft dezelfde medewerker, met de headers van een uitgefaseerde versie. |
| SB-1 | Het CDC-event van contract `100042-1` heeft `_cdc_op` `u` en fte 1,0. |
| SB-2 | Drie logregels dragen het run-id van DP-3, en `max_modified_at` van `gold/hr_employee` is het tijdstip van DP-2. |
| SB-3 | Het bericht op de dead-letter-topic draagt het run-id van DP-3 (ontwerp #98). |
| SB-4 | De CSV met het run-id van DP-3 in de naam bevat medewerker `100042` met fte 1,0 (ontwerp #98). |
| ML-1 | De lineage toont de weg die de wijziging nam, met de laatste run. |
| ML-2 | De runlijst toont de run van DP-3. |

Marquez toont geen rijen en ook niet het run-id van Dagster.
De bridge leidt per asset een eigen run-UUID af (`src/srdp/lineage/openlineage_bridge.py:153`).
De presentator zegt bij ML-1 dus "langs deze weg", en verwijst voor het run-id naar ML-2.

SB-1 volgt een tweede weg uit dezelfde bronwijziging.
CDC stopt nu in zilver, en goud leest de keten op `mutatiedatum` (`docs/reference/keuzes-nu-en-later.md:25`).
De presentator zegt dat hardop, zodat niemand denkt dat de API op CDC draait.

## 6. De stappen

Elke stap in het draaiboek heeft deze velden: tijd, scherm of commando, wat de kijker ziet, wat de presentator zegt, en de terugval.
De tabellen hieronder leggen alles vast behalve de spreektekst.

### 6.1 Regels voor de terugval

1. Een stap krijgt live hooguit 60 seconden herstel.
2. Daarna volgt de terugval uit de tabel, en dan de volgende stap.
3. Faalt ook die, dan toont de presentator het stapbeeld. Dat is een schermafbeelding met de naam `<stap-id>.png` uit de laatste geslaagde doorloop.
4. Valt de hele stack weg, dan toont de presentator de opname van #144, en daarna de stapbeelden van de rest.

De stapbeelden staan buiten de repo, op de machine van de presentator.
Ze bevatten geen tokens en geen inlogschermen.
Zo is er ook een terugval zolang #144 niet klaar is.

### 6.2 Toelichting

| Stap | Scherm of commando | Wat de kijker ziet | Terugval |
|---|---|---|---|
| TL-1 | Presentatie van #144 | De keten van bron tot levering, met contract `100042-1` als rode draad | De tabel uit §4 in het draaiboek |
| TL-2 | Presentatie van #144 | De bouwblokken per usecase en de grenzen van de demo (§9) | De tabel per usecase in het draaiboek |

### 6.3 Dataplatform

| Stap | Scherm of commando | Wat de kijker ziet | Terugval |
|---|---|---|---|
| DP-1 | DuckDB UI, query Q1 | Eén rij: fte 0,6 en `is_current` waar | `https://api.<domein>/catalog/tables/platinum/fte_per_ou/preview?limit=100` als beginstand (`src/srdp/api/main.py:222`) |
| DP-2 | Terminal: `<run> hhs-seed mutate-fte` | De regel `Set fte 1.0 on contract 100042-1.` | Meldt het commando dat de fte niet 0,6 is, dan is de wijziging al gedaan en gaat de demo door bij DP-3 (`projects/hhs-hr/src/seed/source.py:115`) |
| DP-3 | Dagster: start `hhs_hr_chain_job`, en daarna `hhs_hr_cdc_job` voor SB-1 | De assets lopen van brons naar platinum en de run eindigt in `SUCCESS` | Start de job één keer opnieuw, en vertel intussen DP-5 |
| DP-4 | DuckDB UI, query Q2 tot en met Q4 | Twee versies in brons en zilver, en in goud een afgesloten en een actuele versie | Het stapbeeld, want de preview van de API kan niet op één contract filteren (`src/srdp/api/main.py:243`) |
| DP-5 | Dagster: asset `quarantine/hr_employment`, en DuckDB UI met Q5 | De check `no_rejected_rows` waarschuwt, en drie contracten staan er elk met hun regel | `https://api.<domein>/catalog/tables/quarantine/hr_employment/preview` |
| DP-6 | DuckDB UI, query Q6, of het dashboard zodra #145 klaar is | De nieuwe fte op drie niveaus | De preview van `platinum/fte_per_ou`, zoals bij DP-1 |

De drie contracten falen op `fte_missing`, `end_before_start` en `cost_centre_unknown` (`e2e/test_demo.py:37`).
De check heeft severity `WARN` en stopt de keten niet (`projects/hhs-hr/src/etl/quarantine.py:45`).

De twee jobs van DP-3 mogen tegelijk draaien.
Hun schedules starten nu ook op dezelfde minuut (`projects/hhs-hr/src/etl/orchestration.py:46`, `:65`).

De query's staan in het draaiboek om te plakken.

```sql
-- Q1 (DP-1) en Q4 (DP-4)
SELECT contract_id, fte, valid_from, valid_to, is_current
FROM ducklake.gold.hr_contract WHERE contract_id = '100042-1' ORDER BY valid_from;
-- Q2 (DP-4)
SELECT contract_id, fte, mutatiedatum
FROM ducklake.bronze.hr_contract WHERE contract_id = '100042-1' ORDER BY mutatiedatum;
-- Q3 (DP-4)
SELECT employment_id, fte, modified_at
FROM ducklake.silver.hr_employment WHERE employment_id = '100042-1' ORDER BY modified_at;
-- Q5 (DP-5)
SELECT contract_id, rejection_rule FROM ducklake.quarantine.hr_employment ORDER BY contract_id;
-- Q6 (DP-6)
SELECT org_unit_id, org_unit_name, active_employees, total_fte
FROM ducklake.platinum.fte_per_ou WHERE org_unit_id IN ('DH', 'TEC', 'TEC-ICT') ORDER BY hierarchy_level;
-- Q7 (SB-1)
SELECT _cdc_op, contract_id, fte, _kafka_offset
FROM ducklake.bronze.hr_cdc_contract WHERE contract_id = '100042-1' ORDER BY _kafka_offset DESC LIMIT 2;
```

Q7 toont alleen de laatste twee events.
De CDC-topics bewaren ook de events van eerdere repetities, en na een reset bouwt brons opnieuw op uit de volledige stroom (`docs/specs/2026-12-22-issue-102-debezium-cdc-design.md:267`).

### 6.4 API via de gateway

De terminal is voorbereid (§7, VB-8), dus geen commando toont een token of een geheim.
`$GW` is `https://gateway.<domein>`, en `$T0` is een tijdstip na de laatste voorbereidende run.
`call` is `curl` met de CA van de omgeving en zonder voortgangsbalk.

| Stap | Scherm of commando | Wat de kijker ziet | Terugval |
|---|---|---|---|
| GW-1 | `https://portal.<domein>/` | Twee versies van de OEAPI met hun specificatie, zonder login (`docs/demo/api-gateway.md:14`) | Het stapbeeld |
| GW-2 | `call` op `$GW/v2/oeapi/persons`, eerst zonder token en dan met het token van `hhs-demo-norole` | Twee keer 401 van de gateway (`docs/demo/api-gateway.md:43`, `:44`) | Het stapbeeld |
| GW-3 | `call` op `$GW/v2/oeapi/persons?affiliations=employee&changed_since=$T0` met het token van `hhs-demo-client`, door `jq` | Eén medewerker, `100042`, met fte 1,0 | Dezelfde aanroep op `https://api.<domein>/persons`, met de melding dat dit buiten de gateway om gaat (`docs/demo/api-gateway.md:15`) |
| GW-4 | `call` op `$GW/oeapi/persons` met headers, en daarna 65 aanroepen op dezelfde versie | De headers `Deprecation` en `Sunset`, en daarna minstens één 429 (`docs/demo/api-gateway.md:47`, `:65`) | Alleen de headers |

Het `jq`-filter voor GW-3 en GW-4 is als volgt.

```bash
jq '.items[] | {medewerker: .primaryCode.code, naam: .displayName, fte: .ext["x-ceda-hr"].fte}'
```

De veldnamen komen uit `projects/hhs-hr/src/api/models.py:9`, `:50` en `:57`.
De limiet geldt per versie, dus GW-4 gebruikt versie 1 en laat versie 2 vrij voor een herhaling van GW-3.

### 6.5 Servicebus

| Stap | Scherm of commando | Wat de kijker ziet | Terugval |
|---|---|---|---|
| SB-1 | DuckDB UI, query Q7 | Het nieuwste event is een `u` met fte 1,0, en daaronder de `c` met 0,6 | Het stapbeeld |
| SB-2 | Terminal: `<events>` | Drie regels met het run-id van DP-3, één per goudtabel (`docs/demo/kafka-events.md:21`) | De geslaagde tick van `hhs_hr_gold_event_sensor` in Dagster (`projects/hhs-hr/src/etl/event_sensor.py:30`) |
| SB-3 | Terminal: `<run> hhs-uc3-dlq` (ontwerp #98) | Eén bericht met het run-id van DP-3, omdat de ontvanger sinds de voorbereiding stilstaat | Het stapbeeld |
| SB-4 | Terminal: `<run> hhs-uc3 start uc3-sftp-receiver`, `<run> hhs-uc3-replay` en `<run> hhs-uc3-files` (ontwerp #98) | Precies één CSV, met medewerker `100042` en fte 1,0 | Het stapbeeld |

Een nieuwe listener toont ook de regels van eerdere runs, want `hhs-events` volgt de volledige log (`Justfile:209`).
De presentator wijst daarom op het run-id.

SB-3 en SB-4 tonen de storing en het herstel met dezelfde bronwijziging.
Een storing van vóór de demo werkt niet.
Volgens het ontwerp van #98 slaat een replay een ouder event over zodra een nieuwere levering is geslaagd (`docs/specs/2026-12-22-issue-98-uc3-camel-design.md:235`).
De levering faalt na ongeveer 80 seconden (`docs/specs/2026-12-22-issue-98-uc3-camel-design.md:309`), en tussen DP-3 en SB-3 zit een kwartier.

**Zolang #98 open is** vult stap SB-V de drie minuten van SB-3 en SB-4.

| Stap | Scherm of commando | Wat de kijker ziet | Terugval |
|---|---|---|---|
| SB-V | `<run> hhs-kafka stop gold-event-listener`, daarna een ketenrun in Dagster, daarna `<run> hhs-kafka start gold-event-listener` en `<events>` | De drie events van de gemiste run verschijnen alsnog | Zeg wat de proef laat zien en toon het stapbeeld |

Dit is de bestaande proef uit `docs/demo/kafka-events.md:24`.
De bron verandert daarbij niet, dus de regel van één bronwijziging blijft staan.
De presentator zegt erbij dat de CSV-levering, de retries en de replay gepland zijn in #98.

### 6.6 Monitoring en lineage

| Stap | Scherm of commando | Wat de kijker ziet | Terugval |
|---|---|---|---|
| ML-1 | Marquez: dataset `ducklake.gold.hr_contract` in de namespace `ducklake` | De keten van brons naar platinum, en met #98 door tot de CSV | De uitvoer van `<run> hhs-check-lineage` uit de voorbereiding (`Justfile:204`) |
| ML-2 | Dagster: de runlijst en de checks, en het dashboard zodra #147 klaar is | De run van DP-3, de waarschuwing van quarantaine en de groene freshness checks | Het stapbeeld |

## 7. Voorbereiding en reset

### 7.1 Voorbereiding

De tijden zijn relatief ten opzichte van het begin van de demo.
De eerste doorloop meet de echte duur en past de tijden aan.

| Stap | Wanneer | Actie | Klaar als |
|---|---|---|---|
| VB-1 | uiterlijk 2 dagen ervoor | De controles van #89 op de omgeving van de demo | #89 noemt datum en uitkomst |
| VB-2 | T−75 min | `<start>`, `<exclusief>` en `just beelink-status` | De stack draait op de gekozen commit, en geen andere sessie kan hem overnemen |
| VB-3 | T−65 min | `<run> hhs-demo` | Twee keer `6 passed` |
| VB-4 | T−50 min | Zet `hhs_hr_chain_schedule` en `hhs_hr_cdc_schedule` uit in Dagster, en wacht tot geen run meer actief is | Beide schedules staan uit |
| VB-5 | T−45 min | `<run> hhs-seed reset`, `<run> hhs-seed init`, een ketenrun en een CDC-run | Beide runs eindigen in `SUCCESS` |
| VB-6 | T−15 min | `<run> hhs-seed inject-bad`, en daarna een ketenrun en een CDC-run | Q5 toont drie rijen, en Q1 toont één rij met fte 0,6 |
| VB-7 | T−12 min | `<run> hhs-check-lineage` en `<run> hhs-check-kafka-access` | Beide eindigen met exitcode 0 |
| VB-8 | T−10 min | Maak de terminal klaar: de tokens, `$GW`, `$T0` en `call`; open en controleer alle tabs | Een aanroep van GW-3 geeft een lege lijst |
| VB-9 | T−8 min | Pas vanaf #98: controleer de levering van de run van VB-6, en stop de ontvanger met `<run> hhs-uc3 stop uc3-sftp-receiver` | `<run> hhs-uc3-files` toont alleen eerdere bestanden |

De volgorde heeft vier redenen.

- `hhs-demo` wist de demodata en zet de schedules aan het eind terug naar de stand in de code (`docs/demo/beelink-runbook.md:250`, `e2e/stack.py:526`). VB-3 komt dus vóór VB-4 en VB-5.
- Beide schedules draaien elke tien minuten (`projects/hhs-hr/src/etl/orchestration.py:13`). Een tick tussen DP-2 en DP-3 zou de wijziging buiten beeld verwerken.
- Een goud- of platinumtabel kleurt na 30 minuten zonder update rood (`projects/hhs-hr/src/etl/freshness.py:13`). De run van VB-6 ligt daarom 15 minuten voor het begin, en de run van DP-3 ververst de tabellen tot na het einde.
- `$T0` ligt na VB-6, zodat `changed_since` alleen de wijziging van DP-2 geeft.

Vanaf #98 hoort bij VB-5 ook `<run> hhs-uc3-reset`, omdat de levering een eigen stand bijhoudt (`docs/specs/2026-12-22-issue-98-uc3-camel-design.md:414`).

De functies `token` en de scopes voor VB-8 staan in `docs/reference/zitadel-entra.md:106`.
De secrets komen uit `~/.config/srdp-hhs/zitadel-service-accounts.secrets` (`docs/reference/zitadel-entra.md:24`).
Het draaiboek noemt de namen van de keys en nooit de waarden.
De pagina `https://api.<domein>/token` komt niet in beeld, want hij toont een token (`src/srdp/api/main.py:132`).

### 7.2 Reset

| Stap | Wanneer | Actie |
|---|---|---|
| RS-1 | tussen twee doorlopen | Voer VB-5 tot en met VB-9 opnieuw uit |
| RS-2 | na afloop | Zet beide schedules aan, start een ontvanger die nog stilstaat, en geef de stack vrij met `just beelink-release` |
| RS-3 | na de laatste demo via de tunnel | Trek het vertrouwen in de CA in, zoals `docs/demo/beelink-runbook.md:271` beschrijft |

Een reset is altijd nodig, want `mutate-fte` werkt alleen bij fte 0,6 en `inject-bad` alleen als de foute contracten ontbreken (`projects/hhs-hr/src/seed/source.py:115`, `:135`).
De CDC-topics hoeven niet leeg.

## 8. Doorloop en generale repetitie

### 8.1 Twee momenten

| | Doorloop (AC4) | Generale repetitie (AC5) |
|---|---|---|
| Doel | Werkt elke stap die nu gebouwd is? | Past de hele keten in 30 minuten, met spreektekst? |
| Inhoud | Alle stappen behalve SB-3 en SB-4, met SB-V op hun plek | Alle stappen, met SB-3 en SB-4 |
| Omgeving | Beelink | Beelink |
| Wie | Een agent of de presentator | De presentator, hardop |
| Wanneer | Zodra het draaiboek er is | Na de merge van #98 |

Een agent kan de doorloop alleen doen als hij een browser heeft.
Controller-runs hebben die niet, en op de Beelink is de browserkoppeling niet getest (`docs/demo/browserbesturing.md:7`, `:8`).

**Als #98 nog niet klaar is**, gaat de doorloop door en wacht de generale repetitie.
De comment van de doorloop noemt SB-3 en SB-4 dan als "niet uitgevoerd, wacht op #98".
Een doorloop met SB-V telt nooit als generale repetitie, dus AC5 en #148 blijven open.
Moet de demo doorgaan voordat #98 klaar is, dan is SB-V de inhoud van die demo, en blijft AC5 open.

Na de merge van #98 vergelijkt de uitvoerder eerst de recepten en de uitvoer met §6.5 en VB-9.
Die stappen komen nu uit een ontwerp en kunnen in de bouw veranderen.

### 8.2 Meten

De presentator zet in de voorbereide terminal een functie klaar, en roept die aan bij het begin van elke stap.

```bash
stap() { printf '%s\t%s\n' "$(date +%T)" "$1" | tee -a "$STAPLOG"; }
```

`$STAPLOG` is een bestand buiten de repo.
De laatste aanroep is `stap EINDE`.
De duur van een stap is het verschil met de volgende regel.
Bij een doorloop door een agent geldt de duur alleen voor de techniek, en de comment zegt dat.

Per stap legt de uitvoerder vast of de kijker zag wat §6 noemt, en of de terugval nodig was.

### 8.3 Uitkomst

| Uitkomst | Voorwaarde |
|---|---|
| geslaagd | Elke stap toonde wat §6 noemt, zonder terugval, binnen 32 minuten |
| geslaagd met terugval | De demo liep door binnen 32 minuten, en minstens één stap gebruikte de terugval |
| niet geslaagd | De demo stopte, duurde langer dan 32 minuten, of toonde de bronwijziging niet in DP-4, GW-3 of SB-4 |

Voor de doorloop vervalt de voorwaarde op SB-4.
Alleen "geslaagd" en "geslaagd met terugval" voldoen aan AC4 en AC5.
Elke stap met een terugval krijgt een eigen issue of een aanpassing van het draaiboek.
Na "niet geslaagd" volgt een nieuwe doorloop.

### 8.4 Vastleggen

De uitkomst komt als comment op #148, met deze vorm.

```text
Soort: doorloop | generale repetitie
Datum en begintijd:
Omgeving:
Commit van de stack:
Duur voorbereiding / duur demo:
Uitkomst:
Niet uitgevoerd (met issue):

| Stap | Gepland | Echt | Gezien | Terugval | Opmerking |
```

De comment bevat geen tokens, wachtwoorden, IP-adressen of hostnamen van machines.
De resultaten staan niet in het draaiboek, want dat beschrijft alleen hoe de demo loopt.

## 9. Bouwblokken per usecase

Het draaiboek krijgt per usecase een tabel met de bouwblokken, en een lijst van wat de demo niet dekt.
Deze inhoud ligt vast.
De licenties zijn op 23 december 2026 opgevraagd bij de GitHub-API voor de repository van elk product, tenzij de rij iets anders zegt.

| Bouwblok | Usecase | Open source of propriëtair |
|---|---|---|
| Dagster | 1 | open source, Apache 2.0 |
| dlt | 1 | open source, Apache 2.0 |
| DuckDB en DuckLake | 1 | open source, MIT |
| Polars | 1 | open source, MIT |
| PostgreSQL | 1, 2, 3 | open source, PostgreSQL License (de GitHub-API herkent de licentie niet) |
| Marquez en OpenLineage | 1 | open source, Apache 2.0 |
| FastAPI (de OEAPI-router) | 2 | open source, MIT |
| Gravitee APIM, Community Edition | 2 | open source, Apache 2.0; de leverancier heeft ook een betaalde editie die de demo niet gebruikt |
| Apache Kafka | 3 | open source, Apache 2.0 |
| Debezium | 3 | open source, Apache 2.0 |
| Apache Camel | 3 | open source, Apache 2.0; gepland in #98 |
| Zitadel | alle | open source, AGPL 3.0 |
| Traefik en oauth2-proxy | alle | open source, MIT |
| Microsoft Entra ID | alle | propriëtair, alleen als bron van accounts |
| Basisimages van `dhi.io` | alle | dienst van een leverancier met een login; de voorwaarden zoekt de schrijver van het draaiboek op |
| OVHcloud | alleen als omgeving | propriëtaire clouddienst (`docs/reference/keuzes-nu-en-later.md:85`) |

Wat de demo niet dekt, per usecase:

- **Usecase 1:** een echte HR-bron, want de bron is een Postgres-database met fictieve data (`docs/reference/hr-model.md:344`). Verwijderde records komen niet in goud (#150). Een datacatalogus voor data stewards staat in #31, en een rapport voor eindgebruikers in #145.
- **Usecase 2:** een afnemer die zichzelf aanmeldt, want de portal is alleen-lezen en de setup maakt het abonnement (`docs/demo/api-gateway.md:14`, `:27`). Inzicht in gebruik en fouten staat in #147.
- **Usecase 3:** de levering zelf zolang #98 open is, de SOAP-koppeling (#103), een schema registry (#166) en monitoring van berichten (#147).
- **Alle usecases:** hoge beschikbaarheid, back-up en herstel, en scheiding tussen dev, stage en prod, want de demo draait als één stack op één machine (`docs/reference/keuzes-nu-en-later.md:45`).

Bij het schrijven en vlak voor de demo controleert de uitvoerder de status van elk genoemd issue.

## 10. Vorm en onderhoud van het draaiboek

`docs/demo/draaiboek.md` heeft deze delen, in deze volgorde: invulpunten (§3), indeling (§4), voorbereiding (§7.1), de stappen per blok (§6), reset (§7.2), bouwblokken (§9) en het formulier (§8.4).
Het draaiboek is een procedure en volgt dus de strikte schrijfregels uit `.github/instructions/markdown.instructions.md:27`.

Een stap die nog niet gebouwd is, staat erin met het issue waarop hij wacht.
Het issue dat zo'n stap oplevert, werkt de stap in dezelfde pull request bij.
Dat geldt voor #98, #145 en #147.

## 11. Eigen keuzes

| # | Keuze | Reden |
|---|---|---|
| K1 | De verdeling van de tijd binnen elk blok | Het issue geeft alleen bloktijden. De ketenrun en de lagen krijgen de meeste tijd, omdat zij de bronwijziging uitleggen. |
| K2 | `mutate-fte` als enige bronwijziging | Het demoscript bewijst deze wijziging al van goud tot API (`e2e/test_demo.py:172`). `cdc-demo` raakt goud nooit (`projects/hhs-hr/src/seed/source.py:21`). |
| K3 | De foute rijen gaan er vóór de demo in | Quarantaine is dan zichtbaar zonder tweede wijziging en zonder extra run. |
| K4 | De DuckDB UI toont de lagen | Eén bestaand scherm toont zo elke laag, en een query filtert op één contract. De preview van de API kan niet filteren. |
| K5 | Schedules uit tijdens de demo, met de hand in Dagster | Er is geen recept voor. Het ontwerp van #98 voorziet `hhs-uc3-schedule`, en dat vervangt de handmatige stap zodra het bestaat. |
| K6 | De storing van usecase 3 gebruikt de live wijziging | Eén wijziging toont dan de fout, de dead-letter-topic en het herstel. Een voorbereide storing wordt door het watermerk overgeslagen. |
| K7 | SB-V als invulling zolang #98 open is | De proef bestaat, is beschreven en vraagt geen tweede bronwijziging. |
| K8 | Stapbeelden als tweede terugval | #144 wacht op dit draaiboek, dus de doorloop heeft zijn opname nog niet. |
| K9 | De grens van 32 minuten | Het issue zegt "ongeveer 30 minuten". Twee minuten is de ruimte die inkorten volgens §4 kan opvangen. |
| K10 | Uitkomsten op #148 en niet in de repo | AC4 en AC5 vragen het in het issue, en het draaiboek blijft zo herbruikbaar. |

## 12. Nog te bevestigen in de eerste doorloop

- De namen van knoppen en menu's in Dagster, Marquez en de portal. Het draaiboek neemt ze over van het scherm.
- Of de DuckDB UI laadt zonder internettoegang vanuit de stack.
- De duur van een CDC-run, van de sensoren en van `beelink-run` in SB-V, dat binnen drie minuten moet passen.
- Of Marquez de keten van brons tot platinum in één beeld toont.
- Of 65 aanroepen in GW-4 binnen één minuut klaar zijn.
- De geldigheidsduur van de tokens uit VB-8. Is die korter dan de demo, dan haalt de presentator vlak voor GW-2 nieuwe tokens op.

## 13. Acceptatiecriteria

| # | Criterium uit #148 | Onderdeel | Bewijs |
|---|---|---|---|
| AC1 | Per stap de tijd, het scherm of commando, wat de kijker ziet en de terugval | §4 en §6 | Elke stap-id uit §4 staat in het draaiboek met alle velden gevuld |
| AC2 | Per usecase de bouwblokken, open source of propriëtair, en wat de demo niet dekt | §9 | De tabellen in het draaiboek |
| AC3 | Eén bronwijziging loopt zichtbaar door alle stappen | §5 | Elke stap-id heeft een rij in de tabel van §5, en de doorloop vinkt "gezien" aan |
| AC4 | Datum, omgeving, duur en uitkomst van een doorloop van de stappen die nu werken | §8 | Een comment op #148 volgens §8.4 met soort "doorloop" |
| AC5 | Datum, duur en uitkomst van een generale repetitie van de hele keten, met usecase 3 (#98) | §8.1 en §8.3 | Een comment volgens §8.4 met soort "generale repetitie", na de merge van #98 |

De pull request met het draaiboek bewijst AC1 en AC2, en het ontwerp van AC3.
De doorloop bewijst AC4 en de zichtbaarheid van AC3 voor de gebouwde stappen.
#148 sluit pas als AC5 bewezen is.
