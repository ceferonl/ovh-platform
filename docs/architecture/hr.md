---
area: hr
summary: Beschrijft het HR-domein, van een nagebootste HR2Day-bron tot het dashboard.
paths:
  - path: projects/hr
    summary: Bevat de HR-keten, het HR-model, de seed met fictieve data en het dashboard.
---

# HR

<!-- lighthouse:begin architecture -->
| Unit | Description |
|---|---|
| [projects/hr](../../projects/hr) | Bevat de HR-keten, het HR-model, de seed met fictieve data en het dashboard. |
<!-- lighthouse:end architecture -->

## Wat het doet

`projects/hr` is het voorbeelddomein van de demo.
Het brengt medewerkers, contracten en organisatie-eenheden van een bron naar een dashboard en een API.
Alle data is synthetisch.
`projects/hr/src/seed` maakt de medewerkers met Faker en een vaste seed, zodat elke keer dezelfde rijen ontstaan.

### De bron

De bron is een Postgres-database met de tabellen `organisation_unit`, `employee` en `contract`.
De velden volgen HR2Day, en er is geen koppeling met HR2Day zelf.
[Het HR-model](../reference/hr-model.md) beschrijft de entiteiten en hun herkomst.

### Het HR-model

`projects/hr/src/hr_model` bevat de regels die de keten en de API delen, zoals wanneer een contract actief is.
Het bevat ook de mapping naar `Person` en `Organisation` van OEAPI, met de eigen velden in het profiel `x-ceda-hr`.
[Mapping van het HR-model naar OEAPI](../reference/oeapi-mapping.md) legt de velden vast, en [API](api.md#oeapi) beschrijft de API.

### Gevoelige velden

De demo pseudonimiseert niets, en alle data is synthetisch.
De bron heeft geen BSN, salaris of verzuim.
Personeelsnummers, contractnummers en namen staan leesbaar in goud.
De laatste kolom geeft het advies voor een instelling met echte gegevens.

| Veld | Waar het nu in goud staat | Behandeling in het advies |
|---|---|---|
| Personeelsnummer | `employee_id` in `hr_employee` en `hr_contract`, `manager_employee_id` in `hr_employee` en `hr_organisation` | Pseudoniem, en het nummer in een afgeschermde koppeltabel |
| Contractnummer | `contract_id` in `hr_contract`, met het personeelsnummer erin | Eigen pseudoniem, en het nummer in de koppeltabel |
| Naam | `given_name`, `surname_prefix`, `surname` en `display_name` in `hr_employee` | Alleen in de koppeltabel |
| BSN | Niet geladen | Alleen in de koppeltabel |
| Schaal en salaris | Niet geladen | Aparte tabel met een eigen leesrecht |
| Verzuim, met datums en reden | Niet geladen | Aparte tabel met een eigen leesrecht, en een pseudoniem voor het verzuimnummer |

Het advies gaat over goud.
Brons, zilver, quarantaine en de ODS houden de echte waarden.
[Behandeling per veld](../reference/pseudonimisering.md#behandeling-per-veld) geeft het volledige advies, en [Lakehouse](lakehouse.md#pseudonimisering) beschrijft de techniek.

### Het dashboard

`projects/hr/src/report` is een Streamlit-app die `platinum.fte_per_ou` toont.
De app vergelijkt de huidige stand met een eerdere stand uit de geschiedenis van het lake.
Voor die vergelijking bewaart het [onderhoud](lakehouse.md#onderhoud) van deze tabel ook na de bewaartermijn de nieuwste 145 versies.
Een gebruiker kan de cijfers downloaden als CSV of Parquet.

## Hoofdstromen

### Van bron tot dashboard

De lagen zelf staan in [Lakehouse](lakehouse.md#lagen).

1. Brons neemt de rijen van de bron over, via een van de twee routes hieronder.
2. Zilver schoont personen, organisaties en dienstverbanden op, en zet afgekeurde rijen met de reden in [quarantaine](lakehouse.md#quarantaine).
3. Goud bouwt `hr_organisation`, `hr_contract` en `hr_employee` met een geldigheidsperiode per versie.
4. Platinum telt medewerkers en fte per organisatie-eenheid, met de onderliggende eenheden erbij.
5. De [ODS](lakehouse.md#ods) krijgt de actuele stand van de drie goudtabellen, en de OEAPI-API leest die.

[Een run van de keten](lakehouse.md#een-run-van-de-keten) beschrijft wanneer deze stappen draaien.
dlt schrijft de bronrijen zelf naar brons, buiten de IO-manager om.
De assets van zilver, quarantaine, goud en platinum schrijven hun tabel via `LakeIOManager`.
De versheidscontroles gelden voor goud en platinum.

### Twee routes naar brons

De instelling `HR_CDC_BOOTSTRAP_SERVERS` bepaalt de route.

- Zonder de instelling leest dlt de rijen met een nieuwere `mutatiedatum` dan de vorige keer.
- Met de instelling leest de keten de wijzigingen van Debezium, zoals [Integratie](integration.md#wijzigingen-uit-een-bron) beschrijft.

De setup van OpenMetadata volgt dezelfde instelling, zoals [OpenMetadata als datacatalogus](../reference/datacatalogus.md) beschrijft.

Op de route met Debezium gebruikt goud de zilverassets uit `projects/hr/src/etl/cdc_silver.py`, die zelf versies opbouwen uit brons.
Een afgekeurde rij verdwijnt op die route ook uit quarantaine als de bron de rij daarna verwijdert.
Op die route is `modified_at` het tijdstip van de wijziging in de bron.
Een verwijderde rij krijgt in goud een einddatum, en verdwijnt uit de ODS en uit platinum.
Een contract waarvan de medewerker of eenheid verwijderd is, sluit mee en staat in quarantaine.
[Het HR-model](../reference/hr-model.md#pad-d-cdc-tot-en-met-gold) geeft de regels per geval.

### Goud-events

Is `GOLD_EVENTS_BOOTSTRAP_SERVERS` gezet, dan voegt `projects/hr/src/etl/definitions.py` de sensor voor [goud-events](integration.md#goud-events-en-leveringen) toe.

## Invarianten

- De controle op de ODS faalt als daar een medewerker uit goud ontbreekt: `tests/projects/hr/etl/test_gold_ods.py:test_ods_check_fails_on_missing_row`.
- Een CDC-bericht over een medewerker dat twee keer in brons staat, geeft één versie: `tests/projects/hr/etl/test_cdc_silver.py:test_duplicate_offset_is_one_version`.
- `hr_model` importeert de keten, Dagster, de seed, het dashboard en de API niet: `tests/test_boundaries.py:test_hr_model_imports_no_etl`.
- Een contract telt nog mee op zijn einddatum: `tests/projects/hr/hr_model/test_rules.py:test_end_on_reference_date_is_active`.
- Een medewerker met gelijktijdige contracten in twee afdelingen telt in de bovenliggende eenheid één keer: `tests/projects/hr/etl/test_platinum.py:test_concurrent_employee_counts_once`.
- Op de route zonder Debezium staat elke bronsversie van een contract precies één keer in de geldige of de afgekeurde uitvoer van zilver: `tests/projects/hr/etl/test_silver.py:test_every_version_has_one_output`.
- Zilver toetst de kostenplaats van een contractversie aan de eenheden zoals die op de eigen `mutatiedatum` van die versie waren: `tests/projects/hr/etl/test_silver.py:test_contract_uses_unit_of_own_date`.
- Bij een gelijke `mutatiedatum` kiest goud de laatst geladen versie van een eenheid: `tests/projects/hr/etl/test_gold.py:test_gold_tie_uses_latest_load`.
- Een wijziging zonder nieuwe `mutatiedatum` bereikt goud via Debezium: `tests/projects/hr/etl/test_cdc_chain.py:test_update_without_mutatiedatum_reaches_gold`.
- Een verwijderde medewerker heeft geen actuele rij in goud en geen rij in de ODS, en telt niet meer mee in de fte van de eenheid in platinum: `tests/projects/hr/etl/test_cdc_chain.py:test_delete_closes_employee_everywhere`.
- Een contractversie van na de verwijdering van de medewerker komt niet in goud zolang de medewerker verwijderd is: `tests/projects/hr/etl/test_cdc_silver.py:test_link_after_delete_not_in_gold`.
- Een later Debezium-bericht over dezelfde medewerker krijgt in zilver altijd een latere wijzigingstijd, ook als de klok van de bron terugloopt: `tests/projects/hr/etl/test_cdc_silver.py:test_versions_rise_when_clock_goes_back`.
- Twee runs op dezelfde dag en dezelfde Debezium-berichten geven dezelfde inhoud, op de kolom `run_id` na: `tests/projects/hr/etl/test_cdc_chain.py:test_two_runs_give_same_content`.
- Dezelfde seed geeft dezelfde bronrijen: `tests/projects/hr/seed/test_generate.py:test_same_seed_gives_same_rows`.

## Waar je begint met lezen

- `projects/hr/src/etl/definitions.py` voegt de assets, checks, jobs, sensoren en geplande runs van Dagster samen.
- `projects/hr/src/hr_model` bevat de regels en de mapping.
- `projects/hr/src/etl/gold_ods.py` zet goud in de ODS en controleert het resultaat.
- `projects/hr/contracts` bevat de datacontracten van de goudtabellen.
- [Testresultaten van de HR-keten](../reference/hr-keten-testresultaten.md) leggen vast wat op 22 december 2026 op een draaiende stack is getest.

## Afgewezen aanpakken

De metingen in deze lijst zijn van 22 december 2026, op de data van de seed.

- Goud leest `silver.hr_cdc_<tabel>` niet.
  Die tabel kent alleen de actuele stand, dus goud zou voor de historie zijn eigen eerdere uitvoer moeten lezen.
- Er zijn geen aparte goudtabellen per route, omdat elke afnemer dan een keuze erbij krijgt.
- Er is geen tweede schakelaar naast `HR_CDC_BOOTSTRAP_SERVERS`, omdat twee instellingen elkaar kunnen tegenspreken.
- De tabellen `bronze.hr_cdc_*` hebben geen eigen job, omdat twee jobs dan tegelijk dezelfde tabellen en dezelfde dlt-state kunnen schrijven.
- De brontabellen hebben geen foreign keys.
  Zilver toetst de verwijzingen, en de seed moet daarvoor een foute verwijzing kunnen schrijven.
- Zilver toetst een contract niet aan het huidige type of de huidige kostenplaats van zijn eenheid.
  Een oude, geldige versie verdwijnt dan uit goud zodra een van beide verandert.
- Zilver keurt een contract niet af omdat het ouder is dan de eerste versie van zijn medewerker, eenheid of kostenplaats.
  De bron kent geen ontstaansdatum, en met die regel vielen 145 van de 212 contracten af.
- De regel `parent_unknown` werkt niet door in de boom.
  Met doorwerking liet één fout in de topeenheid 0 van de 21 eenheden over.
- Zilver keurt een eenheid niet af als haar leidinggevende verwijderd is, omdat al haar contracten dan ook afvallen.
- Zilver past titlecase niet op elke naam toe, omdat `McDonald` dan `Mcdonald` wordt.
  Alleen een naam die geheel in hoofdletters staat, wordt omgezet.
  Een tussenvoegsel binnen zo'n achternaam krijgt daarbij een hoofdletter, want een lijst met tussenvoegsels blijft gokwerk.

## Bekende valkuilen

- De route zonder Debezium mist een wijziging die `mutatiedatum` niet ophoogt, en ziet geen verwijderde rijen.
- De status van een medewerker en de cijfers in platinum gelden voor de datum van vandaag in UTC, dus een latere run kan andere cijfers geven zonder wijziging in de bron.
- Een fout in de organisatieboom houdt de volgende assets niet tegen, want de controle `organisation_tree_is_valid` blokkeert niet.
- `personId` is geen pseudoniem.
  Het is een `uuid5` van het personeelsnummer met een vaste namespace in `projects/hr/src/hr_model/rules.py`.
  Iedereen met de code vindt het nummer terug door alle personeelsnummers te proberen.
- Een verwijderde leidinggevende of bovenliggende eenheid blijft als verwijzing in goud staan.
- Komt een verwijderde eenheid terug of een ontbrekende eenheid alsnog binnen, dan is het contract actueel in goud met zijn oude `modified_at`.
  Goud toont geen gat in dat contract, en `modified_at` van de medewerker kan terugvallen naar een eerdere waarde.
  Een afnemer die daarna met een later tijdstip in `changed_since` vraagt, krijgt de medewerker niet.
- Niet elke verwijdering verhoogt `max_modified_at` in het goud-event, dus een afnemer die op dat veld wacht, mist er een deel van.
  In `gold.hr_employee` stijgt het veld niet door een verwijderde medewerker die op het moment van de DELETE geen actuele contractrij in goud had (`is_current`).
  In `gold.hr_contract` en `gold.hr_organisation` stijgt het door geen enkele verwijdering.
- Een wissel naar de route met Debezium bouwt goud op uit de berichten.
  De historie op `mutatiedatum` vervalt, en `changed_since` geeft één keer iedereen, voor een tijdstip van vóór de eerste snapshot.
- Een nieuwe snapshot van Debezium geeft elke rij een extra versie met dezelfde inhoud.
- Tussen de topics van Debezium bestaat geen volgorde.
  Een contract kan daardoor eerder binnenkomen dan zijn medewerker, en staat dan in quarantaine tot een run waarin de medewerker er wel is.
- Op de route met Debezium faalt de run van de keten als Kafka onbereikbaar is.
  De API geeft dan de laatste stand uit de ODS.
- `just hr-seed init` weigert een bron die al gevuld is.
- `just hr-seed reset` verwijdert ook de schema's in het lake, dus de geschiedenis van het dashboard begint daarna opnieuw.
  Op de route met Debezium komen de oude rijen uit de topics terug in goud, als afgesloten historie.
