# Ontwerp: CDC van Silver naar Gold, Gold-ODS en Platinum in pad D (#150)

Status: ontwerp, 2026-12-23.
Issue: #150, milestone Pad D.
Bouwt voort op [#102](2026-12-22-issue-102-debezium-cdc-design.md) en [#74](2026-12-22-issue-74-zilver-randgevallen-design.md).
Regelnummers gelden voor commit `578dd43`.
Bestandsnamen zonder map staan in `projects/hhs-hr/src/etl/`.
"Gemeten" verwijst naar een wegwerpprototype van 2026-12-23 op de seed, met de bestaande functies uit `silver.py`, `gold.py` en `platinum.py` en nagebootste events, zonder Kafka of database.

## 1. Doel

De CDC-stroom van #102 stopt in Silver.
Gold, de Gold-ODS, Platinum en de OEAPI-router lezen de keten op `mutatiedatum`.
Een UPDATE zonder nieuwe `mutatiedatum` en een DELETE bereiken Gold daardoor nooit.

Na deze wijziging loopt pad D als één stroom van de bron via Kafka, Bronze, Silver en Gold naar de Gold-ODS en Platinum.
Pad A houdt zijn route en zijn uitkomsten.

### Vastgelegde keuzes

Deze keuzes staan in de issuecomment van 2026-12-22, en deze spec heropent ze niet.

1. Een schakelaar per pad bepaalt de laadroute, en er schrijft altijd maar één route naar Gold.
2. Een DELETE sluit de actuele SCD2-versie af met een einddatum.
3. Van Silver naar Gold gelden controles op de verwijzingen, en een rij die faalt gaat met de reden naar quarantaine.

### Buiten scope

- Een melding van verwijderde personen via `changed_since` of een event per verwijderde rij.
- Nieuwe kolommen in Gold, de ODS of Platinum, en een statusveld in de API.
- Een DELETE die Debezium niet zag omdat het replicatieslot vervallen was. De beperking staat al in `docs/demo/beelink-runbook.md:149` en geldt voortaan ook voor Gold.
- Controles op een verwijderde leidinggevende of een verwijderde bovenliggende eenheid (§4.4).
- Fysiek verwijderen van persoonsgegevens uit de historie.
- Incrementeel bijwerken van Silver of Gold, en streaming.
- Wijzigingen aan Debezium, Kafka, de Compose-bestanden of Kubernetes. Alleen het commentaar in `deploy/docker/docker-compose.pad-d.yml:174-175` verandert, omdat een Kafka-storing in pad D voortaan de ketenjob stopt (§4.1). *(eigen keuze na spec-review, r1-f8)*
- De platen en teksten van de ontsluitingslaag. Dat is #157.

## 2. Wat er nu is

| Onderdeel | Gedrag nu | Code |
|:---|:---|:---|
| Schakelaar | `HR_CDC_BOOTSTRAP_SERVERS` voegt de CDC-assets, de job en het schedule toe. Alleen de overlay van pad D zet hem. | `definitions.py:40-41`, `:53-54`; `deploy/docker/docker-compose.pad-d.yml:182-186` |
| Bronze van pad D | `bronze.hr_cdc_<tabel>` krijgt elk event erbij, met `_cdc_op`, `_cdc_lsn`, `_cdc_ts_ms`, `_kafka_partition` en `_kafka_offset`. Een DELETE heeft alleen de sleutel. | `cdc.py:133-148`, `:319` |
| Offsets | De volgende offset per partitie staat in de resource-state van dlt. | `cdc.py:322-328` |
| Silver van pad D | `silver.hr_cdc_<tabel>` toont de actuele stand met `is_deleted` en `deleted_at`, zonder kwaliteitsregels. | `cdc.py:151-173`, `:374-386` |
| Jobs | De ketenjob sluit de groep `hr_cdc` uit, en een eigen job draait die groep. | `orchestration.py:26-32` |
| Silver van pad A | Drie multi-assets splitsen alle versies in geldige en afgekeurde rijen. | `silver.py:442-479` |
| Verwijzingen | `person_unknown`, `organisation_not_department` en `cost_centre_unknown` zitten al in de stap naar Silver. | `silver.py:355-371` |
| Historie in Gold | `add_validity` sluit een versie alleen af met de volgende versie, op `modified_at`. | `silver.py:103-109` |
| Opbouw | Gold leest alle Silver-versies, en de IO manager vervangt de hele tabel. | `gold.py:441`, `:459`, `:479-481`; `src/srdp/io/ducklake.py:567` |
| ODS | `gold_ods` projecteert de actuele Gold-rijen in één transactie en verwijdert rijen die ontbreken. | `gold_ods.py:106-111`; `ods.py:146-150` |
| Platinum | `platinum.fte_per_ou` telt alleen actuele contracten en eenheden. | `platinum.py:59-60` |
| API | `GET /persons/{person_id}` zoekt de sleutel in de ODS en geeft anders 404. | `projects/hhs-hr/src/api/oeapi.py:153-164`, `:212-217` |

De bron heeft geen foreign keys (`projects/hhs-hr/src/seed/source.py:24-54`).
Een DELETE op `employee` kan dus een contract achterlaten.

De tabel `employee` heeft geen kolom met een organisatieonderdeel (`projects/hhs-hr/src/seed/source.py:35-42`).
De eenheid van een medewerker volgt in Gold uit zijn actieve contracten (`gold.py:233-238`).

## 3. Aanpak

| | A. Pad D vult dezelfde Silver-tabellen uit de events | B. Gold leest `silver.hr_cdc_<tabel>` | C. Aparte Gold-tabellen voor pad D |
|:---|:---|:---|:---|
| Historie | Elke wijziging in Bronze wordt een versie. | De actuele stand kent één versie per sleutel, dus SCD2 vraagt dat Gold zijn eigen vorige uitvoer leest. | Als A of B. |
| Afnemers | De keys van Gold, ODS en Platinum blijven gelijk. | De keys blijven gelijk. | De ODS, Platinum, de events en de API krijgen een keuze erbij. |
| Herstel | Volledige opbouw uit Bronze. | De historie is weg als Gold weg is. | Als A of B. |

De keuze valt op A.
Geen asset leest zijn eigen eerdere uitvoer, en die regel van `docs/reference/hr-model.md:170` blijft zo gelden.

```text
bronze.hr_cdc_<tabel>
  -> silver.hr_person, silver.hr_organisation, silver.hr_employment    (+ _rejected)
  -> silver.hr_employment_linked, silver.hr_employment_unlinked        (verwijzingen)
  -> gold.hr_organisation, gold.hr_contract, gold.hr_employee
  -> gold_ods -> OEAPI-router
  -> platinum.fte_per_ou
quarantine.hr_employment <- silver.hr_employment_rejected + silver.hr_employment_unlinked
```

## 4. Ontwerp

### 4.1 Schakelaar en job

`HR_CDC_BOOTSTRAP_SERVERS` blijft de enige schakelaar.
Met deze variabele registreert `_build_definitions` de route van pad D, en zonder deze variabele die van pad A.
Een tweede variabele zou combinaties toelaten die niet kunnen werken, zoals CDC tot Gold zonder broker.

| Assets | Pad A | Pad D |
|:---|:---|:---|
| `bronze.hr_<tabel>` | ja | nee |
| `bronze.hr_cdc_<tabel>`, `silver.hr_cdc_<tabel>` | nee | ja |
| `silver.hr_<entiteit>` en `_rejected` | uit `bronze.hr_<tabel>` | uit `bronze.hr_cdc_<tabel>` |
| `silver.hr_employment_linked` en `_unlinked` | nee | ja |
| `quarantine.*`, `gold.*`, `gold_ods`, `platinum.*` | ja | ja, met dezelfde keys |

De code location registreert elke key hoogstens één keer, dus twee routes naar Gold kunnen niet tegelijk bestaan.
`silver.hr_cdc_<tabel>` blijft ongewijzigd als beeld van de bronstand, en Gold leest deze tabellen niet.

In pad D draait `hhs_hr_chain_job` alle assets van Bronze tot en met de ODS en Platinum.
De uitsluiting van de groep `hr_cdc` in `orchestration.py:30` vervalt.
Pad A heeft geen assets in die groep, dus zijn selectie blijft gelijk.
`hhs_hr_cdc_job` en `hhs_hr_cdc_schedule` vervallen.
Twee jobs zouden dezelfde Bronze-tabellen en dezelfde dlt-state tegelijk kunnen schrijven.
Het schedule slaat een run over zolang er een run van de ketenjob actief is (`orchestration.py:35-40`).
De jobnaam in de Gold-events blijft `hhs_hr_chain_job` (`event_sensor.py:116-123`).

Een Kafka-storing laat in pad D voortaan de ketenjob falen.
#102 scheidde de jobs om pad A daartegen te beschermen, en die bescherming blijft, omdat pad A geen CDC-assets heeft.
De API blijft tijdens zo'n storing de laatste stand uit de ODS geven.

### 4.2 Silver

Een nieuwe module `cdc_silver.py` bevat de Silver-assets van pad D.
De pure functie `change_versions(changes, key)` zet de events om in versies die de bestaande regels begrijpen.

1. Houd één rij per `(_kafka_partition, _kafka_offset)`.
2. Sorteer per sleutel op `CHANGE_ORDER` (`cdc.py:37`).
3. Bereken `changed_at` uit `_cdc_ts_ms`, strikt oplopend per sleutel (§5.1).
4. Zet op elke rij `deleted_at`, de `changed_at` uit stap 3 van de eerste DELETE erna, of `null`. *(eigen keuze na spec-review, r1-f3)*
5. Laat de DELETE-rijen weg.
6. Bewaar de bronwaarde van `mutatiedatum` in `source_mutatiedatum`, en zet `changed_at` in `mutatiedatum`.

Door stap 6 werken `clean_persons` en `clean_organisations` ongewijzigd op deze versies.
Zij maken `modified_at` uit `mutatiedatum` (`silver.py:204`, `:275`) en ordenen daar ook op (`silver.py:25`, `:127`).
In pad D betekent `modified_at` dus het tijdstip van de wijziging in de bron.
Daardoor vindt `changed_since` ook een UPDATE die `mutatiedatum` laat staan.

De geldige Silver-tabellen van pad D krijgen achteraan de kolom `deleted_at`, gekoppeld op `_dlt_id`.
In pad A verandert geen kolom.

**Regels per rij.**
`clean_employments` bevat nu regels per rij en regels over andere tabellen in één verzameling.
De bouwer splitst die verzameling in twee functies.
Pad A voegt ze weer samen in precies de volgorde van `silver.py:355-371`, omdat de eerste geschonden regel de reden bepaalt.
Pad D past in Silver alleen de regels per rij toe: `contract_id_missing`, `contract_type_unknown`, `fte_missing`, `fte_out_of_range`, `start_date_missing`, `end_before_start` en `end_date_missing`.

**Afgekeurd en daarna verwijderd.**
Een afgekeurde versie met een gevulde `deleted_at` krijgt `superseded = true`.
Zonder die regel blijft een foute rij voor altijd in quarantaine nadat de bron haar verwijderde.
`quarantine_rows` laat rijen met `superseded` al weg (`quarantine.py:29`).

### 4.3 Verwijzingen van Silver naar Gold

De multi-asset `silver_hr_employment_links` leest `bronze.hr_cdc_contract` en de drie geldige Silver-tabellen.
Hij schrijft `silver.hr_employment_linked` voor Gold en `silver.hr_employment_unlinked` voor quarantaine.
Een pure functie `link_employments` bevat de regels, in deze volgorde.

| Regel | Geschonden als |
|:---|:---|
| `person_unknown` | de medewerker geen enkele geldige versie heeft |
| `person_deleted` | de medewerker nu verwijderd is |
| `organisation_not_department` | de eenheid geen geldige versie heeft, of op het tijdstip van de contractversie geen afdeling is |
| `organisation_deleted` | de eenheid nu verwijderd is |
| `cost_centre_unknown` | een gevulde kostenplaats op dat tijdstip bij geen eenheid hoort |

Een medewerker of eenheid is nu verwijderd als haar laatste geldige Silver-versie een gevulde `deleted_at` heeft. *(eigen keuze na spec-review, r1-f4)*

`organisation_not_department` en `cost_centre_unknown` houden de betekenis van #74, met de intervallen van `silver.py:331-341`.
Die intervallen negeren `deleted_at`, want de regels met `_deleted` toetsen het bestaan.
`link_employments` laat daarom de kolom `deleted_at` van de eenheden weg voordat hij `add_validity` aanroept, want `add_validity` sluit af op die kolom als zij bestaat (§4.5). *(eigen keuze na spec-review, r1-f2)*
Zo wordt een contract dat tijdens een gat in de bron binnenkwam, alsnog geldig als de eenheid terugkomt.
`cost_centre_unknown` gaat mee omdat het ook een verwijzing naar een andere tabel is, en omdat pad D anders een controle van pad A verliest.

**Verwijzing later verwijderd.**
Een contractversie die van vóór de DELETE van haar medewerker of eenheid is, blijft als historie in Gold.
Haar `deleted_at` wordt het vroegste van haar eigen DELETE en die van haar verwijzingen, dus Gold sluit haar af.
De verwijzingen zijn hier de medewerker en de eenheid, en de eenheid achter de kostenplaats telt niet mee. *(eigen keuze na spec-review, r1-f4)*
Tegelijk staat het contract in quarantaine met `person_deleted` of `organisation_deleted`, omdat de bron het nog steeds levert.
Een contractversie van na die DELETE komt helemaal niet in Gold.

**Alsnog geldig.**
Elke run beoordeelt alle versies opnieuw tegen de actuele stand.
Komt de medewerker of eenheid later binnen of terug, dan verlaat het contract de quarantaine en komt het in Gold vanaf zijn eigen `modified_at`.
Na een terugkeer toont Gold geen gat in de geldigheid van het contract.
Dat verlies aan detail is aanvaard, omdat een contractrij met meer intervallen een ander model vraagt.

**Medewerker en organisatieonderdeel.**
De medewerker heeft in de bron geen eigen verwijzing naar een eenheid (§2).
De vastgelegde controle geldt daarom via het contract: `primary_org_unit_id` komt alleen uit actuele contracten die aan de regels voldoen.
Een medewerker met alleen afgekeurde contracten blijft in Gold, zonder primaire eenheid en met status `U` (`gold.py:233-259`, `:330-332`).

De rijen van `silver.hr_employment_unlinked` hebben dezelfde vorm als `silver.hr_employment_rejected`: de bronrij met `rejection_rule` en `superseded`.
`superseded` is waar als de sleutel een latere versie heeft of als de contractversie zelf verwijderd is.
Een latere versie telt over alle rijen die `change_versions` uit `bronze.hr_cdc_contract` maakt, dus ook over versies die Silver afkeurde. *(eigen keuze na spec-review, r1-f5)*

### 4.4 Controles die in Silver blijven

`parent_unknown` en `manager_unknown` blijven in `clean_organisations` (`silver.py:236-251`).
De vastgelegde keuze noemt alleen contract en medewerker, en verplaatsen zou extra tabellen vragen zonder acceptatiecriterium.
Een verwijderde leidinggevende telt daar nog als bekend, want die medewerker heeft geldige versies.
Zijn eenheid blijft dus in Gold, met een `manager_employee_id` zonder actuele medewerker.
De eenheid afkeuren zou al haar contracten meenemen, en dat is een zwaarder gevolg dan een open verwijzing.
Voor een verwijderde bovenliggende eenheid geldt hetzelfde.

### 4.5 Gold

`add_validity` krijgt één uitbreiding.
Heeft de invoer een kolom `deleted_at`, dan wordt `valid_to` het vroegste van de volgende versie en `deleted_at`.
Zonder die kolom doet de functie precies wat zij nu doet.
`is_current` blijft waar als `valid_to` leeg is (`silver.py:108`).
De drie builders nemen `deleted_at` mee tot en met `add_validity` als de kolom bestaat.
De Gold-kolommen veranderen niet.

| Gebeurtenis | Gevolg in Gold |
|:---|:---|
| UPDATE zonder nieuwe `mutatiedatum` | De vorige versie sluit, en er komt een nieuwe actuele versie. |
| DELETE | De actuele versie krijgt `valid_to` met het tijdstip van de DELETE, en de sleutel heeft geen actuele rij meer. |
| INSERT van dezelfde sleutel na een DELETE | Er komt een nieuwe actuele versie, en de historie toont het gat. |
| Ongeldige UPDATE | De laatste geldige versie blijft actueel, net als in pad A (`tests/projects/hhs_hr/etl/test_gold.py:204-210`). |
| Ongeldige UPDATE, daarna DELETE | De laatste geldige versie sluit op het tijdstip van de DELETE. |

`gold.hr_contract` leest in pad D `silver.hr_employment_linked` in plaats van `silver.hr_employment`.
Een factory met de Silver-key als argument bouwt het asset voor beide paden, zodat de logica op één plek blijft.

**`modified_at` van een medewerker.**
Deze kolom is nu het maximum van de wijzigingstijden van de persoon en zijn contracten (`gold.py:316-327`).
Een verwijderd contract verandert de fte van de persoon, maar verhoogt dat maximum niet (gemeten).
De builder neemt daarom ook `valid_to` van de contractversies mee in het maximum.
In pad A verandert dat niets, want daar is elke gevulde `valid_to` de `modified_at` van een latere versie van hetzelfde contract (`silver.py:106-107`).
Die gelijkheid geldt zolang een contract bij dezelfde medewerker blijft, want `valid_to` volgt per contract en het maximum per medewerker. *(eigen keuze na spec-review, r1-f6)*
Verhuist een contract in pad A naar een andere medewerker, dan telt de vorige medewerker het tijdstip van die verhuizing mee, omdat hij een contract verloor.
De bron van de demo doet dat niet, want elk contractnummer begint met het nummer van zijn medewerker.
De meting op de seed is daarvoor geen bewijs, omdat de seed één versie per contract heeft.
Een eigen test met meer versies dekt deze gelijkheid (§8).

### 4.6 Gold-ODS

De code van de ODS verandert niet.
Een afgesloten medewerker is niet meer actueel, en `project` verwijdert zijn rij in dezelfde transactie als de andere wijzigingen (`gold_ods.py:109-111`).
De check `ods_matches_gold` vergelijkt daarna het aantal rijen en de checksum (`gold_ods.py:49-55`).

### 4.7 Platinum

De code van Platinum verandert niet.
Een verwijderde medewerker, een verwijderd contract en een contract zonder verwijzing tellen niet mee, omdat Gold er geen actuele contractrij voor heeft.
Zonder de afsluiting uit §4.3 zou de fte van een verwijderde medewerker met een achtergebleven contract blijven meetellen.

### 4.8 API

`GET /persons/{person_id}` geeft na een DELETE en een geslaagde run een 404 als `application/problem+json`.
`GET /persons` toont de persoon dan ook niet.
De ODS bevat alleen de actuele stand, en een antwoord met een status zou een nieuwe kolom en een eigen API-veld vragen.
Na een nieuwe INSERT met dezelfde sleutel geeft hetzelfde adres weer 200, want de `personId` volgt uit de sleutel (`rules.py:36-47`).
Een medewerker van wie alleen de contracten verwijderd zijn, geeft 200 met `fte` 0 en een lege lijst contracten.

De route doet losse leesacties met autocommit (`projects/hhs-hr/src/api/ods.py:82`).
Verwijdert een run de rij tussen het opzoeken van de sleutel en het lezen van de medewerker, dan faalt `[0]` op een lege lijst en volgt een 500 (`projects/hhs-hr/src/api/oeapi.py:215-217`, `:140-143`).
In pad D kan dat voorkomen.
De routes voor één persoon en één organisatie geven daarom ook een 404 als de tweede leesactie geen rij oplevert.

`changed_since` meldt geen verwijderde personen.
Een afnemer die verwijderingen moet verwerken, vergelijkt de volledige lijst.

### 4.9 Quarantaine

| Tabel | Bron in pad D |
|:---|:---|
| `quarantine.hr_person` | `silver.hr_person_rejected` |
| `quarantine.hr_organisation` | `silver.hr_organisation_rejected` |
| `quarantine.hr_employment` | `silver.hr_employment_rejected` en `silver.hr_employment_unlinked` |

Eén tabel per entiteit houdt de check `no_rejected_rows` en het demoscript bruikbaar in beide paden.
De regelnaam zegt in welke stap de rij afviel.
Een contract staat hoogstens één keer in de tabel, omdat een rij die in Silver afviel niet meer in `link_employments` komt.
`quarantine.hr_employment` heeft in pad D geen kolomlineage, omdat `passthrough_lineage` maar één bovenliggende tabel kent (`lineage.py:29-43`).

## 5. Volgorde, idempotentie en herstart

### 5.1 Volgorde van gebeurtenissen

Per sleutel bepaalt `(_kafka_partition, _kafka_offset)` de volgorde.
Elk topic heeft één partitie (`deploy/docker/hhs-kafka-init.sh:16-19`, `:27-29`).

`_cdc_ts_ms` heeft een resolutie van een milliseconde.
In de opgenomen events hebben de UPDATE en de DELETE van `999001` dezelfde waarde, `1797964002647` (`tests/projects/hhs_hr/etl/fixtures/debezium/employee.json`).
Alleen op tijd sorteren kan die twee dus verwisselen.
`changed_at` is daarom minstens een microseconde later dan het vorige event van dezelfde sleutel, ook als de klok van de bron terugloopt.
Zo blijft elke versie bewaard, en is `(sleutel, modified_at)` uniek (gemeten).

Tussen de topics bestaat geen volgorde.
Een run kan een contract lezen en de medewerker uit dezelfde transactie nog niet.
Het contract staat dan één run in quarantaine en komt daarna alsnog in Gold.

### 5.2 Idempotentie

- Bronze leest vanaf de bewaarde offset, en een tweede run zonder berichten voegt niets toe (`tests/projects/hhs_hr/etl/test_cdc_assets.py:76-82`).
- `change_versions` houdt één rij per offset, dus een dubbel geladen bericht verandert Silver niet.
- Silver, Gold en Platinum zijn een volledige opbouw uit Bronze.
- De ODS krijgt precies de actuele Gold-rijen (`ods.py:107-116`).

Dezelfde Bronze geeft op dezelfde dag dus dezelfde Gold-, ODS- en Platinum-inhoud.
De peildatum van status, primaire eenheid en fte is vandaag (`gold.py:480`, `platinum.py:92`).

### 5.3 Herstart en wisselen van pad

| Situatie | Gedrag |
|:---|:---|
| Een run stopt halverwege | De ODS houdt de laatste volledige stand. De volgende run bouwt alles opnieuw op. |
| Eerste run van pad D op een bestaande stack | Gold wordt opgebouwd uit de events. De historie op `mutatiedatum` verdwijnt, en `modified_at` van alle personen verandert. Een afnemer met `changed_since` krijgt daardoor één keer iedereen. |
| Terug naar pad A | `bronze.hr_<tabel>` en de cursor zijn er nog. De volgende run laadt de nieuwere rijen en vervangt Silver en Gold. Een DELETE is dan weer onzichtbaar. |
| Nieuwe snapshot door Debezium | Elke rij krijgt een extra versie met dezelfde inhoud en een nieuwe `modified_at`. |
| `seed reset` en `seed init` | `drop_tables` verwijdert eerst de rijen (`projects/hhs-hr/src/seed/source.py:65-76`). Gold toont de oude rijen als afgesloten historie en de nieuwe als actueel. |

De laatste rij is gemeten: na een verwijdering en een nieuwe INSERT van alles telt Gold 21 eenheden, 212 contracten en 200 medewerkers als actueel, met een lege quarantaine.
De topics bewaren alles (`deploy/docker/hhs-kafka-init.sh:27-29`), dus de historie groeit met elke reset.

## 6. Foutafhandeling

| Fout | Gedrag |
|:---|:---|
| Kafka of een topic is onbereikbaar | De Bronze-stap faalt (`cdc.py:275-278`, `:299-306`), de run faalt en de ODS blijft staan. |
| Een event is onleesbaar | `parse_change` geeft een `ValueError` met de positie (`cdc.py:138-140`), en de run faalt. Een kapotte envelope heeft geen betrouwbare rij voor quarantaine. |
| Een rij schendt een regel | De rij gaat naar quarantaine en de run slaagt met een waarschuwing (`quarantine.py:42-47`). |
| Een topic is nog leeg | De Bronze-tabel ontbreekt, en Dagster slaat de assets erna over (`cdc.py:343`, `:364-369`). |
| Debezium loopt achter | De run leest tot de high watermark van dat moment (`cdc.py:282-288`), en de volgende run haalt de rest op. |
| Gold is ouder dan dertig minuten | De bestaande freshness check faalt (`freshness.py:13`, `:19-23`). |

Een mislukte ODS-stap draait volledig terug, omdat alle tabellen in één transactie staan (`gold_ods.py:109-111`).

## 7. Demo en demoscript

`seed cdc-demo` voegt een medewerker toe, wijzigt hem en verwijdert hem direct (`projects/hhs-hr/src/seed/source.py:170-187`).
Na één run is daarvan alleen het eindresultaat zichtbaar in de API.
Twee nieuwe seed-commando's tonen de stappen apart, op medewerker `100050`.
Die medewerker heeft één actief contract, is geen leidinggevende en komt in geen ander seed-commando voor.

| Commando | Actie in de bron | Na de run |
|:---|:---|:---|
| `cdc-update` | wijzigt `achternaam` en laat `mutatiedatum` staan | De nieuwe naam staat in Gold en in `GET /persons/{person_id}`. |
| `cdc-delete` | verwijdert de medewerker en laat zijn contract staan | Gold is afgesloten, de API geeft 404 en contract `100050-1` staat in quarantaine met `person_deleted`. |

Beide commando's geven een `SourceStateError` als de medewerker niet in de verwachte staat is.

`e2e/test_demo.py` moet op beide paden slagen, omdat de Beelink-stack de overlay van pad D laadt (`docs/demo/beelink-runbook.md:120`).

- Stap 2 verwacht precies twee versies van een contract (`e2e/test_demo.py:182-184`). In pad D staat er ook historie van vóór de reset. De test selecteert voortaan versies zonder einde of met een einde na het begin van de stap.
- Stap 3 en 4 kijken alleen naar actuele Gold-rijen (`e2e/test_demo.py:212-213`, `:227-232`), om dezelfde reden.
- Na elk seed-commando wacht het script in pad D tot de som van de eindoffsets van de drie topics is gestegen en drie seconden stil staat, met een maximum van zestig seconden. Zo wint de run niet van Debezium.
- Het script herkent pad D aan het asset `bronze/hr_cdc_employee` in de code location, via GraphQL. Het leest de eindoffsets in de service `dagster-code-hhs`, met de `HR_CDC_*`-instellingen van die service. Het leest de beginstand vóór het seed-commando. Stijgt de som binnen zestig seconden niet, dan faalt de stap met een melding. *(eigen keuze na spec-review, r1-f1)*
- Een nieuwe stap voert `cdc-update` en `cdc-delete` uit, met een run na elk commando. Pad A slaat deze stap over.
- Die stap komt als laatste, na stap 5, omdat contract `100050-1` daarna in quarantaine blijft en stap 3 en 4 een vaste inhoud van de quarantaine verwachten (`e2e/test_demo.py:210-211`, `:233`). *(eigen keuze na spec-review, r1-f9)*
- `stopped_schedule` pauzeert alleen nog het schedule van de keten (`e2e/stack.py:539`).

## 8. Teststrategie

Alle tests draaien offline met synthetische data.
De assettests gebruiken de bestaande fixtures voor Postgres, DuckLake en de nagebootste consumer (`tests/projects/hhs_hr/etl/conftest.py:21-54`, `:139-192`).
De events komen uit de seed, omdat de opgenomen events maar enkele rijen hebben.

| Laag | Wat de test bewijst |
|:---|:---|
| `change_versions` | volgorde op offset bij gelijke en teruglopende tijd, één rij per offset, `deleted_at` per versie, INSERT na DELETE |
| Silver | elke regel per rij keurt af, en een afgekeurde rij die daarna verwijderd is, heeft `superseded = true` |
| `link_employments` | één test per regel uit §4.3, een verwijzing die later komt, een verwijzing die verdwijnt en terugkomt, en een niet-gekoppelde versie met daarna een afgekeurde versie |
| `add_validity` | afsluiten op `deleted_at`, en dezelfde uitkomst als nu zonder die kolom |
| Gold | UPDATE zonder nieuwe `mutatiedatum`, DELETE, en `modified_at` van de medewerker na een verwijderd contract |
| Gold in pad A | `valid_to` meenemen verandert `modified_at` niet bij een contract met meer versies |
| ODS en Platinum | de rij van een verwijderde medewerker verdwijnt en zijn fte telt niet meer mee |
| API | 200 met de nieuwe naam na de UPDATE, 404 na de DELETE, en 404 als de rij tussen twee leesacties verdwijnt |
| Keten | twee runs op dezelfde events geven gelijke inhoud, zonder `run_id` |
| Definitions en jobs | de keys per pad volgens §4.1, en één ketenjob in beide paden |
| Seed | `cdc-update` laat `mutatiedatum` staan, en `cdc-delete` verwijdert alleen de medewerker |

Deze bestaande tests veranderen mee:

- `tests/projects/hhs_hr/etl/test_orchestration.py:50-87`, over de aparte CDC-job en het CDC-schedule;
- `tests/projects/hhs_hr/etl/test_definitions.py:98-106`, over de keys met een broker;
- `tests/e2e/test_stack.py:297-356`, over het pauzeren van twee schedules.

Op de Beelink draait de bouwer na de uitrol `just beelink-run hhs-demo`.
De PR noemt de gemeten uitkomsten, en of het een upgrade of een nieuwe installatie was.

## 9. Bewijs dat pad A gelijk blijft

1. **Registratie.** `test_graph_holds_all_layers` en `test_job_selects_chain_without_freshness` blijven ongewijzigd groen (`tests/projects/hhs_hr/etl/test_definitions.py:34-47`, `tests/projects/hhs_hr/etl/test_orchestration.py:39-47`).
2. **Bestaande tests.** De tests van Silver, Gold, quarantaine, ODS en Platinum voor pad A blijven ongewijzigd groen. Moet de bouwer er een aanpassen, dan is dat een signaal dat pad A verandert.
3. **Volgorde van regels.** Een nieuwe test legt de volledige volgorde van de contractregels van pad A vast.
4. **Vergelijking.** De bouwer draait de keten van pad A op commit `578dd43` en op de branch, na `init`, `mutate-fte`, `inject-bad` en `fix-bad`. De vergelijking dekt schema en inhoud van alle tabellen van Silver, quarantaine, Gold, ODS en Platinum. De kolommen `_dlt_load_id`, `_dlt_id` en `run_id` tellen niet mee. Tijdstippen uit `now()` tellen alleen mee op volgorde.
5. **Compose.** De diff raakt `docker-compose.yml`, `docker-compose.override.yml` en `docker-compose.hhs.yml` niet.
6. **Echte stack.** De bouwer draait `just hhs-up` en `just hhs-demo` op een machine zonder de overlay van pad D. De Beelink laadt die overlay altijd en telt hier niet als bewijs. Is er geen andere machine, dan meldt de PR dat dit deel niet getest is en blijft het criterium open.

Het prototype gaf voor de seed in beide routes dezelfde inhoud van Gold, op `modified_at`, `valid_from` en `valid_to` na, en een gelijke `platinum.fte_per_ou` (gemeten).
Dat toont dat de routes op de seed overeenkomen, en het vervangt de punten hierboven niet.

## 10. Acceptatiecriteria

| Criterium uit het issue | Onderdeel | Bewijs |
|:---|:---|:---|
| Een UPDATE zonder nieuwe `mutatiedatum` is na de run zichtbaar in Gold en in `GET /persons/{id}`. | §4.2, §4.5, §4.6, §4.8 | tests voor Gold en API (§8), en `cdc-update` in het demoscript (§7) |
| Een DELETE sluit de actuele versie in Gold af, en de API geeft de persoon niet meer als actieve medewerker. | §4.2, §4.5, §4.6, §4.8 | tests voor Gold, ODS en API (§8), en `cdc-delete` in het demoscript (§7) |
| Een ongeldige rij staat in quarantaine, en een rij zonder geldige verwijzing komt niet in Gold. Een test per geval bewijst dat. | §4.2, §4.3, §4.9 | een test per regel (§8) |
| `just hhs-up` zonder pad D geeft dezelfde uitkomsten als voorheen. | §4.1 | de zes punten van §9 |

"Zonder geldige verwijzing komt niet in Gold" geldt voor versies die nooit een geldige verwijzing hadden.
Een versie waarvan de verwijzing later verdween, blijft alleen als afgesloten historie staan (§4.3).

## 11. Documentatie

- `docs/demo/beelink-runbook.md`: één job, de nieuwe seed-commando's, en Gold bij een vervallen slot.
- `docs/demo/beelink-runbook.md:148`: een `seed reset` haalt een rij die tijdens een vervallen slot verdween niet weg, omdat de topics het oude INSERT zonder DELETE bewaren. Het herstel is de sleutel in de bron opnieuw toevoegen en weer verwijderen, of de topics opnieuw aanmaken. *(eigen keuze na spec-review, r1-f7)*
- `deploy/docker/docker-compose.pad-d.yml:174-175`: het commentaar zegt dat een Kafka-storing in pad D de ketenjob laat falen. *(eigen keuze na spec-review, r1-f8)*
- `docs/reference/hr-model.md`: de betekenis van `modified_at` en `valid_to` in pad D, en de regels van §4.3.
- `docs/reference/oeapi-mapping.md`: 404 na een DELETE, en `changed_since` zonder verwijderde personen.
- `docs/reference/keuzes-nu-en-later.md:25`: Debezium loopt nu tot en met Gold.
- `projects/hhs-hr/contracts/`: de beschrijvingen van `modified_at`, `valid_to` en `is_current`.
- `DEMO-CHANGES.md`: een rij per gewijzigd SRDP-bestand, zoals het `Justfile` met de nieuwe commando's.

## 12. Eigen keuzes

De maintainer heeft deze keuzes niet bekeken en kan ze terugdraaien.

| Keuze | Reden |
|:---|:---|
| Geen tweede schakelaar naast `HR_CDC_BOOTSTRAP_SERVERS` | Twee variabelen kunnen elkaar tegenspreken. |
| Pad D vult dezelfde Silver- en Gold-keys | Afnemers, checks en events hoeven geen pad te kennen. |
| `bronze.hr_<tabel>` draait niet in pad D | Gold leest de tabellen niet, en de bron krijgt zo één lezer. |
| Eén ketenjob in pad D | Eén job voorkomt twee schrijvers op Bronze en houdt de jobnaam in events gelijk. |
| `modified_at` is het tijdstip van de wijziging in de bron | `changed_since` mist anders een UPDATE zonder nieuwe `mutatiedatum`. |
| Strikt oplopende tijd per sleutel | Twee events in dezelfde milliseconde komen voor in de opgenomen data. |
| Twee aparte tabellen voor de verwijzingen | De stap van Silver naar Gold is zichtbaar in de lineage, en Gold houdt zijn logica. |
| De controle van medewerker op eenheid loopt via het contract | De bron heeft geen eigen verwijzing van medewerker naar eenheid. |
| `cost_centre_unknown` verhuist mee | Pad D houdt zo dezelfde controles als pad A. |
| Eigen regels voor een verwijderde verwijzing | De reden zegt of een verwijzing nooit bestond of verdween. |
| Een achtergebleven contract sluit mee met zijn medewerker of eenheid | Platinum telt anders fte van een verwijderde medewerker. |
| 404 na een DELETE | De ODS bevat alleen de actuele stand. |
| 404 als de rij tussen twee leesacties verdwijnt | Een DELETE kan anders kort een 500 geven. |
| Nieuwe commando's `cdc-update` en `cdc-delete` | `cdc-demo` laat na één run geen tussenstand zien. |

## 13. Bekende beperkingen

- `max_modified_at` in het Gold-event stijgt niet door alleen een DELETE van een medewerker. Een afnemer die op dat veld wacht, ziet de verwijdering dus niet.
- Komt een verwijderde of ontbrekende eenheid later binnen, dan herleeft het contract met zijn oude `modified_at`. `changed_since` meldt de medewerker dan niet. `modified_at` van de medewerker kan daarbij ook teruggaan naar een eerdere waarde.
- Een verloren Kafka-volume vraagt een `seed reset`, omdat de bewaarde offsets dan niet meer bij de topics horen.
