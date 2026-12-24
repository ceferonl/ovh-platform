# Tabelformaat per deploy: DuckLake of Iceberg (#382)

## Doel en waarom

De demo draait op DuckLake met DuckDB 2.0.
De spikes #94, #163, #164, #226 en #247 tonen dat Iceberg met Lakekeeper op OVHcloud werkt, en het advies in `docs/reference/keuzes-nu-en-later.md` is Iceberg voor een platform in productie.
De HR-keten draait er nog niet op.

Het doel is een stapsgewijze migratie naar Iceberg.
Daarvoor kiest elke deploy één tabelformaat met één instelling, en blijft DuckLake werken tot de migratie klaar is.
Als tussenstap staan beide formaten in één stack op dezelfde brondata, zodat een test de uitkomsten kan vergelijken.

Een tweede doel is dat geen project meer weet welk formaat eronder ligt.
Nu lekt DuckLake uit `src/srdp/io/ducklake.py` naar de projecten, de apps en de platformcode (zie *Huidige toestand*), en elke volgende stap in de migratie zou die plekken opnieuw raken.

## Doelen, niet-doelen en anti-doelen

Doelen:

- Eén instelling `LAKE_FORMAT` met de waarden `ducklake` en `iceberg` kiest het formaat per deploy. DuckLake is de standaard.
- Een interface in `src/srdp/io/` met een variant per formaat. Assets, dlt, het rapport, setup, de API, dbt en lineage gebruiken alleen die interface.
- Compose en de Helm-chart kunnen Lakekeeper meestarten als `LAKE_FORMAT=iceberg`.
- Een vergelijkingsopstelling in één Compose-stack, met Lakekeeper naast de DuckLake-catalogus en de Dagster van de stack op één formaat, en een pariteitstest die de keten per formaat in een tijdelijke Dagster-instance draait en Gold en Platinum vergelijkt.

Niet-doelen:

- Geen migratie van bestaande DuckLake-data naar Iceberg. Een deploy op Iceberg begint leeg en vult zich uit de bron.
- Geen tijdelijke toegang per tabel. OVHcloud heeft geen STS (spike #164), dus elke engine krijgt een eigen S3-sleutel.
- Geen onderhoud van Iceberg-tabellen, zoals compaction en het opruimen van snapshots. Dat is spike #369.
- Geen Flink en geen Trino in de stack. Die blijven spikes.
- Geen derde formaat, zoals Delta Lake. De interface hoeft daar niet op voorbereid te zijn.

Anti-doelen, die het werk mislukt maken ook als het technisch draait:

- Een project bevat na afloop nog een `if` op het formaat, of roept nog een functie aan die alleen DuckLake kent. De controle is dat `git grep -n -E "srdp\.io\.ducklake|ducklake_snapshots|dlt\.destinations\.ducklake|DuckLakeCredentials" -- projects/ services/` na stap 1 geen treffer geeft. *(eigen keuze na spec-review, r1-f14)*
- De standaard-deploy op DuckLake gedraagt zich anders dan nu, of wordt minder veilig.
- Een app kan op Iceberg schrijven of tabellen verwijderen, waar dat op DuckLake niet kan.

## Huidige toestand

`src/srdp/io/storage.py` heeft al een wisselpunt, `StorageBackend`, met de varianten `local` en `s3`.
Dat wisselpunt gaat over de opslag, en niet over het tabelformaat.
Het formaat zit vast in `src/srdp/io/ducklake.py`, dat de catalogus koppelt (`create_connection`, `setup_ducklake`, `attach_catalog`), opties zet (`ducklake_set_option`), de catalogus aanmaakt (`initialize_catalog`) en de IO-manager levert (`DuckLakeIOManager`).

De plekken waar DuckLake buiten dat bestand uitlekt, gevonden met `git grep -l -E "srdp\.io\.ducklake|setup_ducklake|attach_catalog|DuckLakeSettings" -- projects src services`:

| Groep | Plekken | Wat er DuckLake-specifiek is |
|---|---|---|
| Ingest en CDC | `projects/hhs-hr/src/etl/ingest.py`, `cdc.py`, `definitions.py`, `probes/dlt_ducklake.py` | De dlt-destination `ducklake` met `DuckLakeCredentials`, en `make_*_assets` en de definities die `DuckLakeSettings` en `S3StorageSettings` doorgeven |
| Rapport | `projects/hhs-hr/src/report/data.py`, `app.py`, `__main__.py` | `ducklake_snapshots('ducklake')` met de filters `tables_created` en `schemas_created`, `AT (VERSION => ?)` op een snapshot van de hele catalogus, en `setup_ducklake` |
| Seed | `projects/hhs-hr/src/seed/lakehouse.py`, `__main__.py` | `DuckLakeSettings`, `attach_catalog` en `DROP SCHEMA ... ducklake.<schema>` |
| Apps | `projects/cbs-example/streamlit/app.py`, `notebooks/app.py`, `services/duckdb-ui/serve.py`, `src/srdp/api/main.py` | `setup_ducklake` en de alias `ducklake` in SQL en `information_schema` |
| Setup | `src/srdp/setup/catalog.py`, `bootstrap.py`, `garage.py` | De catalogus als PostgreSQL-database met een writer- en een reader-rol, en de sleutels `ducklake-writer` en `ducklake-reader` op de bucket `ducklake` |
| Lineage en catalogus | `src/srdp/lineage/openlineage_bridge.py`, `projects/hhs-hr/src/etl/event_sensor.py`, `uc3_check.py`, `openmetadata*.py` | De namespace `ducklake` in datasetnamen van Marquez en OpenMetadata, en `asset_key_path_to_table_ref` |
| dbt en images | `src/srdp/io/dbt_plugin.py`, `src/srdp/io/extensions.py`, `projects/cbs-example/src/etl/definitions.py` en de Dockerfiles van de apps | `attach_catalog`, `ducklake_io_manager` en de extensie `ducklake` in de image |

Ook de opslag zit aan DuckLake vast.
`LocalStorageBackend`, `S3StorageBackend`, `S3StorageSettings` met env-prefix `DUCKLAKE_S3_` en `get_storage_backend(settings: DuckLakeSettings)` staan in `ducklake.py`, terwijl alleen de basisklasse in `storage.py` staat.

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
   Het kost het meeste werk vooraf, omdat alle groepen uit de tabel om moeten en Compose en de chart samen mee moeten.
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
Stap 1 verplaatst `LocalStorageBackend`, `S3StorageBackend`, `S3StorageSettings` en `get_storage_backend` uit `ducklake.py` naar `storage.py`, zodat ze niet meer van `DuckLakeSettings` afhangen.
Beide varianten van `LakeCatalog` gebruiken ze voor de S3-sleutels.
DuckLake houdt het env-prefix `DUCKLAKE_S3_`, en Iceberg krijgt het eigen prefix `ICEBERG_S3_`, omdat het een eigen bucket en eigen sleutels heeft (zie *Setup en rechten*). *(eigen keuze na spec-review, r1-f10)*

### Alias en namespace

De alias in SQL wordt een constante op één plek, met dezelfde waarde voor beide formaten.
De namespace voor lineage is per formaat anders, zodat Marquez en OpenMetadata de datasets van een deploy op Iceberg niet samenvoegen met de historie van dezelfde tabellen op DuckLake. *(eigen keuze na spec-review, r1-f12)*

### Schrijven en time travel

Het rapport vindt op beide formaten de vorige afwijkende stand van `platinum.fte_per_ou`, zoals #145 dat op DuckLake test.
Dit is een keuze van de ontwerper, omdat de migratie anders een geteste functie verliest.

De IO-manager schrijft nu elke asset met `CREATE OR REPLACE TABLE`.
Op DuckLake bewaart dat de historie, omdat één snapshot de hele catalogus dekt.
Op Iceberg maakt drop en create een nieuwe tabel met een lege historie.
`IcebergCatalog` overschrijft daarom op de bestaande tabel, met een DELETE en een INSERT in één commit, en past het schema aan als de kolommen veranderen.
De spikes testten `CREATE OR REPLACE`, `DROP` en transacties met meer statements niet op de REST-catalogus.
Stap 2 begint daarom met een korte probe op Lakekeeper die uitwijst welke vorm van overschrijven DuckDB 2.0 daar ondersteunt, en hoeveel Iceberg-snapshots één overschrijving oplevert.

Een versie van een tabel is op Iceberg de snapshot waarmee één schrijfactie van de IO-manager eindigt.
Een tussensnapshot, zoals de lege stand na de DELETE als de probe twee snapshots toont, telt niet als versie.
De IO-manager legt daarom per schrijfactie de snapshot-id vast die hij opleverde, en het rapport kiest alleen uit die snapshots.
Dat register is per datatabel een eigen Iceberg-tabel in het technische schema `_lake`, met de snapshot-id en het tijdstip.
Per register is er dus één schrijver, de asset van die tabel, zodat parallelle assets niet op dezelfde Iceberg-tabel committen. *(eigen keuze na spec-review, r3-f1)*
De IO-manager schrijft de rij direct na de schrijfactie op de tabel.
Iceberg kent geen commit over twee tabellen heen, dus faalt die tweede schrijfactie, dan telt die snapshot niet als versie en meldt de asset de fout.
`IcebergCatalog` leest het register voor het lijstje snapshots van de interface, zodat het rapport het met de leesrol leest, zonder toegang tot Dagster.
`LakeCatalog` noemt `_lake` als technisch schema, en de tabellijst van de API en de setup van OpenMetadata slaan het over, zodat beide formaten dezelfde datatabellen tonen. *(eigen keuze na spec-review, r3-f2)*
De seed-reset verwijdert `_lake` samen met de lakehouse-schema's, zodat de historie opnieuw begint, net als nu na `schemas_created` op DuckLake. *(eigen keuze na spec-review, r2-f1)*
Een test overschrijft de tabel zo dat er twee snapshots ontstaan, en toont dat het rapport de tussenstand overslaat. *(eigen keuze na spec-review, r1-f4)*

### dlt

Op DuckLake blijft de destination `ducklake`.
Op Iceberg schrijft dlt met `table_format="iceberg"` en een REST-catalogus in `iceberg_catalog_config`, naar Lakekeeper.
Bronze en de CDC-tak schrijven met `write_disposition="append"`, en dat blijft zo op beide formaten.
dlt schrijft Iceberg via de filesystem-destination met PyIceberg, dat nu niet geïnstalleerd is.
Er komt daarom een extra in `pyproject.toml` voor dlt met PyIceberg, en elke Dockerfile die dlt draait installeert die extra expliciet. *(eigen keuze na spec-review, r1-f9)*

### Setup en rechten

Op DuckLake verandert setup niet.
Op Iceberg loopt de start in drie stappen, zodat geen kringafhankelijkheid ontstaat:

1. `srdp-setup` maakt de database en de rol van Lakekeeper aan, via `[setup]` in `srdp.toml`.
2. Lakekeeper start na `srdp-setup`, draait zijn eigen migratie en wordt healthy.
3. Een aparte stap `lakekeeper-init` maakt het warehouse aan als het nog niet bestaat, nadat Lakekeeper healthy is.

In Compose wacht Lakekeeper op `srdp-setup` met `service_completed_successfully`, wacht `lakekeeper-init` op Lakekeeper met `service_healthy`, en wachten Dagster en de apps op `lakekeeper-init` met `service_completed_successfully`.
In de chart is `lakekeeper-init` een Job die wacht tot Lakekeeper gereed is, en de consumenten wachten op die Job, zoals ze nu op de setup-Job wachten. *(eigen keuze na spec-review, r1-f5)*

Iceberg krijgt een eigen bucket, los van de bucket `ducklake`, met een eigen schrijf- en leessleutel.
Garage geeft rechten alleen per bucket (`src/srdp/setup/garage.py`, `AllowBucketKey` en `DenyBucketKey`), dus alleen een eigen bucket scheidt de formaten in Compose.
Een policy op het prefix, zoals spike #164 adviseert, geldt alleen voor OVHcloud. *(eigen keuze na spec-review, r1-f7)*

Lakekeeper krijgt een derde sleutel, de storage-credential van het warehouse, met lees- en schrijfrechten op de Iceberg-bucket.
Lakekeeper bewaart die in zijn database, versleuteld met een eigen sleutel.
Beide komen als Secret in `deploy/secrets.toml`. *(eigen keuze na spec-review, r1-f11)*
De lezer mag op de catalogus niet schrijven of tabellen verwijderen.
Dat vraagt authenticatie en autorisatie op Lakekeeper, die de spikes uitzetten met `AUTHORIZATION_TYPE 'none'`.
Zonder die rechten mag de deploy op Iceberg niet starten, omdat de standaard veilig moet blijven.
Alleen een expliciete instelling in `srdp.toml` zet de autorisatie op Lakekeeper uit, zoals de platformregels toestaan.
De vergelijkingsopstelling en de pariteitstest gebruiken die instelling, zodat stap 3 niet op alle autorisatie van stap 2 wacht.
Het derde anti-doel geldt daar dus niet.
De overlay zet Lakekeeper daarom op een eigen netwerk met alleen Dagster en de test, zodat de apps en de SQL-console van de DuckDB UI hem niet bereiken. *(eigen keuze na spec-review, r1-f12)*
Dit is een keuze van de ontwerper.

Lakekeeper krijgt zijn database via `[setup]` in de PostgreSQL-instance van Compose en van de Bitnami-subchart.
Doelen met een externe of managed PostgreSQL, zoals OVHcloud en pad D, vallen buiten dit ontwerp.
Dit is een keuze van de ontwerper.

Elke nieuwe credential krijgt een Secret met een vaste naam in `deploy/secrets.toml`, naast de bestaande `srdp-ducklake-*`.

### Deploy

Compose start Lakekeeper via het Compose-profiel `iceberg`.
Een profiel gaat aan met `COMPOSE_PROFILES`, en niet met `LAKE_FORMAT`.
Een deploy op Iceberg zet daarom `LAKE_FORMAT=iceberg` en `COMPOSE_PROFILES` met `iceberg` en `s3`.
`srdp-setup` stopt met een duidelijke fout als die twee niet bij elkaar passen, zodat een verkeerde combinatie al bij de start faalt en niet pas bij de eerste ATTACH. *(eigen keuze na spec-review, r1-f6)*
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
De CDC-tak houdt zijn Kafka-offsets en Bronze zijn cursor in de dlt-state, onder vaste pipelinenamen (`hhs_hr_ingest`, `hhs_hr_cdc`).
Een run op het tweede formaat zou dan verder lezen waar de eerste stopte.
De test geeft daarom elk formaat een eigen `pipelines_dir`, en zet voor de run beide lakes en beide states terug. *(eigen keuze na spec-review, r1-f3)*

De vergelijking werkt op waarden na een cast naar een gedeeld type, omdat dlt op DuckLake en dlt met PyIceberg typen zoals timestamps en decimalen los van elkaar kiezen.
De test draait de keten zonder de Gold-ODS en zonder de Gold-events naar Kafka, zodat hij de ODS van de OEAPI-router en de afnemers van de events niet raakt. *(eigen keuze na spec-review, r1-f13)*
De test is een `just`-recipe en geen CI-gate, omdat hij de hele keten met Kafka, de CDC-bron en Lakekeeper nodig heeft.
Dit is een keuze van de ontwerper.

### Stappen

De migratie gaat in stappen, met elk een eigen PR en een groene standaard-deploy op DuckLake:

1. De interface en `DuckLakeCatalog`, met alle groepen uit de tabel in *Huidige toestand* omgezet. Het gedrag verandert niet, de bestaande tests blijven groen en de controle bij het eerste anti-doel geeft geen treffer.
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

## Open na review

Ronde 3 haalde de rondegrens met deze punten open. Ze zijn aanvaard als `accepted_open`;
de volgende fase of de PR-review weegt ze opnieuw.

- **r3-f1** (MAJOR, Schrijven en time travel (spec lines 126-128)): The diff puts one shared register table `_lake_versions` in each schema, and every IO-manager write in that schema appends a row to it. Assets of one schema materialize in parallel under the multiprocess executor, so several writers commit to the same Iceberg table at once. Iceberg uses optimistic concurrency on the REST catalog, and the spec says nothing about retrying a conflicting commit. The diff itself rules that a failed register write makes the asset fail.
- **r3-f2** (MAJOR, Schrijven en time travel (spec line 126)): The diff adds a technical table `_lake_versions` to every lakehouse schema on Iceberg only. Existing code lists every table of the catalog from information_schema without a filter, so the register becomes visible as a data table on Iceberg and is absent on DuckLake. The spec does not say that these listings must hide it.
