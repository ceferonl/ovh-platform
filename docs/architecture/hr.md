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

Op de route met Debezium gebruikt goud de zilverassets uit `projects/hr/src/etl/cdc_silver.py`, die zelf versies opbouwen uit brons.
Een afgekeurde rij verdwijnt op die route ook uit quarantaine als de bron de rij daarna verwijdert.

### Goud-events

Is `GOLD_EVENTS_BOOTSTRAP_SERVERS` gezet, dan voegt `projects/hr/src/etl/definitions.py` de sensor voor [goud-events](integration.md#goud-events-en-leveringen) toe.

## Invarianten

- De controle op de ODS faalt als daar een medewerker uit goud ontbreekt: `tests/projects/hr/etl/test_gold_ods.py:test_ods_check_fails_on_missing_row`.
- Een CDC-bericht over een medewerker dat twee keer in brons staat, geeft één versie: `tests/projects/hr/etl/test_cdc_silver.py:test_duplicate_offset_is_one_version`.
- `hr_model` importeert de keten, Dagster, de seed, het dashboard en de API niet: `tests/test_boundaries.py:test_hr_model_imports_no_etl`.
- Een contract telt nog mee op zijn einddatum: `tests/projects/hr/hr_model/test_rules.py:test_end_on_reference_date_is_active`.
- Een medewerker met gelijktijdige contracten in twee afdelingen telt in de bovenliggende eenheid één keer: `tests/projects/hr/etl/test_platinum.py:test_concurrent_employee_counts_once`.

## Waar je begint met lezen

- `projects/hr/src/etl/definitions.py` voegt de assets, checks, jobs, sensoren en geplande runs van Dagster samen.
- `projects/hr/src/hr_model` bevat de regels en de mapping.
- `projects/hr/src/etl/gold_ods.py` zet goud in de ODS en controleert het resultaat.
- `projects/hr/contracts` bevat de datacontracten van de goudtabellen.

## Afgewezen aanpakken

Er is geen ADR over het HR-domein.
[Issue #595](https://github.com/ceferonl/polder/issues/595) verwerkt de oude specs van dit gebied.

## Bekende valkuilen

- De route zonder CDC mist een wijziging die `mutatiedatum` niet ophoogt, en ziet geen verwijderde rijen.
- De status van een medewerker en de cijfers in platinum gelden voor de datum van vandaag in UTC, dus een latere run kan andere cijfers geven zonder wijziging in de bron.
- Een fout in de organisatieboom houdt de volgende assets niet tegen, want de controle `organisation_tree_is_valid` blokkeert niet.
- `just hr-seed init` weigert een bron die al gevuld is.
- `just hr-seed reset` verwijdert ook de schema's in het lake, dus de geschiedenis van het dashboard begint daarna opnieuw.
