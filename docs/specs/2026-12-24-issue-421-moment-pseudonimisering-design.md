# Ontwerp: waar HR-gegevens in productie gepseudonimiseerd worden (#421)

## 1. Doel en waarom

Een analist heeft geen naam, personeelsnummer of BSN nodig, maar een koppeling met een ander systeem vaak wel.
Nu staan in Gold beide door elkaar: `gold.hr_employee` bevat het personeelsnummer en de naam naast status en afdeling (code, `projects/hr/src/etl/gold.py:69-83`).
Wie Gold mag lezen, ziet dus altijd om wie het gaat.

Deze spike zoekt uit op welk moment in de productieketen een platform moet pseudonimiseren.
Hij test één ontwerp: Gold gesplitst op gevoeligheid, met een pseudoniem in de tabellen voor analisten en een afgeschermde koppeltabel met de echte id's.

De vraag van #421 ging eerst over O, T en A.
In het gesprek over dit ontwerp bleek dat de verkeerde vraag.
Productie levert geen gegevens aan die omgevingen, en O, T en A draaien op simulatiedata (§9).

## 2. Doelen, niet-doelen en anti-doelen

Doelen:

- Een vergelijking van zes plekken om te pseudonimiseren in productie, voor batch en CDC, met een advies per route.
- Een test van de gesplitste Gold met dezelfde zoektest als #380.
- Bewijs dat de ODS herleidbaar blijft en dezelfde inhoud houdt.
- Bewijs dat een lezer van Gold de koppeling niet zelf kan maken via een andere laag, de catalogus of een te berekenen id.
- Een lijst van wat er in `projects/hr` en `src/srdp` moet veranderen als het advies "bouwen" is.

Niet-doelen:

- Geen wijziging aan `projects/`, `src/`, `deploy/docker/` of de Beelink-stack.
- Geen nieuwe test van OpenBao, BYOK of de snelheid van de HMAC. Dat doet #380.
- Geen Kafka in de spike (§6.3).
- Geen realistische simulatiedata voor A. Dat krijgt een eigen issue (§9).
- Geen rechten per kolom of rij. ADR 0009 houdt die voor de bemiddelde route.
- Geen beoordeling van de BIV door een FG of privacy officer.

Anti-doelen, die de spike mislukt maken ook als alles draait:

- De zoektest slaagt omdat een plek niet is doorzocht.
- De notitie noemt gepseudonimiseerde gegevens anoniem. Het blijven persoonsgegevens onder de AVG.

## 3. Feiten vooraf

### 3.1 De huidige keten

- `gold.hr_employee`, `gold.hr_contract` en `gold.hr_organisation` bevatten alle drie een personeelsnummer. Het staat in `employee_id` bij medewerkers en contracten, en in `manager_employee_id` bij medewerkers en organisaties (code, `projects/hr/src/etl/gold.py:27-83`).
- Het contractnummer bevat het personeelsnummer, zoals `100042-1` (code, `projects/hr/src/seed/generate.py:13`).
- De ODS krijgt de actuele rijen van Gold, zonder de geldigheidskolommen `valid_from`, `valid_to` en `is_current` (code, `projects/hr/src/etl/gold_ods.py:19-34`). De check `ods_matches_gold` vergelijkt beide.
- De CSV van usecase 3 bevat `personId`, personeelsnummer, naam en fte (code, `integration/uc3/src/main/java/org/example/integration/uc3/Person.java:8-15`).
- Platinum leest alleen contracten en organisaties, en telt unieke waarden van `employee_id` (code, `projects/hr/src/etl/platinum.py:38-64`). Het heeft de identiteit dus niet nodig.
- Silver bewaart van een afgekeurde rij alle Bronze-kolommen zoals geleverd (code, `projects/hr/src/etl/silver.py:157-162`).

### 3.2 `personId` is geen pseudoniem

Silver berekent `personId` met `uuid5` uit het personeelsnummer en een vaste namespace (code, `projects/hr/src/etl/silver.py:194` en `projects/hr/src/etl/rules.py:9`).
Die namespace staat in de repo.
Een personeelsnummer heeft zes cijfers, dus iedereen kan alle nummers proberen en de hele koppeling zelf uitrekenen.

### 3.3 Rechten

- De rol `ducklake_reader` krijgt `SELECT` op alle tabellen van de catalogusdatabase (code, `src/srdp/setup/catalog.py:55-67`). De lezers van nu zien dus elke laag.
- Volgens ADR 0009 dwingen een PostgreSQL-rol, een prefix in de opslag en het koppelen van een catalogus de rechten per tabel af. Voor maskeren per kolom bestaat zo'n middel niet (docs, `docs/adr/0009-data-plane-credential-materialization.md:20-28`).
- De catalogus van DuckLake bevat ook kolomstatistieken (docs, spec van #380 §7). Een lezer van de catalogus kan daarin echte waarden zien van een tabel waarvan hij de bestanden niet mag lezen.

Een splitsing in tabellen sluit dus aan op wat het platform kan afdwingen, als elke gevoeligheidsgroep een eigen catalogus krijgt.

### 3.4 De CDC-route

- De topics `hr-cdc.public.*` hebben `retention.ms=-1` en bewaren leesbare waarden dus voor altijd (code, `deploy/docker/kafka-init.sh:24-29`).
- De connector heeft geen transformatie en geen maskering (code, `deploy/docker/kafka-connect/start.sh:36-52`).
- Debezium kan een tekstkolom vervangen door een hash met een salt (docs, Debezium Postgres-connector, `column.mask.hash.v2`). De salt staat in de connectorconfig. De berichtsleutel blijft leesbaar, want `TableSchemaBuilder` past de maskering niet toe op sleutelkolommen (broncode van Debezium). De primaire sleutel van `employee` is het personeelsnummer. Dit is gelezen in de documentatie van 3.7.1 en niet getest op 3.8.0, de versie van de demo.
- De batchroute en de CDC-route gebruiken na Silver dezelfde Gold-assets (code, `projects/hr/src/etl/definitions.py:43` en `:55`). Een splitsing na Silver werkt daarom voor beide routes.

### 3.5 Eerder werk

Het ontwerp van `cedanl/onderwijsdata-schema` splitst een persoon in `PersonIdentity` en `Person` (docs, [spec §5 en §6](https://github.com/cedanl/onderwijsdata-schema/blob/b0d9b67/docs/superpowers/specs/2026-12-18-onderwijsdata-schema-design.md)).
De regel daar is dat identiteit nooit naar goud gaat.
Goud heet daar wat in deze repo Platinum is, en zilver is daar canoniek, zoals Gold hier.
Die splitsing is een ontwerp en is nog niet gebouwd.

## 4. Aanpakken

| Aanpak | Voordeel | Nadeel |
|---|---|---|
| A. Gold splitsen in tabellen per gevoeligheid, met een koppeltabel | Eén Gold. Rechten per catalogus zijn af te dwingen. De ODS koppelt de echte id's terug | De ODS-taak leest meer dan één catalogus |
| B. Twee keer Gold: een herleidbare en een analytische kopie | De ODS blijft ongewijzigd | Alle gegevens staan dubbel, en de herleidbare Gold is weer één geheel |
| C. Pseudonimiseren bij het lezen, met een view | Geen extra tabellen | Werkt alleen op een bemiddelde route. Een directe lezer van DuckLake omzeilt de view |

De maintainer koos aanpak A op 2026-12-24.
B was het eerste voorstel en verviel toen de maintainer de koppeltabel inbracht.

## 5. Ontwerp van de splitsing

```text
Bronze -> Silver -> sleuteltabellen (HMAC)
             |            |
             +-----> Gold in het geheugen -> splitsen
                                               |-> gold       analist, Platinum
                                               |-> identity   alleen de ODS-taak
                                               '-> sensitive  alleen wie het nodig heeft

gold + identity + sensitive -> ODS-taak -> ODS -> API en koppelingen
```

De splitsing hoort in de canonieke laag.
In deze keten met Platinum is dat Gold.
In het gebruikelijke model met drie lagen, Bronze, Silver en Gold, is Silver canoniek en zit de splitsing daar.
Dat is ook de indeling van `onderwijsdata-schema` (§3.5).
De notitie formuleert het advies daarom per canonieke laag en noemt beide indelingen. De spike test de indeling met Platinum.

### 5.1 Sleutels

- Silver krijgt drie tabellen: `silver.hr_person_key` met `employee_id` en `person_key`, `silver.hr_contract_key` met `contract_id` en `contract_key`, en `silver.hr_absence_key` met `absence_id` en `absence_key`.
- De sleutel is een HMAC uit OpenBao over de opgeschoonde waarde, met de client en het formaat van #380. De domeinen zijn `persnr`, `contract` en `verzuim`.
- De HMAC komt na het opschonen, zodat een persoon via batch en CDC dezelfde sleutel krijgt.
- In een echte inrichting heeft alleen de taak die deze tabellen vult het HMAC-recht. Gold is opnieuw te bouwen zonder de kluis. In de spike doet één runner alles, en de dienst `analist` heeft het recht niet.
- De naam is `person_key` en niet `personId`, omdat `personId` in de OEAPI-uitvoer al de waarde uit §3.2 heeft. *(eigen keuze)*

De notitie beschrijft ook het alternatief zonder kluis: een willekeurige sleutel die alleen in de sleuteltabel staat.
Die is niet te berekenen, ook niet met het HMAC-recht, maar gaat verloren als de tabel verloren gaat.

### 5.2 Tabellen

| Catalogus | Tabel | Kolommen |
|---|---|---|
| `gold` | `hr_employee` | `person_key`, `manager_person_key`, status, hoofdafdeling, eerste en laatste datum, geldigheid als datum |
| `gold` | `hr_contract` | `contract_key`, `person_key` en de overige kolommen van nu, zonder `contract_id` en `employee_id`, geldigheid als datum |
| `gold` | `hr_organisation` | de kolommen van nu, met `manager_person_key` in plaats van `manager_employee_id` |
| `gold` | `fte_per_ou` (Platinum) | ongewijzigd |
| `identity` | `hr_employee_identity` | `person_key`, `employee_id`, `bsn`, de vier naamkolommen, exacte geldigheid |
| `identity` | `hr_contract_identity` | `contract_key`, `contract_id`, exacte geldigheid |
| `identity` | `hr_absence_identity` | `absence_key`, `absence_id`, exacte geldigheid |
| `sensitive` | `hr_contract_salary` | `contract_key`, `scale`, `salary`, geldigheid als datum |
| `sensitive` | `hr_absence` | `absence_key`, `person_key`, `start_date`, `end_date`, `reason`, geldigheid als datum |

Bronze, Silver en de quarantaine staan in een vierde catalogus, `werk`.
Elke catalogus heeft een eigen PostgreSQL-database, een eigen leesrol en een eigen map met databestanden.

**Exacte geldigheid** zijn de vier kolommen van nu: `modified_at`, `valid_from`, `valid_to` en `is_current` (code, `projects/hr/src/etl/gold.py:24`).
**Geldigheid als datum** is `valid_from` en `valid_to` als datum, met `is_current` en zonder `modified_at`. *(eigen keuze na spec-review, r1-f2)*
Het exacte tijdstip is namelijk een verborgen sleutel: `mutatiedatum` is in de demobron uniek voor alle 200 medewerkers en alle 212 contracten (gemeten met `seed.generate`), en de ODS heeft het ook.
Afgerond op een datum is de waarde nog uniek voor 149 van de 200 medewerkers. Afronden verkleint het risico dus, en neemt het niet weg.
`hr_organisation` houdt de exacte geldigheid, omdat een afdeling geen persoon is.

Salaris en identiteit staan in aparte catalogi, zodat iemand twee rechten nodig heeft om een salaris aan een naam te koppelen.

### 5.3 Regels van de splitsing

- De bestaande functies `build_organisations`, `build_contracts` en `build_employees` rekenen op de echte id's. Pas daarna splitst een pure functie het resultaat. De keuze van de hoofdafdeling en de leidinggevende verandert dan niet, want die gebruikt `contract_id` als sorteersleutel en vergelijkt personeelsnummers (code, `projects/hr/src/etl/gold.py:243` en `:290`).
- De herleidbare Gold staat alleen in het geheugen en komt in geen tabel, log of tijdelijk bestand.
- Een vaste tabel in de code wijst elke Gold-kolom toe aan een catalogus. Een kolom zonder toewijzing stopt de run.
- Een rij met een gevuld bron-id en zonder sleutel stopt de run. De melding noemt tabel, kolom en aantal, en nooit de waarde. Een lege leidinggevende blijft leeg, want die komt gewoon voor (code, `projects/hr/src/etl/gold.py:285-294`).
- De splitsing sorteert elke tabel op de eigen sleutel voordat ze schrijft. De functies van nu sorteren op personeelsnummer en contractnummer (code, `projects/hr/src/etl/gold.py:226` en `:345`), en die volgorde verraadt anders welke rij bij welk nummer hoort. *(eigen keuze na spec-review, ronde 2)*
- Splitsen maakt de BIV van `gold.hr_employee` niet vanzelf lager. Afdeling, fte en datums kunnen samen één persoon aanwijzen. De notitie legt de BIV per tabel voor als open vraag voor een FG.

### 5.4 De ODS

- De ODS-taak leest `gold`, `identity` en `sensitive`, en schrijft dezelfde tabellen als nu, met de echte id's.
- De taak koppelt alleen de actuele rijen, met `is_current` aan beide kanten. Per sleutel is dat aan elke kant hoogstens één rij. `modified_at` komt uit `identity`.
- De leidinggevende zoekt de taak op in alle versies van `hr_employee_identity`, omdat een verwijderde medewerker geen actuele rij heeft maar nog wel leidinggevende van een afdeling kan zijn. Elke `person_key` heeft precies één personeelsnummer.
- Een actuele rij zonder tegenhanger in een andere catalogus stopt de taak voordat ze iets schrijft. Dat geldt in beide richtingen. Zonder die regel verwijdert `project` de ontbrekende rijen uit de ODS (code, `projects/hr/src/etl/ods.py:146-150`), bijvoorbeeld als een run stopt nadat `gold` is geschreven en vóór `identity`.
- De ODS bevat geen `person_key` en geen `contract_key`. Een afnemer van de API kan anders zijn gegevens rechtstreeks met Gold koppelen. Helemaal uit te sluiten is dat niet (§7, *Rest die overblijft*), dus niemand hoort zowel Gold als de ODS te lezen.
- De ODS van de spike heeft dezelfde kolommen als in #380, ook BSN, salaris en verzuim. Zo is de inhoud te vergelijken. In een echte inrichting krijgt een koppeling alleen de velden die ze nodig heeft.

Een instelling kan de ODS ook zien als opgeschoonde brondata, dus als Silver.
In deze keten voedt Silver dan de ODS, vervalt de ODS-taak op `identity`, en blijft de splitsing van Gold gelijk.
In een keten met drie lagen koppelt de ODS-taak de gesplitste tabellen van Silver, op dezelfde manier als hier die van Gold.
De spike test alleen de ODS uit Gold. De notitie beschrijft de andere variant.

## 6. Opzet van de spike

### 6.1 Plek

De spike breidt `spikes/openbao-pseudonimisering/` uit #380 uit, met eigen bestanden en een eigen recept.
Hij hergebruikt de synthetische bron, beide kluizen, de HMAC-client, de keten en de zoektest.
De bestanden van #380 blijven werken zoals ze zijn, en `just spike-openbao-run` slaagt na afloop nog.

De bouw begint pas als #380 op `main` staat.
Wijkt de code daar af van de spec van #380, dan volgt deze spike de code.

### 6.2 Diensten

| Dienst | Inrichting |
|---|---|
| De diensten van #380 | Ongewijzigd |
| `lake-db` | Extra databases voor `werk`, `gold`, `identity` en `sensitive`, elk met een schrijfrol en een leesrol |
| `runner` | Draait de keten, de splitsing en de ODS-taak |
| `analist` | Dezelfde image als `runner`, met alleen de leesrol en de databestanden van `gold`, alleen-lezen. Staat op een eigen netwerk waarop verder alleen `lake-db` zit |

Geen dienst publiceert een poort.

### 6.3 De CDC-route

De runner maakt uit de synthetische bron berichten in de vorm van Debezium, met inserts, updates en een delete.
`parse_change` leest die (code, `projects/hr/src/etl/cdc.py:107-147`), en de functies uit `cdc_silver.py` maken er Silver van.
Daarna volgen dezelfde sleutels en dezelfde splitsing.

Die functies kennen alleen organisaties, medewerkers en contracten, met vaste kolommen (code, `projects/hr/src/etl/cdc_silver.py:36-40`).
De spike voegt BSN, schaal, salaris en verzuim daarom zelf toe aan Silver van de CDC-route, zoals #380 dat voor batch doet.
Een verwijderde medewerker sluit ook zijn verzuim af, met dezelfde regel als `link_employments` voor contracten: de verwijdertijd van de medewerker telt als verwijdertijd van de rij. *(eigen keuze na spec-review, r1-f6)*

Kafka draait niet mee, omdat de splitsing na Silver zit en de topics niet verandert. *(eigen keuze)*
De notitie zegt dat de berichten zijn nagemaakt en dat de topics leesbaar blijven.

## 7. Bewijs

Elke test draait voor batch en voor CDC, behalve waar iets anders staat.

**Zoektest.**
De zoektest van #380 doorzoekt per catalogus de tabellen, de databestanden en de catalogusdatabase met de statistieken.

| Plek | Personeelsnummer, BSN, naam | Salaris, reden |
|---|---|---|
| `werk`, met Silver en de quarantaine | wel | wel |
| `gold`, met Platinum | **niet** | **niet** |
| `identity` | wel | **niet** |
| `sensitive` | **niet** | wel |
| ODS en API | wel | wel |
| Logs van de runner, de analist en OpenBao | **niet** | **niet** |

Bij "wel" moet de test elke genoemde soort waarde vinden, anders telt de uitslag niet.
In de logs plant de test een bronwaarde in een kopie, zoals in #380.
De begin- en einddatum van verzuim horen op dezelfde plekken als salaris en reden.
De datumtest van #380 koppelt verzuimrijen en ziet dus niets in een tabel zonder verzuim.
Deze spike geeft het verzuim daarom datums die nergens anders in de bron voorkomen, en zoekt die datums als waarde. *(eigen keuze na spec-review, r1-f9)*

**ODS gelijk.**
De runner bouwt de ODS twee keer: rechtstreeks uit de ongesplitste Gold, en uit de drie catalogi.
Beide hebben dezelfde kolommen en dezelfde rijen.

**Platinum gelijk.**
`fte_per_ou` uit de gesplitste Gold is gelijk aan die uit de ongesplitste Gold.

**De analist kan niet koppelen.**
De dienst `analist` probeert dit:

1. De databases `werk`, `identity`, `sensitive` en de ODS openen. Elke poging geeft een weigering. Als controle opent hij `gold` wel.
2. De databestanden van die catalogi lezen. Ze zijn er niet.
3. De data-API en OpenBao aanroepen. Beide zijn vanaf zijn netwerk niet bereikbaar. De API van #380 heeft geen login, dus dit netwerk is in de spike de enige afscherming.
4. `person_key` zelf berekenen. Voor alle personeelsnummers van zes cijfers rekent hij de `uuid5` uit §3.2 en hashes zonder sleutel uit (MD5, SHA-1 en SHA-256), over `<nummer>` en over `persnr:<nummer>`. Hij vergelijkt de eerste 128 bits met `person_key`. Dat geeft nul treffers.

Een test controleert ook dat de rijen in `gold`, `identity` en `sensitive` op hun eigen sleutel gesorteerd staan, in de volgorde van de databestanden.

Als controle op stap 4 berekent de runner met het HMAC-recht de sleutel van elk personeelsnummer uit de bron, en vindt hij daarmee alle medewerkers in Gold.
De runner vraagt ook een HMAC aan OpenBao zonder geldig token, en krijgt een weigering.

**Rest die overblijft.**
Wie zowel Gold als de ODS leest, kan rijen koppelen op kolommen die in beide staan.
De spike meet welk deel van de medewerkers zo één op één te koppelen is, in drie stappen: op afdeling, fte en startdatum, daarna met de datums van geldigheid erbij, en ter vergelijking met het exacte `modified_at` erbij.
De notitie noemt de drie getallen en de eis dat niemand beide rechten heeft.

**Sleutelrotatie, alleen batch.**
De runner roteert de sleutel, vult de sleuteltabellen opnieuw en bouwt Gold opnieuw.
Alle sleutels zijn dan anders, de ODS is gelijk, en Bronze heeft geen nieuwe rijen.
DuckLake bewaart eerdere snapshots, en daarin staan de oude sleutels nog naast dezelfde gegevens.
De runner laat die snapshots daarom verlopen en ruimt de bestanden op. Daarna vindt de zoektest geen oude sleutel meer in `gold`. *(eigen keuze na spec-review, r1-f10)*

**Afgekeurde rijen.**
De afgekeurde rijen uit #380 staan leesbaar in de quarantaine in `werk`, en geen ervan komt in `gold`, `identity` of `sensitive`.

**Testen in de repo.**
`tests/spikes/test_pseudonimisering_splitsing.py` toetst offline de toewijzing van kolommen, de fout bij een onbekende kolom, de fout bij een ontbrekende sleutel, de terugkoppeling naar de ODS en de vorm van het Compose-bestand.
De testen met draaiende diensten zitten in `just spike-pseudo-split-run`.
Dat recept stopt met een foutcode als een test uit deze paragraaf faalt.

## 8. De vergelijking in de notitie

De notitie `docs/research/2026-12-24-pseudonimisering-moment.md` vergelijkt zes plekken in productie:

| Plek | Bewijs |
|---|---|
| In Kafka Connect, voor CDC | Documentatie en broncode (§3.4) |
| In dlt, vóór Bronze | Metingen van #380 |
| Sleutel in Silver en splitsing in Gold | Deze spike |
| Een aparte analytische kopie van Gold | Redenering uit §4 |
| Pas in Platinum | Redenering |
| Bij het lezen, via de bemiddelde route | ADR 0008 en ADR 0009 |

Per plek staat er, voor batch en CDC apart:

- waar leesbare waarden blijven staan en wie erbij kan;
- of de ODS herleidbaar blijft;
- wat er met afgekeurde rijen in de quarantaine gebeurt;
- wat rotatie van de sleutel vraagt;
- wat het kost aan bouw, opslag en beheer.

Een plek zonder eigen test krijgt het label "niet getest".

De notitie eindigt met een advies voor één plek per route.
Eerst krijgt de geteste splitsing een oordeel *(eigen keuze)*:

- **Bouwen** als alle testen uit §7 slagen.
- **Niet doen** als de zoektest een bronwaarde vindt in `gold`, of als de analist de koppeling kan maken.
- **Aanpassen** bij elke andere fout. De notitie noemt de fout en de aanpassing.

Dat oordeel bepaalt het advies per route *(eigen keuze na spec-review, r1-f7 en r2-f1)*:

1. Bij **bouwen** of **aanpassen** is de splitsing het advies voor die route. De vergelijking met de andere plekken legt uit waarom, en verandert het advies niet.
2. Bij **niet doen** valt de splitsing af. Van de andere plekken valt af waar een analist leesbare waarden of afgekeurde rijen kan lezen, waar hij de koppeling zelf kan maken, of waar de ODS niet meer herleidbaar is. Van de rest wint die met het minste werk bij sleutelrotatie, en daarna die met de laagste kosten.
3. Een plek uit stap 2 is hier niet getest, behalve dlt in #380. Het advies vraagt dan eerst een eigen test en geen bouw.
4. Valt elke plek af, dan zegt de notitie dat en geeft ze geen plek als advies.

Het advies noemt ook wat er naast de splitsing nodig is: rechten per laag in de catalogus en de opslag, afgeschermde topics met een bewaartermijn, en de plekken buiten de keten die waarden kunnen bevatten, zoals lineage, OpenMetadata en de events.
Voor die laatste drie leest de spike de code en noemt hij bestand en regel.

## 9. O, T en A

De notitie bevat een korte paragraaf over deze omgevingen, met deze uitgangspunten van de maintainer:

- Productie levert geen gegevens aan O, T of A. Elke omgeving heeft een eigen bron.
- O bevat weinig gegevens, en T alleen wat een test nodig heeft. Beide zijn synthetisch.
- A gebruikt simulatiedata die er realistisch uitziet, zodat gebruikers de keten echt kunnen valideren.

Vraagt een instelling toch om echte patronen in A, dan ligt het moment vóór de bron van A: een extract dat al gepseudonimiseerd is.
De spike test dat niet.

De demobron heeft 200 medewerkers en geen BSN, salaris of verzuim (docs, `docs/reference/hr-model.md`, *Fictieve dataset*).
Realistische simulatiedata voor A krijgt daarom een eigen issue.

## 10. Recepten, secrets en opruimen

- `just spike-pseudo-split-run` start vanuit lege volumes, draait alle testen en logt per uitkomst een regel `RESULT`.
- `just spike-openbao-down` uit #380 ruimt ook deze diensten, volumes en secrets op.
- Nieuwe secrets komen in `~/.config/platform/openbao-spike.secrets`, met modus 600.

## 11. Oplevering

- De code, het recept en de testen in de spike van #380.
- De notitie uit §8.
- De rij over pseudonimisering in `docs/reference/keuzes-nu-en-later.md`. Die rij komt van #380 en krijgt de uitkomst van deze spike.
- De nieuwe bestanden in `DEMO-CHANGES.md`.
- Bij het oordeel **bouwen** of **aanpassen** over de splitsing: een issue voor de bouw, met de lijst van wijzigingen uit §2 en de aanpassingen.
- Bij het oordeel **niet doen**: een issue voor de test van de geadviseerde plek, als er een is.

## 12. Risico's

| Risico | Aanpak |
|---|---|
| #380 wijkt af van zijn spec of adviseert "niet doen" | Het plan begint pas na de merge van #380. Faalt de HMAC daar, dan gebruikt deze spike de willekeurige sleutel uit §5.1 |
| De spike groeit uit tot een verbouwing van de keten | Geen wijziging in `projects/` en `src/`, en stoppen bij het advies |
| Vier catalogi maken de keten zwaarder | De notitie meldt de laadtijd met en zonder splitsing |
| Lokale mappen bewijzen geen rechten op S3 | De notitie zegt dat, en verwijst voor een S3-gebruiker per laag naar #388 |

## 13. Keuzes voor de bouwer

- De indeling van de nieuwe code in bestanden.
- De manier waarop de runner de Debezium-berichten maakt, binnen §6.3.
- De namen van rollen, databases en volumes.

## 14. Aanvullingen bij het plan

Deze keuzes volgen uit de code van #380 zoals die op `main` staat, en uit een proef met DuckLake op DuckDB 2.0.0.
Waar ze afwijken van een eerdere paragraaf, gaat deze paragraaf voor.

- **De data-API is geen dienst.** De API van #380 draait in het proces van de runner (code, `spikes/openbao-pseudonimisering/runner/ps_places.py`). Een poging van de analist om die te bereiken bewijst dus niets. De analist probeert daarom `kluis`, `klantkluis` en `hr-source`, met `lake-db` als controle. De notitie noemt de API niet als getest op dit punt.
- **De analist probeert elke database.** Hij leest de lijst uit `pg_database` en opent ze allemaal. Alleen de twee databases van `gold` mogen opengaan, zodat een vergeten database ook opvalt.
- **Sleutelrotatie gebruikt het beheertoken.** Het token van de pipeline mag niet roteren, en #380 toetst die weigering. De HMAC-client krijgt een instelbare sleutelversie, met versie 1 als standaard.
- **Het domein `contract` komt bij de zoektest.** De zoektest van #380 kent alleen `bsn`, `persnr` en `verzuim` als pseudoniem, en zou cijfers in een `contract_key` anders als personeelsnummer kunnen zien.
- **De BSN van een verzuimrij komt terug via de persoon.** De koppeltabel van verzuim bevat geen BSN. Wijkt de BSN van een actuele verzuimrij af van de actuele BSN van de persoon, dan stopt de splitsing, omdat de ODS anders stil verandert.
- **Een datum van geldigheid is de datum in UTC.** De lagen bewaren hun tijdstippen ook in UTC.
- **Verzuim krijgt datums die 5200 weken later liggen.** Die datums komen nergens anders voor. De `mutatiedatum` blijft staan. In een echte bron ligt die vaak op de dag van de ziekmelding, en dan verraadt de exacte geldigheid in `identity` de begindatum. De notitie noemt dat als rest.
- **De restmeting vergelijkt contracten.** De ODS heeft geen `valid_from`, en `modified_at` van een medewerker verandert ook door een contract. De tweede stap voegt daarom de datums van geldigheid van de actuele contracten toe, en de derde stap de exacte tijdstippen daarvan.
- **De laadtijd zonder splitsing is een optelsom.** De herleidbare Gold komt in geen tabel, dus de spike meet het schrijven daarvan niet. De notitie neemt daarvoor de tijd van de laag Gold uit #380.
- **Rollen delen een wachtwoord per soort.** Alle schrijfrollen delen er een, alle leesrollen buiten `gold` delen er een, en de leesrollen van `gold` hebben dat van de analist. Een recht hangt aan de rol, dus dat verandert de test niet.
- **De CDC-route verwijdert medewerker `100004`.** Die heeft contracten en verzuim en is leidinggevende, zodat alle regels voor een verwijdering geraakt worden.
