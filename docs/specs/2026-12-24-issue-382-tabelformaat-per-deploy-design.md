# Tabelformaat per deploy: DuckLake of Iceberg (#382)

## Doel en waarom

De demo draait op DuckLake met DuckDB 2.0.
De spikes #94, #163, #164, #226 en #247 tonen dat Iceberg met Lakekeeper op OVHcloud werkt, en het advies in `docs/reference/keuzes-nu-en-later.md` is Iceberg voor een platform in productie.
De HR-keten draait er nog niet op.

Het doel is een stapsgewijze migratie naar Iceberg.
Daarvoor kiest elke deploy één tabelformaat met één instelling, en blijft DuckLake werken tot de migratie klaar is.
Als tussenstap draaien beide formaten in één stack op dezelfde brondata, zodat een test de uitkomsten kan vergelijken.

Een tweede doel is dat geen project meer weet welk formaat eronder ligt.
Nu lekt DuckLake op vijf plekken uit `src/srdp/io/ducklake.py` naar de projecten, en elke volgende stap in de migratie zou die plekken opnieuw raken.

## Doelen, niet-doelen en anti-doelen

Doelen:

- Eén instelling `LAKE_FORMAT` met de waarden `ducklake` en `iceberg` kiest het formaat per deploy. DuckLake is de standaard.
- Een interface in `src/srdp/io/` met een variant per formaat. Assets, dlt, het rapport, setup, de API, dbt en lineage gebruiken alleen die interface.
- Compose en de Helm-chart kunnen Lakekeeper meestarten als `LAKE_FORMAT=iceberg`.
- Een vergelijkingsopstelling in één Compose-stack met twee Dagster-code-locations, één per formaat, en een pariteitstest op Gold en Platinum.

Niet-doelen:

- Geen migratie van bestaande DuckLake-data naar Iceberg. Een deploy op Iceberg begint leeg en vult zich uit de bron.
- Geen tijdelijke toegang per tabel. OVHcloud heeft geen STS (spike #164), dus elke engine krijgt een eigen S3-sleutel.
- Geen onderhoud van Iceberg-tabellen, zoals compaction en het opruimen van snapshots. Dat is spike #369.
- Geen Flink en geen Trino in de stack. Die blijven spikes.
- Geen derde formaat, zoals Delta Lake. De interface hoeft daar niet op voorbereid te zijn.

Anti-doelen, die het werk mislukt maken ook als het technisch draait:

- Een project bevat na afloop nog een `if` op het formaat, of roept nog een functie aan die alleen DuckLake kent.
- De standaard-deploy op DuckLake gedraagt zich anders dan nu, of wordt minder veilig.
- Een app kan op Iceberg schrijven of tabellen verwijderen, waar dat op DuckLake niet kan.

## Huidige toestand

`src/srdp/io/storage.py` heeft al een wisselpunt, `StorageBackend`, met de varianten `local` en `s3`.
Dat wisselpunt gaat over de opslag, en niet over het tabelformaat.
Het formaat zit vast in `src/srdp/io/ducklake.py`, dat de catalogus koppelt (`create_connection`, `setup_ducklake`, `attach_catalog`), opties zet (`ducklake_set_option`), de catalogus aanmaakt (`initialize_catalog`) en de IO-manager levert (`DuckLakeIOManager`).

De plekken waar DuckLake buiten dat bestand uitlekt:

| Plek | Wat er DuckLake-specifiek is |
|---|---|
| `projects/hhs-hr/src/etl/ingest.py`, `cdc.py` | De dlt-destination `ducklake` met `DuckLakeCredentials` |
| `projects/hhs-hr/src/report/data.py` | `ducklake_snapshots('ducklake')` en `AT (VERSION => ?)` op een snapshot van de hele catalogus |
| `src/srdp/setup/catalog.py`, `bootstrap.py` | De catalogus als PostgreSQL-database met een writer- en een reader-rol |
| `src/srdp/api/main.py`, `projects/hhs-hr/src/seed/lakehouse.py`, `projects/cbs-example` | De alias `ducklake` in SQL en `information_schema` |
| `src/srdp/lineage/openlineage_bridge.py`, `projects/hhs-hr/src/etl/uc3_check.py`, `openmetadata*.py` | De namespace `ducklake` in datasetnamen van Marquez en OpenMetadata |
| `src/srdp/io/dbt_plugin.py`, `src/srdp/io/extensions.py` | `attach_catalog` en de extensie `ducklake` in de image |

Een verschil tussen de formaten bepaalt het ontwerp van de time travel.
In DuckLake hoort één snapshot-id bij de hele catalogus.
In Iceberg heeft elke tabel eigen snapshots, die DuckDB toont met `iceberg_snapshots(tabel)` en leest met `AT (VERSION => id)`.
Het rapport moet daarom snapshots per tabel opvragen.

Het woord "profiel" is in de repo al bezet door de profielen `lakehouse` en `integratie` van de testset (#341, #375).
Dit ontwerp spreekt daarom van tabelformaat.

## Aanpakken

1. **Eén interface met een keuze per deploy (gekozen).**
   Een `Protocol` in `src/srdp/io/` met de varianten `DuckLakeCatalog` en `IcebergCatalog`, naar het patroon van `StorageBackend`.
   Dit dicht de lekken op één plek, en de vergelijking in één stack volgt eruit door dezelfde code twee keer met een ander `LAKE_FORMAT` te starten.
   Het kost het meeste werk vooraf, omdat alle zes plekken uit de tabel om moeten en Compose en de chart samen mee moeten.
2. **Een kopie van het project voor Iceberg.**
   `projects/hhs-hr-iceberg` naast het huidige project maakt de vergelijking direct mogelijk.
   Alle logica staat dan dubbel en de lekken blijven, wat ingaat tegen de regel om herhaalde logica op één plek te zetten.
3. **Een vertakking in `ducklake.py`.**
   Een `if` op het formaat bij de koppeling, met Iceberg onder dezelfde alias, is snel.
   De lekken in dlt, time travel en setup blijven verspreid over de projecten, dus elke volgende stap raakt weer overal code.

De gebruiker koos aanpak 1, omdat alleen die per deploy kiest en de lekken dichtmaakt.

## Ontwerp

### De interface

Een `Protocol`, werknaam `LakeCatalog`, in een nieuwe module `src/srdp/io/lake.py`.
Het levert alles wat een project of platformcode nu rechtstreeks van DuckLake vraagt:

- een DuckDB-verbinding met de catalogus gekoppeld onder één vaste alias, voor een schrijver en voor een lezer;
- het lijstje snapshots van één tabel, met id en tijdstip, en het lezen van een tabel op een snapshot;
- de dlt-destination voor Bronze;
- de setup-stap die de catalogus klaarzet;
- de namespace voor lineage.

`ducklake.py` wordt de variant `DuckLakeCatalog` en houdt zijn huidige gedrag.
`iceberg.py` wordt de variant `IcebergCatalog`, op basis van het `ATTACH ... (TYPE iceberg, ENDPOINT ...)` uit spike #94.
Een fabrieksfunctie leest `LAKE_FORMAT` aan de rand en geeft de juiste variant.
De IO-manager wordt `LakeIOManager` en werkt op de verbinding uit de interface. Hij blijft onder de sleutel `"io_manager"` geregistreerd.

`StorageBackend` blijft bestaan en blijft gaan over local of S3.
Beide varianten van `LakeCatalog` gebruiken hem voor de S3-sleutels.

### Alias en namespace

De alias in SQL wordt een constante op één plek, met dezelfde waarde voor beide formaten.
De namespace voor lineage is per formaat anders, zodat Marquez en OpenMetadata in de vergelijkingsstack de datasets van beide formaten uit elkaar houden.

### Schrijven en time travel

Het rapport vindt op beide formaten de vorige afwijkende stand van `platinum.fte_per_ou`, zoals #145 dat op DuckLake test.
Dit is een keuze van de ontwerper, omdat de migratie anders een geteste functie verliest.

De IO-manager schrijft nu elke asset met `CREATE OR REPLACE TABLE`.
Op DuckLake bewaart dat de historie, omdat één snapshot de hele catalogus dekt.
Op Iceberg maakt drop en create een nieuwe tabel met een lege historie.
`IcebergCatalog` overschrijft daarom op de bestaande tabel, met een DELETE en een INSERT in één commit, en past het schema aan als de kolommen veranderen.
De spikes testten `CREATE OR REPLACE`, `DROP` en transacties met meer statements niet op de REST-catalogus.
Stap 2 begint daarom met een korte probe op Lakekeeper die uitwijst welke vorm van overschrijven DuckDB 2.0 daar ondersteunt.

### dlt

Op DuckLake blijft de destination `ducklake`.
Op Iceberg schrijft dlt met `table_format="iceberg"` en een REST-catalogus in `iceberg_catalog_config`, naar Lakekeeper.
dlt kent op Iceberg de merge-strategieën `upsert` en `delete-insert`, en de bouwer controleert of Bronze en de CDC-tak daarmee hun huidige write disposition houden.

### Setup en rechten

Op DuckLake verandert setup niet.
Op Iceberg maakt setup het warehouse in Lakekeeper aan als het nog niet bestaat, en gebruikt Lakekeeper zijn eigen PostgreSQL-database in dezelfde instance, via `[setup]` in `srdp.toml`.

De schrijver en de lezer krijgen elk een eigen S3-sleutel met een policy op het prefix, zoals spike #164 adviseert.
De lezer mag op de catalogus niet schrijven of tabellen verwijderen.
Dat vraagt authenticatie en autorisatie op Lakekeeper, die de spikes uitzetten met `AUTHORIZATION_TYPE 'none'`.
Zonder die rechten mag de deploy op Iceberg niet starten, omdat de standaard veilig moet blijven.
Alleen een expliciete instelling in `srdp.toml` zet de autorisatie op Lakekeeper uit, zoals de platformregels toestaan.
De vergelijkingsopstelling en de pariteitstest gebruiken die instelling, zodat stap 3 niet op alle autorisatie van stap 2 wacht.
Dit is een keuze van de ontwerper.

Lakekeeper krijgt zijn database via `[setup]` in de PostgreSQL-instance van Compose en van de Bitnami-subchart.
Doelen met een externe of managed PostgreSQL, zoals OVHcloud en pad D, vallen buiten dit ontwerp.
Dit is een keuze van de ontwerper.

Elke nieuwe credential krijgt een Secret met een vaste naam in `deploy/secrets.toml`, naast de bestaande `srdp-ducklake-*`.

### Deploy

Compose start Lakekeeper alleen als `LAKE_FORMAT=iceberg`, via een Compose-profiel.
De chart krijgt `lakekeeper.enabled`, en een `validate`-regel weigert `LAKE_FORMAT=iceberg` zonder Lakekeeper.
Zo veranderen Compose en Kubernetes samen, zoals de platformregels vragen.
De DuckDB-image bevat dan ook de extensie `iceberg`, zodat geen container code downloadt bij de start.

Iceberg vraagt objectopslag.
In Compose draait `LAKE_FORMAT=iceberg` daarom alleen met het profiel `s3` en Garage.
Lakekeeper met Garage is niet getest, want spike #94 gebruikte silo.

De doelen voor stap 2 en 3 zijn Compose lokaal, de Beelink-test `tests/deploy/test_compose_beelink.py` en de gerenderde chart.
kind, OVHcloud en pad D volgen later.
Dit is een keuze van de ontwerper.

dbt en `projects/cbs-example` gaan via de interface en lekken DuckLake dan niet meer.
Op Iceberg draaien ze niet, omdat dbt-duckdb tabellen maakt met een tijdelijke tabel, een rename en een drop.
Met `LAKE_FORMAT=iceberg` geeft de dbt-plugin een duidelijke `NotImplementedError`.
Dit is een keuze van de ontwerper.

### Vergelijkingsopstelling

Een Compose-overlay zet Lakekeeper naast de DuckLake-catalogus in één stack, op dezelfde bron.
De Dagster van de stack blijft op één formaat.
Een tweede code-location met dezelfde projectcode valt af, omdat Dagster per asset-key één historie houdt en de runs, sensors en freshness van beide formaten dan door elkaar lopen.
Een prefix op de keys valt ook af, omdat die tabelnamen, lineage en sensors raakt en zo weer een formaatverschil in de code brengt.
Een tweede Dagster-instance valt af, omdat die zwaar is op de Beelink.

Een pariteitstest draait de keten per formaat in een tijdelijke Dagster-instance, op dezelfde synthetische seed, en vergelijkt Gold en Platinum per tabel, op rijen en waarden.
De CDC-tak gebruikt per formaat een eigen Kafka-consumer-group, zodat de runs elkaars offsets niet verschuiven.
Dit is een keuze van de ontwerper.
De test is een `just`-recipe en geen CI-gate, omdat hij de hele keten met Kafka, de CDC-bron en Lakekeeper nodig heeft.
Dit is een keuze van de ontwerper.

### Stappen

De migratie gaat in stappen, met elk een eigen PR en een groene standaard-deploy op DuckLake:

1. De interface en `DuckLakeCatalog`, met alle zes plekken omgezet. Het gedrag verandert niet en de bestaande tests blijven groen.
2. `IcebergCatalog` met Lakekeeper in Compose en de chart, inclusief rechten.
3. De vergelijkingsopstelling en de pariteitstest.
4. Later, en buiten dit ontwerp: Iceberg als standaard, en daarna DuckLake eruit.

## Beperkingen

- Compose en Kubernetes veranderen samen in de SRDP-bestanden. Na elke Compose-wijziging draait `uv run pytest tests/deploy/test_compose_beelink.py`.
- Geen secret in `srdp.toml` of in de repo. Elke credential komt uit een Secret in `deploy/secrets.toml`.
- Elke runtime-image blijft op een `dhi.io`-basis, vastgepind op digest.
- Elke wijziging komt in `DEMO-CHANGES.md`.

## Aan de bouwer

- De precieze methodes en namen van `LakeCatalog`, zolang de lijst onder "De interface" erin past.
- De waarde van de vaste alias, en hoe de bestaande lineage-identiteiten met namespace `ducklake` meegaan.
- Welke Lakekeeper-versie en welke vorm van autorisatie, zolang de lezer niet kan schrijven.
- De vorm van de pariteitstest, zolang hij Gold en Platinum per tabel vergelijkt.
