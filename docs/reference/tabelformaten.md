# Tabelformaten en catalogi vergeleken

DuckLake is het standaardformaat van het platform.
Iceberg met Lakekeeper is de andere keuze, en een deploy zet die met `LAKE_FORMAT=iceberg` of `lake.format: iceberg`.
Polaris is de terugvaloptie als catalogus voor Iceberg.
De werking van beide formaten staat in [de architectuur](../04-architecture.md#lake-catalog-and-table-format).
Het advies voor een platform in productie staat in [keuzes nu en later](keuzes-nu-en-later.md).

De uitkomsten hieronder komen uit losse spikes met synthetische data.
Ze zeggen niets over de prestaties of het gedrag van het platform onder belasting.
De proef met Iceberg op Garage en met login via Zitadel staat in [de Iceberg-probe](iceberg-probe.md).

## Versies en datum

| Spike | Onderwerp | Datum | DuckDB | PyIceberg of delta-rs | Catalogus en overige versies |
|---|---|---|---|---|---|
| [#94](https://github.com/ceferonl/polder/issues/94) | Iceberg op OVHcloud | 22 december 2026 | 2.0.1 | PyIceberg 0.12.0 | Lakekeeper v0.15.3, PostgreSQL 17 |
| [#163](https://github.com/ceferonl/polder/issues/163) | Apache Polaris | 23 december 2026 | 2.0.1 | PyIceberg 0.12.0, PyArrow 27.0.0 | Polaris 1.9.1, PostgreSQL 18, Keycloak 26.8.2 |
| [#248](https://github.com/ceferonl/polder/issues/248) | Delta Lake | 23 december 2026 | 2.0.1, extensie `delta` `f41762b37b` | delta-rs (`deltalake`) 1.7.0 | geen catalogus, Polars 2.1.0, dlt 1.33.0 |
| [#249](https://github.com/ceferonl/polder/issues/249) | Unity Catalog | 23 december 2026 | 2.0.1 | delta-rs 1.7.0, PyIceberg 0.12.0 | Unity Catalog OSS 0.8.0, Zitadel v4.11.1 |
| [#389](https://github.com/ceferonl/polder/issues/389) | Login en rechten in Lakekeeper | 24 december 2026 | 2.0.1 | PyIceberg 0.12.0 | Lakekeeper v0.15.3, OpenFGA v1.14.0, Zitadel v4.11.1, PostgreSQL 18 |

De spikes #94, #163, #248 en #249 liepen op een lokale S3-store met STS en op OVHcloud Object Storage in regio GRA.
Spike #389 liep alleen op een lokale S3-store.
De demo gebruikt volgens `uv.lock` DuckDB 2.0.0, en de spikes gebruikten 2.0.1.

## DuckDB per formaat

De uitkomsten zijn gemeten op 22 en 23 december 2026 met DuckDB 2.0.1 en delta-rs 1.7.0.

| Operatie op OVHcloud | Iceberg met DuckDB (#94) | Delta met DuckDB (#248) | Delta met delta-rs (#248) |
|---|---|---|---|
| CREATE met partitie | werkt | werkt | werkt |
| INSERT | werkt | werkt | werkt |
| MERGE | werkt | faalt, `Binder Error: Can only merge into base tables!` | werkt |
| UPDATE | niet getest | faalt, `Binder Error: Can only update base table` | niet getest, zit wel in de API |
| DELETE | werkt | faalt, `Binder Error: Can only delete from base table` | werkt |

MERGE en DELETE op Iceberg zijn in DuckDB 2.0 merge-on-read, en PyIceberg leest de delete-bestanden goed.
Overschrijven met `CREATE OR REPLACE TABLE` werkt niet op Lakekeeper, zie [de Iceberg-probe](iceberg-probe.md).

Delta valt af omdat DuckDB, de engine van het platform, op Delta alleen CREATE en INSERT doet.
Elke MERGE en DELETE zou via delta-rs lopen, dus via een tweede engine met eigen gedrag.
Iceberg heeft daarnaast een breder bestuur en een eigen Flink-connector van het project.

Delta heeft twee voordelen.
Het heeft geen catalogus nodig, en de commits zijn op OVHcloud veilig met alleen de bucket.
delta-rs gebruikt daarvoor een voorwaardelijke PUT (`If-None-Match: *`), en OVHcloud ondersteunt die.
De schrijvers zonder JVM (delta-rs, Polars en dlt) zijn er ook verder dan PyIceberg.
PyIceberg schreef in #94 alleen een append.

UniForm laat Iceberg-clients een Delta-tabel alleen lezen.
Het valt af omdat het buiten Databricks Spark als schrijver vraagt en niet werkt met deletion vectors.
delta-rs 1.7.0 weigert de eigenschappen ervan.
Dit komt uit de [Delta-documentatie](https://docs.delta.io/latest/delta-uniform.html) en, voor delta-rs, uit een meting.

Wie Delta toch gebruikt, moet twee valkuilen kennen.

`CREATE TABLE` werkt alleen als de tabel de naam van de `ATTACH` heeft.
Een andere naam geeft `Not implemented Error: Delta CREATE TABLE must use the attached name`.

De tweede valkuil is de URL-stijl.
Met `URL_STYLE 'vhost'` in het `s3`-secret schrijft DuckDB wel Parquet en geen commitlog.
De fout is dan `IO Error: DeltaKernel FileNotFoundError (11)`, en met `URL_STYLE 'path'` werkt alles.

## Toegang tot de opslag

Er zijn drie manieren waarop een engine bij de bestanden komt.

| Variant | Uitkomst op OVHcloud | Foutmelding |
|---|---|---|
| Eigen S3-sleutel per engine | werkt voor DuckDB en PyIceberg | geen |
| Remote signing, de catalogus ondertekent elk verzoek (#94) | werkt voor PyIceberg, faalt voor DuckDB | HTTP 403 `AccessDenied`, `No credentials are provided` |
| Tijdelijke sleutels via STS met Lakekeeper (#94) | faalt bij het maken van het warehouse | HTTP 412, `STS request failed: HTTP 400` |
| Tijdelijke sleutels via STS met Polaris (#163) | faalt bij CREATE TABLE | HTTP 400, `StsException` |
| Tijdelijke sleutels via STS met Unity Catalog (#249) | faalt bij het uitdelen van de sleutel | HTTP 500, `Failed to vend temporary storage credentials.` |

[Spike #164](https://github.com/ceferonl/polder/issues/164) vond daarna dat OVHcloud geen STS heeft ([ovh/public-cloud-roadmap#1328](https://github.com/ovh/public-cloud-roadmap/issues/1328)).
Op een lokale S3-store met STS werken de tijdelijke sleutels wel.

DuckDB doet geen remote signing, omdat de extensie `iceberg` in 2.0.1 alleen de delegatiemodi `vended_credentials` en `none` kent.
De PR die dit toevoegde (duckdb/duckdb-iceberg#1318) is op 9 december 2026 zonder merge gesloten.
Het verzoek staat open als [duckdb/duckdb-iceberg#670](https://github.com/duckdb/duckdb-iceberg/issues/670).
Het faalt ook op een lokale store met STS, dus het ligt niet aan OVHcloud.

Met een eigen sleutel schermen de rechten van de catalogus alleen de metadata af.
De policy van de S3-sleutel schermt de data af, net als bij DuckLake.
[Het lake op de objectopslag](lake-op-objectopslag.md#leessleutel-per-tabel) beschrijft een leessleutel per tabel.

## Catalogi

| Punt | Lakekeeper v0.15.3 (#94, #389) | Apache Polaris 1.9.1 (#163) | Unity Catalog OSS 0.8.0 (#249) |
|---|---|---|---|
| Formaat | Iceberg | Iceberg | Delta, en native Iceberg via de Iceberg-REST-API |
| Rechten per tabel | ingebouwd met OpenFGA, lezen op één tabel werkt | ingebouwd, grants per catalogus, namespace en tabel, lezen op één tabel werkt | ingebouwd of via OPA, lezen op één tabel werkt |
| Login | OIDC met Zitadel, geen gebruiker vooraf nodig | OIDC met Keycloak, de principal staat vooraf in Polaris | token exchange met Zitadel, elke gebruiker en client staat vooraf in de catalogus |
| Opslag zonder STS | warehouse met `sts-enabled: false` | `stsUnavailable: true` in de opslagconfiguratie | standaard `endpoint-only` |
| Geheugen | 94 tot 97 MiB, Lakekeeper en OpenFGA samen na een herstart | 674 tot 714 MiB na een herstart | 460 tot 560 MiB per server na de run |
| Bootstrap | `migrate` en `POST /management/v1/bootstrap` | admin-tool, en het schema `polaris_schema` vooraf | niet beschreven in de spike |
| Database | PostgreSQL | PostgreSQL | H2 in de spike, PostgreSQL en MySQL kunnen |
| Image | 229 MB, plus 78,9 MB voor OpenFGA | 742 MB, plus 555 MB voor de admin-tool | 1,17 GB |
| Leverancier en licentie | Vakamo (Duitsland), Apache-2.0 | Apache Software Foundation, gestart door Snowflake, Apache-2.0 | LF AI & Data, vooral gedragen door Databricks, Apache-2.0 |

Het geheugen is niet onder gelijke omstandigheden gemeten.
De controles na een herstart verschillen in zwaarte, en de database telt niet mee.
Polaris en Unity Catalog zijn JVM's zonder heap-limiet op een host met ongeveer 124 GiB.
Geen van de spikes mat geheugen onder belasting.

Lakekeeper bewaart de opslagsleutel per warehouse, versleuteld in zijn database.
Polaris gebruikte in de spike één sleutel uit de omgeving van de container voor alle catalogi, en een sleutel per catalogus is niet getest.
Bij Polaris weigert de catalogus een INSERT van een lezer pas bij de commit, en er bleven 2 bestanden in de bucket achter.
Login via Zitadel is met Polaris niet getest.

Unity Catalog valt af voor Iceberg, omdat zijn voordelen (tijdelijke sleutels per tabel) op OVHcloud wegvallen.
DuckDB doet via Unity Catalog geen DELETE of UPDATE op Delta.
`deltalake` via `uc://` eist een sleutel uit de catalogus.
Zet `static-key-vending=static-key` niet aan, want dan krijgt elke lezer de sleutel met schrijfrecht op de hele locatie.
Unity Catalog geeft een Delta-tabel alleen via de Iceberg-REST-API als die UniForm-metadata heeft, en anders HTTP 404.
Als datacatalogus voor data stewards voldoet het niet, omdat glossary, tags en lineage in de API van 0.8.0 ontbreken.

## Rechten in Lakekeeper

Deze metingen zijn van 24 december 2026, met Lakekeeper v0.15.3 en OpenFGA v1.14.0 (#389).

Een lezer met `select` op één tabel leest in DuckDB en PyIceberg alleen die tabel.
Een andere tabel geeft HTTP 404, alsof die niet bestaat.
INSERT, DELETE, CREATE TABLE en DROP TABLE geven HTTP 403.
UPDATE, MERGE, ALTER TABLE en hernoemen zijn als lezer niet getest.
Het auditlog van Lakekeeper onderscheidt `cannot_see_resource` van `resource_not_found`, en noemt de gebruiker als `oidc~<sub>`.
Een gebruiker zonder enig recht krijgt al bij `GET /catalog/v1/config` HTTP 404.
De rechten staan na een herstart van OpenFGA en Lakekeeper nog.

De rol uit het token van Zitadel geeft geen recht.
De documentatie van Lakekeeper zegt dat de OpenFGA-backend rollen uit het token niet gebruikt.
De rolclaim van Zitadel is bovendien een object, terwijl Lakekeeper een tekst of lijst verwacht.
De meting scheidt deze twee oorzaken niet.
Een rol staat daarom in Zitadel en in Lakekeeper.
Een synchronisatie van rollen tussen die twee ontbreekt, en het platform bouwt die niet.
Zonder synchronisatie houdt een gebruiker zijn leesrecht in Lakekeeper na het intrekken in Zitadel, wat niet apart is getest.
Cedar gebruikt rollen uit het token wel, vraagt Lakekeeper Plus en is niet getest.

Een weigering in de catalogus schermt de bucket niet af.
In de spike hadden lezer en schrijver dezelfde S3-sleutel, en de geweigerde acties lieten per ronde 7 losse objecten achter.
Het platform geeft de lezer een eigen sleutel die alleen leest, zie [Lakekeeper and OpenFGA](../04-architecture.md#lakekeeper-and-openfga).

Na een herstart gebruiken Lakekeeper en OpenFGA samen 94 tot 97 MiB.
In rust, in twee runs vlak na de toetsen, gebruikte Lakekeeper hooguit 50,70 MiB en OpenFGA hooguit 59,45 MiB.
Een verlies van de database van OpenFGA betekent dat alle rechten opnieuw gezet moeten worden.

## Wat het advies zou veranderen

Bij Delta (#248) kan de vergelijking opnieuw als DuckDB MERGE en DELETE op Delta krijgt.

Unity Catalog (#249) wordt pas een kandidaat als het platform voor Delta kiest.
Dan krijgt elke rol een eigen S3-sleutel en houdt Unity Catalog de stand `endpoint-only`.

Bij Lakekeeper (#389) veranderen deze uitkomsten het advies:

- Polaris geeft rechten op alleen de rol uit een token van Zitadel, en de synchronisatie voor Lakekeeper is te duur om te bouwen of te bewaken.
- Het platform neemt Lakekeeper Plus af, want dan is Cedar de eerste optie om te testen.
- Een upgrade of een herstel van een back-up laat rechten verloren gaan.
- Lezen van precies één tabel, de weigeringen of het behoud van rechten na een herstart faalt in een latere versie.

Draai #94 opnieuw zodra een release van DuckDB remote signing ondersteunt ([duckdb/duckdb-iceberg#670](https://github.com/duckdb/duckdb-iceberg/issues/670)).
Lakekeeper en OVHcloud ondersteunen remote signing al.

Lukt tijdelijke toegang op OVHcloud alsnog, dan zijn de spikes #163 en #249 opnieuw te draaien.

## Opnieuw meten

| Spike | Recept | Map |
|---|---|---|
| #94 | `just iceberg-spike-run <local\|ovh>` | `spikes/iceberg-duckdb/` |
| #163 | `just spike-polaris-run <local\|ovh>` | `spikes/polaris/` |
| #248 | `just delta-spike-run <local\|ovh>` | `spikes/delta-duckdb/` |
| #249 | `just spike-unity-run <local\|ovh>` | `spikes/unity-catalog/` |
| #389 | `just spike-lakekeeper-authz-run` | `spikes/lakekeeper-authz/` |

De runs met `ovh` gebruiken de bucket van #94, die `just iceberg-spike-bucket` maakt.
`just iceberg-spike-destroy` verwijdert die bucket en zijn S3-gebruiker.
De spikes #163, #164, #226, #248 en #249 gebruiken de bucket ook.
Draai het recept daarom alleen als geen spike de bucket nodig heeft.
