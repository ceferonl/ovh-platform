# Ontwerp: platen en tekst van de ontsluitingslaag tussen bron en platform (#157)

Status: ontwerp, 2026-12-23.
Issue: #157, milestone Pad D.
Bouwt voort op [#102](2026-12-22-issue-102-debezium-cdc-design.md), [#103](2026-12-22-issue-103-soap-koppeling-design.md) en [#150](2026-12-23-issue-150-cdc-silver-naar-gold-design.md).
Regelnummers gelden voor commit `9fb65dd`.
Python-bestanden zonder map staan in `projects/hhs-hr/src/etl/`.
"PR #216" verwijst naar de open pull request van #98 op commit `04f29d3`, en die code staat niet op `main`.

## 1. Doel

Elke bron heeft een laag nodig die haar uitleest of haar berichten ontvangt, de stand bijhoudt en de data doorgeeft.
Deze spec noemt dat de ontsluitingslaag.
De bouwer van #157 maakt één pagina met vijf platen, een tekst per stroom, antwoorden op de vragen van het issue en een beslistabel.
Een test bewaakt dat geen pijl een bron rechtstreeks met het lakehouse of de gateway verbindt.

De antwoorden in §3 en §4 zijn voorlopig.
De bouwer controleert ze opnieuw tegen `main` op het moment van de bouw, vooral als #216 dan gemerged is.

### Begrippen

| Begrip | Betekenis in deze spec |
|:---|:---|
| Ontsluitingslaag | De onderdelen die een bron uitlezen of haar berichten ontvangen: Debezium, dlt en de ontvangende Camel-routes. |
| Integratieplatform | De ontsluitingslaag, de servicebus, de gateway en de Camel-routes die aan afnemers leveren. |
| Servicebus | Kafka met zijn topics. |
| Lakehouse | De lagen Bronze tot en met Platinum in DuckLake, met Dagster als orkestratie. |
| Pad A en pad D | Pad A leest de bron met dlt. Pad D leest haar met Debezium en Kafka. `HR_CDC_BOOTSTRAP_SERVERS` kiest het pad (`definitions.py:63-66`). |

De status van een onderdeel heeft drie waarden.
"Gebouwd" betekent dat de code op `main` staat, en de tekst noemt het als een test ontbreekt.
"Deels gebouwd" betekent dat een deel van de keten op `main` staat, en de tekst noemt welk deel ontbreekt.
"Niet gebouwd" geldt voor al het andere, ook voor code in een open pull request.

## 2. Wat er nu is

### 2.1 Gebouwde stromen

| Stroom | Status | Code | Test |
|:---|:---|:---|:---|
| Database via Debezium en Kafka naar Bronze (pad D) | gebouwd | `deploy/docker/hhs-kafka-connect/start.sh:36-52`, `cdc.py:312-327`, `:335-368` | `tests/projects/hhs_hr/etl/test_cdc_assets.py:63` |
| Bronze tot en met Gold, ODS en Platinum (pad D) | gebouwd | `definitions.py:43-52`, `:68` | `tests/projects/hhs_hr/etl/test_cdc_chain.py:90`, `:107` |
| Database via dlt naar Bronze (pad A) | gebouwd | `ingest.py:105-130`, `:174-204` | `tests/projects/hhs_hr/etl/test_ingest.py:97`, `:109` |
| SOAP via Camel naar Kafka | deels gebouwd: geen afnemer en geen weg naar Bronze | `integration/camel/src/main/resources/routes/soap-contractmutatie.camel.yaml:3-80` | `integration/camel/src/test/java/nl/hhs/integration/soap/SoapRouteTest.java:199` |
| Gold naar de ODS, de OEAPI-router en de gateway | gebouwd | `gold_ods.py:81-119`, `projects/hhs-hr/src/api/oeapi.py:180-237`, `scripts/gravitee_setup.py:28`, `:145-149` | `tests/projects/hhs_hr/etl/test_gold_ods.py:109`, `tests/projects/hhs_hr/api/test_ods.py:47`, `tests/deploy/test_gravitee_setup.py:204` |
| Goudevent op Kafka na een geslaagde run | gebouwd, met een listener die alleen logt | `event_sensor.py:190-212`, `event_listener.py:72-94` | `tests/projects/hhs_hr/etl/test_event_sensor.py:150` |
| Goudevent naar een CSV op SFTP | niet gebouwd op `main`, wel in PR #216 | `integration/uc3/` in PR #216 | in PR #216 |
| Platinum naar het HR-rapport | gebouwd | `platinum.py:73-82`, `projects/hhs-hr/src/report/data.py:15-16`, `:75-87` | `tests/projects/hhs_hr/report/test_data_ducklake.py:26` |

Geen dienst op `main` leest het topic `srdp.hr.contract.changed` als afnemer.
De ACL's geven alleen `camel-soap` schrijfrecht op dat topic (`deploy/docker/hhs-kafka-init.sh:55-58`).
Een ontvanger voor een webhook, een ophaalroute voor een SaaS-API en een landing zone voor bestanden bestaan niet.
`docs/02-platform-overview.md:165` noemt de landing zone ook als niet gebouwd.

### 2.2 Bestaande platen

De repo gebruikt drie vormen.

| Vorm | Plaats | Gebruik |
|:---|:---|:---|
| Mermaid in Markdown | `docs/02-platform-overview.md`, `docs/04-architecture.md`, `docs/adr/0017-core-platform-and-reference-deployments.md`, `projects/cbs-example/README.md` | platen in de tekst, en `zensical.toml:73-77` zet ze om op de docs-site |
| LikeC4 | `architecture/src/*.c4` | het model van het doelontwerp van SRDP, met `just c4-validate` in de CI |
| Afbeelding | `docs/images/architecture.png` | een export zonder bronpijl |

De HHs-documenten bevatten nog geen getekende plaat van de keten.
Ze beschrijven stromen met tekstblokken in de specs.
De presentatie van #144 bestaat nog niet in de repo.
Platen buiten de repo zijn voor deze spec niet bekeken.

### 2.3 Platen en teksten die moeten veranderen

| Plaats | Wat er nu staat | Actie in #157 |
|:---|:---|:---|
| `docs/02-platform-overview.md:153` | een pijl van de bronnen naar het blok met Traefik, "push via platform API" | de pijl loopt via een nieuw blok voor de ontsluitingslaag |
| `docs/02-platform-overview.md:154` | een pijl van de bronnen naar de diensten, "direct pull, validated" | dezelfde aanpassing |
| `docs/02-platform-overview.md:158-160` | een Dagster-asset mag zelf data ophalen | één zin erbij: het ophalende deel van zo'n asset vervult de rol van de ontsluitingslaag |
| `docs/reference/keuzes-nu-en-later.md:34` | "Uit te werken in #157" | verwijzing naar de nieuwe pagina, met de status uit §2.1 |
| `docs/reference/keuzes-nu-en-later.md:118` | Camel is "gepland in #98" | Camel draait sinds #103 voor SOAP, en de levering volgt in #98 |
| `docs/demo/draaiboek.md:129-130`, `:381`, `:471`, `:607` | CDC stopt in Silver en verwijderde records komen niet in Gold | de stroom loopt sinds #150 door tot Gold en de API, en de rij op `:381` vervalt |
| `tests/docs/test_draaiboek.py:354` | `test_required_spoken_lines` eist het woord "zilver" in de gesproken tekst van SB-1 | de assertie eist "goud", omdat de nieuwe tekst van SB-1 zegt dat CDC doorloopt tot Gold *(eigen keuze na spec-review, r1-f1)* |

De volgende platen tekenen ook een directe pijl en blijven staan.

| Plaats | Reden |
|:---|:---|
| `architecture/src/model.c4:483-497`, `:531`, `:536` en `architecture/src/dynamic.views.c4:20-48` | Dit model beschrijft het doelontwerp van SRDP. ADR-0004 en ADR-0012 staan daarin ophalen vanuit een Dagster-asset toe. Een wijziging hoort bij die ADR's (K7). |
| `projects/cbs-example/README.md:161`, `:215` | Dit voorbeeldproject heeft geen integratieplatform. Het asset haalt de data zelf op. |

De oude specs blijven ook staan, omdat ze het ontwerp van hun eigen moment vastleggen.

De tabel in `docs/demo/draaiboek.md:371-381` noemt meer gevolgen van #150, zoals de vervallen CDC-job en andere query's.
Die stappen vallen buiten #157, want ze vragen een nieuwe doorloop van de demo.
Ze staan nu verouderd op `main`, en #148 is gesloten.
Er is dus een eigen issue voor nodig.
De bouwer van #157 opent dat issue en verwijst ernaar onder de tabel in het draaiboek *(eigen keuze na spec-review, r1-f7)*.

## 3. Voorlopige antwoorden op de vijf vragen

### 3.1 Welk onderdeel ontsluit welk type bron?

| Type bron | Onderdeel | Status | Bewijs of grens |
|:---|:---|:---|:---|
| Database met toegang tot het wijzigingslog | Debezium in Kafka Connect | gebouwd | `deploy/docker/hhs-kafka-connect/start.sh:36-52` leest drie tabellen van de HR-bron |
| Database zonder die toegang | dlt met een cursor op een wijzigingskolom | gebouwd | `ingest.py:105-130`. Een DELETE blijft onzichtbaar, en een UPDATE zonder nieuwe `mutatiedatum` ook |
| SOAP/XML dat de bron zelf stuurt | een ontvangende Camel-route | deels gebouwd | de route controleert en vertaalt het bericht, en Bronze krijgt het nog niet |
| SaaS met een API om op te halen | dlt in een Dagster-asset als alleen het lakehouse de data nodig heeft, en anders een Camel-route die naar Kafka publiceert | niet gebouwd | ADR-0012 noemt dlt-connectors voor API's en SaaS (`docs/adr/0012-dlt-alongside-dagster.md:14`), en de repo test er geen |
| SaaS met een webhook of event-API | een ontvangende Camel-route, met dezelfde opbouw als SOAP | niet gebouwd | alleen de SOAP-route bestaat |
| Bestanden | dezelfde regel als bij een SaaS-API | niet gebouwd | de landing zone van ADR-0004 bestaat niet |

De demobron is Postgres, en een echt HR-systeem kan er anders uitzien.
`docs/reference/hr-model.md:393-401` beschrijft HR2Day als SaaS met een REST-API en een event-API.
Het bestand noemt geen toegang tot het databaselog, en zonder die toegang valt Debezium af.
De tekst zegt daarom expliciet dat de Debezium-stroom van de demo geen bewijs is voor een koppeling met HR2Day.

### 3.2 Wie houdt de stand per bron bij, en wat gebeurt er na een storing?

| Schakel | Waar de stand staat | Na een storing | Status en bewijs |
|:---|:---|:---|:---|
| Bron naar Debezium | het replicatieslot `hr_cdc` in de bron, en het topic `hr-cdc.connect-offsets` | Debezium leest verder vanaf de laatste stand. Houdt het slot meer dan 1 GB WAL vast, dan vervalt het. De connector faalt dan, en de healthcheck van `srdp-kafka-connect` wordt `unhealthy`. Het herstel is handwerk: een beheerder verwijdert het slot en start de stack opnieuw, en daarna maakt Debezium een nieuw slot en een nieuwe snapshot. Een rij die tijdens de storing verdween, krijgt geen DELETE-event en blijft in Silver, Gold en de API actueel. | gebouwd, met handmatig herstel en zonder test daarop: `start.sh:18-24`, `:47-49`, `deploy/docker/docker-compose.hhs.yml:43-46`. Het herstel staat in `docs/demo/beelink-runbook.md` onder "Een vervallen slot" |
| Kafka naar Bronze | de volgende offset per partitie in de resource-state van dlt | de volgende run leest vanaf die offset. De consumer legt zelf geen offset vast in Kafka | gebouwd: `cdc.py:237-238`, `:318-325`, `tests/projects/hhs_hr/etl/test_cdc_assets.py:98` |
| Bron naar Bronze met dlt | de hoogste geladen `mutatiedatum` in de state van dlt | de volgende run vraagt alleen nieuwere rijen op | gebouwd: `ingest.py:85-102`, `:121-128`, `tests/projects/hhs_hr/etl/test_ingest.py:97` |
| SOAP naar Kafka | Camel bewaart geen stand | de afzender krijgt een fout en moet het bericht opnieuw sturen. Camel bevestigt pas na de schrijfactie op Kafka. Een dubbel bericht houdt dezelfde `ce_id`. Ontdubbelen door de afnemer is niet gebouwd, want er is geen afnemer *(eigen keuze na spec-review, r1-f8)* | gebouwd tot en met Kafka: `soap-contractmutatie.camel.yaml:69-74`, `SoapRouteTest.java:304`. `tests/integration/test_soap_contractmutatie.py:370` dekt de uitval van Kafka, en draait alleen tegen een stack |
| Goudevent naar de listener | de offset van de consumer group `gold-event-listener` in Kafka | de listener haalt gemiste events in, zolang het topic ze bewaart: zeven dagen of 64 MiB | gebouwd: `event_listener.py:64-66`, `:94`, `hhs-kafka-init.sh:35-37` |
| Goudevent naar CSV | een watermerk en een leverrij in de database `uc3` | vijf pogingen, daarna de dead-letter-topic en een replay | niet gebouwd op `main`, wel in PR #216 |

`start.sh` staat in `deploy/docker/hhs-kafka-connect/` en `hhs-kafka-init.sh` in `deploy/docker/`.

De CDC-topics bewaren hun berichten zonder tijdslimiet (`hhs-kafka-init.sh:24-29`).
Die bewaartijd is een voorwaarde voor het herstel, want de lezer begint bij het oudste bericht als zijn offset niet meer bestaat (`cdc.py:281`).
Met een kortere bewaartijd kan een lange storing dus stil berichten kosten.

### 3.3 Hoe gaat één wijziging naar Bronze en naar de servicebus?

De ontsluitingslaag leest de bron één keer en publiceert op Kafka.
Bronze en elke andere afnemer lezen daarna het topic, elk met een eigen stand.
Een extra afnemer belast de bron dus niet.
Alle afnemers krijgen hetzelfde bericht, elk in hun eigen tempo.

| Onderdeel | Status | Bewijs |
|:---|:---|:---|
| Eén lezer op de bron in pad D | gebouwd | in pad D bestaan de assets `bronze.hr_<tabel>` van dlt niet: `definitions.py:63-66`, `tests/projects/hhs_hr/etl/test_definitions.py:99` |
| Bronze leest het topic en Dagster blijft de enige schrijver | gebouwd | `cdc.py:335-368` |
| Een tweede afnemer op een CDC-topic | niet gebouwd | alleen `cdc-reader` in groep `hr-cdc-bronze` heeft leesrecht, naast Kafka Connect en de beheerder: `hhs-kafka-init.sh:44-48` |
| Een signaal op de servicebus na verwerking in Gold | gebouwd | het event heeft zes velden over de tabel en geen rijen: `events.py:66-76` |
| Een bericht van Camel naar Bronze | niet gebouwd | geen asset leest `srdp.hr.contract.changed` |

De wijziging van een databasebron gaat in de demo dus één keer naar Kafka, en van daar alleen naar Bronze.
De servicebus krijgt pas na de ketenrun een signaal.
Het antwoord krijgt daarom de status "deels gebouwd".

Het ontwerp voor inkomende berichten van Camel is een landing-topic per bron.
Camel schrijft daar het ontvangen bericht, en Dagster laadt het naar Bronze.
Zo blijft Dagster de enige schrijver.
De milestone verbiedt schrijfrechten op Bronze voor de integratielaag, en noemt het landing-topic als nog niet vastgelegd.
Het topic `srdp.hr.contract.changed` is daar niet geschikt voor, omdat het de vertaalde vorm bevat en berichten hooguit zeven dagen bewaart (`hhs-kafka-init.sh:40`).

Een CDC-topic bevat de tabelvorm van de bron.
Een afnemer van de servicebus hoort een canoniek bericht te krijgen, zodat een wijziging in de brontabel hem niet raakt.
Dat vraagt een vertalende Camel-route tussen het CDC-topic en een canoniek topic, en die is niet gebouwd.

### 3.4 Hoort batch-ingestie met dlt bij de ontsluitingslaag of bij het lakehouse?

dlt heeft in deze repo twee taken.

| Taak | Hoort bij | Code |
|:---|:---|:---|
| De bron uitlezen en de cursor bijhouden (pad A) | de ontsluitingslaag | `ingest.py:105-130` |
| Berichten van Kafka naar Bronze laden (pad D) | het lakehouse | `cdc.py:312-368` |

De rol bepaalt de plek in de plaat, en de plek waar de code draait bepaalt het beheer.
Beide taken draaien in Dagster, want ADR-0012 staat dlt alleen toe als bibliotheek in een Dagster-asset (`docs/adr/0012-dlt-alongside-dagster.md:40`).
De plaat tekent het uitlezen met dlt daarom in de ontsluitingslaag, met het bijschrift "draait in Dagster".

Uitlezen met dlt levert de data alleen aan het lakehouse.
Vraagt later ook een andere afnemer om dezelfde bron, dan verhuist het uitlezen naar een onderdeel dat op Kafka publiceert.
Zo blijft de regel gelden dat elke bron één lezer heeft.

### 3.5 Wanneer gaat een koppeling via het lakehouse, en wanneer direct?

Via het lakehouse is de standaard.
De afnemer krijgt dan gecontroleerde data met historie, en de koppeling verschijnt in de lineage van Dagster en Marquez.
De keten draait elke tien minuten (`orchestration.py:10`, `:31`), dus een wijziging kan ruim tien minuten onderweg zijn.

Direct past als aan alle drie de voorwaarden is voldaan:

1. De afnemer heeft de wijziging sneller nodig dan de ketenrun haar levert.
2. Eén bericht uit één bron is genoeg, zonder historie of samenhang met andere tabellen.
3. De ontsluitingslaag kan het bericht zelf controleren, bijvoorbeeld tegen een XSD.

Een directe koppeling loopt ook via de ontsluitingslaag en de servicebus.
De SOAP-route laat het eerste deel zien, en een afnemer ontbreekt nog.
Een synchrone aanroep van een bron via de gateway is niet gebouwd, want de gateway kent alleen de OEAPI-router als achterliggende dienst (`scripts/gravitee_setup.py:28`, `:149`).

## 4. Bij welk onderdeel hoort de laag, en wie levert en beheert haar?

De ontsluitingslaag hoort bij het integratieplatform.
Naast het lakehouse bedient zij ook de servicebus en directe afnemers, en haar onderdelen delen Kafka en Camel met de rest van het integratieplatform.

Het lakehouse heeft de laag als eerste nodig, en dat bepaalt alleen de volgorde van levering.
Vraagt de eerste bron om Debezium of Camel, dan komt met die bron ook het eerste deel van het integratieplatform mee.

| Onderdeel | Hoort bij | Levert en beheert | In de demo |
|:---|:---|:---|:---|
| Debezium en Kafka Connect | ontsluitingslaag | team integratieplatform | `deploy/docker/docker-compose.pad-d.yml:232-262` |
| Ontvangende Camel-routes | ontsluitingslaag | team integratieplatform | `deploy/docker/docker-compose.pad-d.yml:293-311` |
| Uitlezen met dlt | ontsluitingslaag, met uitvoering in Dagster | team dataplatform, volgens de regels van de laag | `ingest.py` |
| Kafka, gateway en leverende Camel-routes | integratieplatform | team integratieplatform | broker in `deploy/docker/docker-compose.hhs.yml:111-163`, gateway in de overlay van pad D |
| Laden van Kafka naar Bronze | lakehouse | team dataplatform | `cdc.py` |
| Replicatierol, publicatie en leesrechten in de bron | bron | eigenaar van de bron, op verzoek van het team integratieplatform | `deploy/docker/hhs-cdc-source.sql:6-12` |

Het topic is de grens tussen de twee teams.
Het team integratieplatform staat in voor de berichten op het topic, en het team dataplatform voor alles wat er vanaf Bronze mee gebeurt.
Een instelling zonder integratieplatform kan beginnen met dlt in Dagster, en valt dan onder de derde rij.

De demo kent geen teams.
Alle onderdelen staan in één repo en draaien in één Compose-stack, dus de demo bewijst deze verdeling niet.
Het ontwerp van #104 geeft de integratielaag in productie een eigen cluster per omgeving, en dat past bij deze verdeling.
Waar Debezium in productie draait, blijft open in #105.

## 5. De pagina

De nieuwe pagina is `docs/reference/ontsluitingslaag.md`, in het Nederlands.
Zij heeft deze opbouw:

1. Wat de laag is, bij welk onderdeel zij hoort en wie haar levert (§4).
2. De overzichtsplaat met de legenda.
3. Per stroom een plaat, een tekst van hoogstens vijftien regels en de status.
4. De vijf vragen, elk als eigen kop met antwoord, status en bewijs (§3).
5. De beslistabel (§6).
6. Wat niet gebouwd is, als lijst met het issue als dat bestaat.

De pagina verwijst naar code met een pad en een naam van een functie, test of route, zonder regelnummer.
Paden zijn volledig vanaf de root van de repo.
Code die alleen in een open pull request staat, krijgt het nummer van de pull request en geen pad.
Een regelnummer veroudert bij elke wijziging, en een naam laat zich controleren.

### 5.1 De platen

Alle platen zijn Mermaid-blokken (`flowchart LR`) in de pagina zelf.
De tekst in het blok is de bewerkbare bron, dus er komt geen los tekenbestand en geen export.

| Plaat | Inhoud |
|:---|:---|
| P1 Overzicht | bronnen, ontsluitingslaag, servicebus, lakehouse, ODS, gateway en afnemers |
| P2 Via het lakehouse | HR-bron, Debezium, CDC-topic, laden, Bronze, Silver, quarantaine en Gold, met pad A via dlt als tweede weg |
| P3 Direct | SOAP-afzender, Camel met zijn controles, `srdp.hr.contract.changed`, de dead-letter-topic, en gestreept een afnemer, een webhook en het landing-topic naar Bronze |
| P4 Van Gold naar de API | Gold, `gold_ods`, ODS, OEAPI-router, Gravitee en de API-afnemer, en het goudevent met de levering uit PR #216 |
| P5 Van Platinum naar rapportage | Gold, `platinum.fte_per_ou`, het HR-rapport in Streamlit en de lezer in de browser |

P1 bevat in elk geval deze pijlen.

| Van | Naar | Lijn |
|:---|:---|:---|
| database | Debezium | doorgetrokken |
| database | dlt | doorgetrokken, bijschrift "pad A" |
| SOAP-afzender | Camel | doorgetrokken |
| SaaS | dlt en Camel | gestreept |
| bestanden | dlt en Camel | gestreept |
| Debezium en Camel | Kafka | doorgetrokken |
| Kafka | Bronze | doorgetrokken, bijschrift "CDC, geladen door Dagster" |
| dlt | Bronze | doorgetrokken, bijschrift "pad A" |
| Camel | gateway | gestreept |
| Bronze, Silver, Gold, Platinum | de volgende laag | doorgetrokken |
| Gold | Kafka | doorgetrokken, bijschrift "goudevent" |
| Gold | ODS | doorgetrokken |
| ODS | OEAPI-router | doorgetrokken |
| OEAPI-router | gateway | doorgetrokken |
| gateway | API-afnemer | doorgetrokken |
| Kafka | levering (Camel) | gestreept zolang #98 open is |
| gateway | levering (Camel) | gestreept zolang #98 open is |
| levering (Camel) | SFTP-ontvanger | gestreept zolang #98 open is |
| Platinum | HR-rapport | doorgetrokken |

### 5.2 Tekenregels

- Een pijl volgt de richting van de data, ook als de ontvanger de data ophaalt.
- Een doorgetrokken lijn is gebouwd, en een gestreepte lijn is niet gebouwd. Een stroom die deels gebouwd is, heeft beide soorten lijnen.
- Pad A en pad D draaien nooit tegelijk. De legenda van P1 en P2 zegt dat.
- De legenda is Markdown-tekst direct onder het Mermaid-blok, en geen node in het blok *(eigen keuze na spec-review, r1-f5)*.
- Elke pijl staat op een eigen regel, met één begin en één einde. De ketting `a --> b --> c` en het teken `&` zijn niet toegestaan.
- Een pijl heeft een van vier vormen: `a --> b`, `a -- "tekst" --> b`, `a -.-> b` of `a -. "tekst" .-> b`. Andere Mermaid-verbindingen, zoals `---`, `<-->`, `==>`, `--o`, `--x` en `-->|tekst|`, zijn niet toegestaan *(eigen keuze na spec-review, r1-f3)*.
- Elke node-id begint met de afkorting van zijn groep uit de tabel hieronder.

| Groep | Prefix |
|:---|:---|
| bron | `src_` |
| ontsluitingslaag | `con_` |
| servicebus | `bus_` |
| lakehouse | `lh_` |
| ODS | `ods_` |
| OEAPI-router | `api_` |
| gateway | `gw_` |
| levering met Camel | `out_` |
| rapportage, zoals het HR-rapport in Streamlit | `rpt_` |
| afnemer | `dst_` |

### 5.3 De controle

`tests/docs/test_ontsluitingslaag.py` leest de Mermaid-blokken met een reguliere expressie en draait mee met de bestaande testsuite.
Een extra afhankelijkheid is niet nodig.

| Controle | Faalt als |
|:---|:---|
| Vorm | een regel met een pijl niet aan de tekenregels voldoet, of een node een onbekende prefix heeft. Een regel in een Mermaid-blok heeft een pijl als zij buiten aanhalingstekens `--`, `==`, `-.`, `<-` of `~~~` bevat |
| Bronpijl | een pijl vanaf `src_` ergens anders uitkomt dan bij `con_` |
| Terugweg | een pijl uitkomt bij `src_` |
| Volledigheid | P1 een van de groepen `src_`, `con_`, `bus_`, `lh_`, `ods_`, `gw_` of `dst_` mist, of de pagina geen vijf platen heeft |
| Platformoverzicht | in `docs/02-platform-overview.md` een pijl vanaf `sources` ergens anders uitkomt dan bij het nieuwe blok `access`, of zo'n pijl ontbreekt *(eigen keuze na spec-review, r1-f6)* |
| Verwijzingen | een bestandspad in de pagina niet bestaat. Een bestandspad is een token tussen backticks dat een `/` bevat, zodat topic- en assetnamen zoals `srdp.hr.contract.changed` buiten de controle vallen |
| Stromen | een van de vier koppen van de stromen ontbreekt, of er geen plaat onder staat |
| Vragen | een van de vijf vraagkoppen ontbreekt, of er onder de kop geen regel staat die begint met `Status:`, of er onder de kop geen bestaand pad staat |
| Beslistabel | de tabel minder dan elf rijen heeft, andere kolommen heeft dan §6, of een lege cel bevat |
| Zelftest | de controle een ingebouwd fout voorbeeld goedkeurt: `src_` naar `lh_`, `src_` naar `gw_`, een ketting, een pijl met `&`, en de vormen `---`, `<-->`, `==>` en `-->|tekst|` |

De vormcontrole maakt de bronpijlcontrole betrouwbaar.
Zonder haar zou een pijl in een andere notatie ongezien blijven.

Een prototype van de reguliere expressie herkende op `9fb65dd` elke pijlregel in de drie platen van `docs/02-platform-overview.md`, en vond daar de twee directe pijlen.

De test controleert de richting en de vorm.
Of een plaat klopt met de code, en of Mermaid haar foutloos tekent, controleert de bouwer met de hand (§7).

## 6. Opzet van de beslistabel

De tabel heeft de kolommen "Type koppeling", "Stroom", "Onderdeel van de ontsluitingslaag", "Waarom" en "Status".
Voor de tabel staan de drie voorwaarden van §3.5.
De bouwer neemt minstens deze rijen over.

| Type koppeling | Stroom | Onderdeel van de ontsluitingslaag | Waarom | Status |
|:---|:---|:---|:---|:---|
| Database naar rapportage of analyse | via het lakehouse | Debezium | historie, controles en ook verwijderde rijen | gebouwd |
| Database zonder toegang tot het log | via het lakehouse | dlt op een wijzigingskolom | weinig onderdelen, en verwijderde rijen ontbreken | gebouwd |
| SaaS-API, alleen voor het lakehouse | via het lakehouse | dlt in Dagster | geen berichtenverkeer nodig | niet gebouwd |
| SaaS-API of bestand, met meer afnemers | landing-topic naar Bronze, en ook direct onder de voorwaarden van §3.5 | Camel | één lezer op de bron | niet gebouwd |
| Bestand, alleen voor het lakehouse | via het lakehouse | dlt in Dagster | een batch past bij de ketenrun | niet gebouwd |
| Webhook of event-API | landing-topic naar Bronze, en ook direct onder de voorwaarden van §3.5 | Camel | de bron stuurt zelf, en een ontvanger moet altijd klaarstaan | niet gebouwd |
| SOAP/XML van een ander systeem | landing-topic naar Bronze, en ook direct onder de voorwaarden van §3.5 | Camel | controle van XSD en handtekening bij ontvangst | deels gebouwd: tot en met het topic met het vertaalde bericht |
| Afnemer vraagt de actuele stand op | van Gold naar de API | die van de bron | gecontroleerde data, los van de bron en de analytische keten | gebouwd |
| Afnemer krijgt een bestand na een wijziging | goudevent, daarna de API en een levering | die van de bron | de afnemer hoeft niets op te vragen | niet gebouwd, PR #216 |
| Rapport of dashboard | van Platinum naar rapportage | die van de bron | één berekening voor alle rapporten | gebouwd |
| Combinatie van bronnen | via het lakehouse | per bron | de samenhang ontstaat pas in Silver en Gold | niet gebouwd, de demo heeft één bron |

## 7. Acceptatiecriteria

| Criterium | Onderdeel | Bewijs |
|:---|:---|:---|
| Eén overzichtsplaat toont bronnen, ontsluitingslaag, lakehouse, ODS, gateway, servicebus en afnemers, zonder directe pijl van een bron naar het lakehouse of de gateway | P1 (§5.1) | `uv run pytest tests/docs/test_ontsluitingslaag.py`: de controles volledigheid, vorm en bronpijl |
| Per stroom is er een plaat en een tekst | P2 tot en met P5 | dezelfde test, controle stromen. De bouwer controleert de tekst met de hand |
| De tekst beantwoordt de vijf vragen met een verwijzing naar code of test, en noemt wat niet gebouwd is | sectie 4 en 6 van de pagina | dezelfde test, controles vragen en verwijzingen. De bouwer vergelijkt elke bewering met de code en noemt in de pull request de commit waarop dat gebeurde |
| Een beslistabel zegt per type koppeling welke stroom past en waarom | sectie 5 van de pagina | dezelfde test, controle beslistabel |
| De platen staan als bewerkbare bron in de repo | Mermaid in de pagina | `grep -c '```mermaid' docs/reference/ontsluitingslaag.md` geeft `5` |

De extra vraag uit de comment van 2026-12-22 heeft geen eigen criterium in het issue.
Het bewijs is de eerste sectie van de pagina, met de tabel van §4.

De bouwer opent de pagina op GitHub op de branch en controleert dat alle vijf platen en de aangepaste plaat in `docs/02-platform-overview.md` zonder foutmelding verschijnen.
De pull request noemt die controle.

## 8. Andere bestanden

- `docs/02-platform-overview.md`, `docs/reference/keuzes-nu-en-later.md` en `docs/demo/draaiboek.md` volgens §2.3. De bouwer draait daarna ook `uv run pytest tests/docs/`.
- `tests/docs/test_draaiboek.py`: de assertie op SB-1 in `test_required_spoken_lines` volgens §2.3.
- `CLAUDE.md`: een regel voor de nieuwe pagina bij de referenties.
- `DEMO-CHANGES.md`: een rij voor de pagina met de test, en een rij voor `docs/02-platform-overview.md`, omdat dat een SRDP-bestand is.
- `zensical.toml` verandert niet, want de andere pagina's in `docs/reference/` staan ook niet in de navigatie.

## 9. Volgorde ten opzichte van #216

De bouw van #157 hoeft niet op #216 te wachten.
Is #216 bij de bouw gemerged, dan zijn de lijnen van de levering doorgetrokken en verwijst de tekst naar de code op `main`.
Is #216 nog open, dan blijven de lijnen gestreept en noemt de tekst #98.
In dat geval werkt de pull request die als laatste merget de pagina bij.
De bouwer van #157 zet daarom een comment op PR #216 met de pagina, de gestreepte lijnen en de rij van de beslistabel die dan veranderen *(eigen keuze na spec-review, r1-f4)*.

## 10. Buiten scope

- Nieuwe koppelingen of topics, zoals een SaaS-connector, een webhook, een landing zone, een landing-topic of een tweede afnemer op de CDC-topics.
- Wijzigingen aan Debezium, dlt, Camel, Kafka, de gateway of de Compose-bestanden.
- De presentatie van #144. Zij kan P1 overnemen.
- De demostappen in het draaiboek die door #150 veranderden (§2.3).
- Het LikeC4-model, ADR-0004 en ADR-0012.
- De plek van Debezium in productie (#105) en de keuze voor managed Kafka (#165).
- Een schema registry (#166).

## 11. Ontwerpkeuzes

Elke keuze in de eerste tabel is **gekozen door de meekijkende agent onder het mandaat van de maintainer**.
De maintainer heeft de keuzes niet bekeken en kan ze terugdraaien.

| # | Vraag | Opties | Aanbeveling en keuze | Reden |
|:---|:---|:---|:---|:---|
| K1 | Vorm van de platen | a. Mermaid in Markdown; b. LikeC4; c. draw.io of Excalidraw | a | De repo gebruikt het al, GitHub toont het direct, en een test kan de pijlen lezen. LikeC4 vraagt een viewer en beschrijft het doelontwerp van SRDP. Een tekenbestand vraagt ook een export |
| K2 | Plaats | a. één pagina in `docs/reference/`; b. `docs/demo/`; c. een pagina per stroom | a | De inhoud is naslag en geen demostap. Eén pagina houdt platen, antwoorden en tabel bij elkaar |
| K3 | Bewaking van de pijlen | a. een test met naamregels; b. alleen review; c. een Mermaid-parser | a | De test is klein en vraagt geen nieuwe afhankelijkheid. Review mist een latere wijziging |
| K4 | Waar de laag hoort | a. integratieplatform; b. lakehouse; c. een zelfstandig derde onderdeel | a | De laag bedient meer afnemers en deelt Kafka en Camel. Een derde onderdeel vraagt een extra beheerder |
| K5 | Wie levert en beheert | a. het team integratieplatform, met dlt als uitzondering bij het team dataplatform; b. alles bij het team dataplatform; c. alles bij het team integratieplatform | a | Het beheer volgt de plek waar de code draait, en dlt draait in Dagster |
| K6 | Plek van dlt | a. de rol splitsen in uitlezen en laden; b. helemaal bij het lakehouse; c. helemaal bij de ontsluitingslaag | a | In pad D leest dlt geen bron en laadt het alleen van Kafka |
| K7 | Directe pijlen in SRDP-bestanden | a. alleen `docs/02-platform-overview.md` aanpassen; b. ook LikeC4 en het CBS-voorbeeld; c. niets | a | De overzichtspagina is de plaat die een lezer het eerst ziet. Het LikeC4-model volgt ADR's die deze demo niet heropent |
| K8 | Inkomende berichten van Camel naar Bronze | a. een landing-topic met Dagster als enige schrijver; b. Camel schrijft Bronze; c. alleen een bestand in de landing zone | a, als ontwerp in de tekst | De milestone verbiedt schrijfrechten van de integratielaag op Bronze, en Kafka draait al. #157 bouwt het niet |
| K9 | Standaardstroom | a. via het lakehouse, en direct alleen onder drie voorwaarden; b. direct als het kan | a | De afnemer krijgt gecontroleerde data, en er zijn minder losse koppelingen |
| K10 | Verwijzingen in de pagina | a. pad en naam; b. pad en regelnummer | a | Regelnummers verouderen bij elke wijziging |
| K11 | Het draaiboek | a. alleen de uitspraken over de stroom; b. alle gevolgen van #150; c. niets | a | Het draaiboek zou de nieuwe pagina anders tegenspreken. De demostappen vragen een nieuwe doorloop en een eigen issue |

Deze keuzes blijven open, omdat ze geld, beveiliging of dataverlies raken.

| # | Vraag | Waarom open |
|:---|:---|:---|
| O1 | Waar draaien Debezium en Kafka in productie? | De keuze kost geld en hoort bij #105 en #165. |
| O2 | Mag een tweede afnemer de ruwe CDC-topics lezen? | Dat verruimt de toegang tot alle kolommen van de HR-tabellen. De tekst beveelt een canoniek topic aan en kent geen rechten toe. |
| O3 | Hoe lang bewaren CDC-topics en landing-topics persoonsgegevens in productie? | De demo bewaart synthetische berichten zonder tijdslimiet. Een kortere termijn gooit data weg en beperkt het herstel (§3.2). |

K5 beschrijft een verdeling tussen teams van een instelling.
De maintainer bevestigt die verdeling voordat zij in een aanbod of afspraak terechtkomt.
