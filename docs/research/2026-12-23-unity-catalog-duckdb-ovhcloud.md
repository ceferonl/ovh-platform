# Spike: Unity Catalog OSS als catalogus met DuckDB op OVHcloud, naast Lakekeeper en Polaris (#249)

Gemeten op 2026-12-23 op de Beelink, met rootless Podman via `DOCKER_HOST` en een verse installatie van de spike-stack per run.
De laatste runs waren `just spike-unity-run local` en daarna `just spike-unity-run ovh`.
Elke run begint met het verwijderen van de containers en volumes van een eerdere run.
Alle uitkomsten in deze notitie komen uit die twee runs, tenzij een zin iets anders zegt.
De code staat in `spikes/unity-catalog/`.
De tabellen bevatten alleen synthetische rijen.

## Samenvatting en advies

Unity Catalog OSS 0.8.0 registreert een Delta-tabel op OVHcloud zonder STS, en DuckDB en `deltalake` lezen en schrijven die tabel via de catalogus, elk met een eigen omweg.
DuckDB werkt alleen met een eigen S3-sleutel.
`deltalake` werkt alleen als Unity Catalog zijn eigen sleutel aan elke lezer uitdeelt.
Rechten per tabel en een login via Zitadel werken, maar ze schermen alleen de metadata af zolang een engine een eigen sleutel heeft.
Tijdelijke toegang per tabel werkt lokaal op een S3-store met STS en faalt op OVHcloud, met dezelfde HTTP 400 van de STS-aanroep als bij Lakekeeper in #94.
De Iceberg-REST-API geeft de Delta-tabellen niet.
Native Iceberg-tabellen die via die API zijn gemaakt, lezen en schrijven DuckDB en PyIceberg wel.

Het advies is Unity Catalog geen voorkeur te geven boven Lakekeeper als Iceberg-catalogus.
Unity Catalog wordt pas interessant als het platform voor Delta kiest, en dan alleen met eigen sleutels per rol, zoals DuckLake nu werkt.
[Spike #248](2026-12-23-delta-duckdb-ovhcloud.md) adviseert Iceberg als tabelformaat te houden, dus die situatie is er nu niet.
De reden staat in [Advies](#advies).

## Versies en omgeving

| Onderdeel | Versie of waarde |
|---|---|
| Unity Catalog OSS | 0.8.0 (`docker.io/unitycatalog/unitycatalog:v0.8.0`, op digest in `compose.yml`), OpenJDK 17.0.18, H2 als database in de container |
| DuckDB | 2.0.1, met de extensies `unity_catalog`, `delta`, `iceberg` en `httpfs` uit de standaard-repository |
| `deltalake` (delta-rs) | 1.7.0 |
| PyIceberg | 0.12.0, met PyArrow 27.0.0 als FileIO |
| Zitadel | v4.11.1 met PostgreSQL 18, een eigen instantie van de spike |
| OVHcloud | Object Storage, regio `GRA`, endpoint `https://s3.gra.io.cloud.ovh.net`, de bucket van #94 met alleen de prefix `unity-spike/` |
| Lokale baseline | S3-store `pgsty/silo` (MinIO-fork met STS), zelfde script |
| Runtime | rootless Podman 5.8.4 met Docker Compose v5.8.1 |

Lakekeeper is in deze spike niet opnieuw gedraaid.
De vergelijking met Lakekeeper gebruikt de uitkomst van #94.
Apache Polaris is apart getest in [spike #163](2026-12-23-polaris-duckdb-ovhcloud.md), en de kolom Polaris in de vergelijking komt uit die spike.
Ook #164 over tijdelijke toegang is nog open, dus vraag 4 steunt op deze spike en op #94.

## Opzet

Unity Catalog 0.8.0 kent een eigen soort storage credential voor S3-compatibele opslag, `s3_compatible_access_key`.
Het endpoint van de opslag staat op de external location.
Een server-instelling bepaalt wat een engine krijgt als de credential geen rol heeft.
`endpoint-only` is de standaard en geeft alleen het endpoint, zonder sleutels.
`static-key` geeft de sleutel van de credential zelf aan elke engine die de tabel mag lezen.
Een credential met `role_arn` laat Unity Catalog via STS een tijdelijke sleutel per tabelpad halen.

Daarom draait de spike drie varianten, elk met een eigen catalogus onder `unity-spike/<run>/<variant>/` in de bucket.

| Variant | Server | Credential |
|---|---|---|
| endpoint-only | `uc-endpoint`, standaardinstelling | sleutel van de spike-gebruiker, zonder rol |
| static-key | `uc-static`, `static-key-vending=static-key` | sleutel van de spike-gebruiker, zonder rol |
| sts | `uc-endpoint` | dezelfde sleutel met `role_arn`, STS op het endpoint van de opslag |

Per variant doet `spike.py` dezelfde stappen en logt een regel `RESULT` per uitkomst.

1. Credential, external location, catalogus met managed storage en schema aanmaken via de REST-API.
2. Met `deltalake` en de eigen sleutel een Delta-tabel van vier rijen schrijven, gepartitioneerd op `org`.
3. Die tabel registreren als external Delta-tabel, en de tijdelijke credentials voor `READ` en `READ_WRITE` opvragen.
4. In DuckDB lezen, `INSERT`, `DELETE` en `CREATE TABLE AS` (managed) via `ATTACH ... (TYPE unity_catalog)`.
5. In `deltalake` lezen, append, `MERGE` en `DELETE` via `uc://catalogus.schema.tabel`.
6. De Delta-tabel laden via de Iceberg-REST-API, en daarna via die API een native Iceberg-tabel schrijven met DuckDB (CREATE, INSERT, MERGE INTO, DELETE) en lezen met PyIceberg.

Vraag 3 draait op een derde server, `uc-auth`, met autorisatie aan en Zitadel als enige toegestane issuer.
De spike maakt in Zitadel een project en twee machine-gebruikers, `uc-reader` en `uc-none`.
De bestaande Zitadel van de demo en zijn clients blijven onaangeroerd.

Aan het eind verwijdert de run alles onder zijn eigen prefix in de bucket.

## Uitkomsten per vraag

### 1. Delta-tabel registreren, lezen en schrijven zonder STS

De uitkomst is "werkt met omweg".

| Operatie op OVHcloud | endpoint-only | static-key | sts |
|---|---|---|---|
| Credential, external location, catalogus | werkt | werkt | werkt |
| Delta-tabel registreren | werkt | werkt | werkt |
| DuckDB lezen, alleen via de catalogus | faalt (1) | faalt (2) | faalt (3) |
| DuckDB met eigen sleutel op de bucket | werkt: lezen en INSERT | faalt (2) | faalt (3) |
| DuckDB met eigen sleutel op het tabelpad | niet nodig | werkt: lezen en INSERT | faalt (3) |
| DuckDB `DELETE` | faalt (4) | faalt (4) | niet bereikt |
| DuckDB `CREATE TABLE AS` (managed) | werkt | faalt (2) | niet bereikt |
| `deltalake` via `uc://` | faalt (5) | werkt: lezen, append, MERGE, DELETE | faalt (3) |

De lokale baseline geeft dezelfde tabel, met één verschil.
In de variant sts werkt `deltalake` via `uc://` lokaal wel, want de lokale store geeft tijdelijke sleutels uit.
DuckDB faalt lokaal in de variant sts op dezelfde plek als in static-key, en werkt daar ook met een eigen sleutel op het tabelpad.

De foutmeldingen, ingekort tot de beslissende regel:

1. `HTTP GET error listing 's3://.../endpoint-only/person/_delta_log/' (HTTP 400 Bad Request) InvalidRequest`.
   Unity Catalog geeft in deze variant geen sleutel, en DuckDB maakt dan geen secret.
   DuckDB gebruikt dan een eigen secret, of niets.
2. `DeltaKernel ObjectStoreError (8): ... Error performing GET https://s3.gra.amazonaws.com/srdp-hhs-iceberg-spike-4a0b4a9c/.../_delta_log/_last_checkpoint`.
   DuckDB maakt van de uitgedeelde sleutel een secret zonder endpoint, en stuurt de aanroep dan naar AWS.
   De extensie leest het veld `external_location_settings.s3_compatible` van Unity Catalog niet.
   Dat secret geldt voor het pad van de tabel, en wint dus van een eigen secret op de bucket.
   Een eigen secret met een scope die één teken langer is dan het tabelpad wint weer, en dan werkt het.
   Voor een managed tabel gaat die omweg niet op, want die krijgt een pad dat Unity Catalog pas bij het aanmaken kiest.
3. `Request returned HTTP 500 for HTTP POST to 'http://uc-endpoint:8080/api/2.1/unity-catalog/temporary-table-credentials'`.
   Zie vraag 4.
4. `Binder Error: Can only delete from base table`.
   De extensie `unity_catalog` ondersteunt `DELETE` en `UPDATE` niet, zo staat het ook in de documentatie van DuckDB 2.0.
5. `Generic error: Failed to get a credential from UnityCatalog client configuration.`
   `deltalake` eist een sleutel uit de catalogus en weigert een antwoord met alleen een endpoint.
   De omweg is `deltalake` met een eigen sleutel direct op het pad dat Unity Catalog voor de tabel geeft, zoals stap 2 deed.

Twee andere omwegen waren nodig, los van Unity Catalog.
`deltalake` en de Delta-route van DuckDB gaan via een object store die bij een endpoint zonder bucketnaam alleen path style goed adresseert.
De spike zet daarom path style voor Delta, en houdt virtual-hosted style voor de Iceberg-route van DuckDB, zoals in #94.
PyArrow 27 vraagt bij `GetObject` om een checksum, en OVHcloud breekt de aanroep dan af met `Value for x-amz-checksum-mode header is invalid`.
`AWS_RESPONSE_CHECKSUM_VALIDATION=when_required` en `AWS_REQUEST_CHECKSUM_CALCULATION=when_required` in de runner lossen dat op.
PyArrow 21 heeft die instelling niet nodig.

### 2. Dezelfde tabellen via de Iceberg-REST-API

Voor de Delta-tabellen is de uitkomst "faalt".
Voor native Iceberg-tabellen is de uitkomst "werkt".

Unity Catalog geeft een Delta-tabel alleen via `/api/2.1/unity-catalog/iceberg` als de tabel UniForm-metadata voor Iceberg heeft.
`deltalake` en DuckDB schrijven die metadata niet.
Elke variant gaf op OVHcloud en lokaal `HTTP 404 {"error":{"message":"Table does not exist: spike.person","type":"NoSuchTableException","code":404}}`.

Een native Iceberg-tabel, aangemaakt via dezelfde API, werkt wel.

| Operatie op OVHcloud | endpoint-only, eigen sleutel | static-key, vended credentials | sts |
|---|---|---|---|
| `ATTACH` als Iceberg-REST-catalogus | werkt | werkt | werkt |
| CREATE TABLE, INSERT, MERGE INTO, DELETE | werkt | werkt | faalt bij CREATE TABLE, HTTP 500 (zie vraag 4) |
| Lezen in DuckDB | werkt, 4 rijen en som 40 | werkt, 4 rijen en som 40 | niet bereikt |
| Lezen in PyIceberg | werkt, 4 rijen en som 40, 3 snapshots | werkt, 4 rijen en som 40, 3 snapshots | niet bereikt |

Lokaal werken alle drie de varianten, ook sts.
De Iceberg-extensie van DuckDB neemt het endpoint van Unity Catalog over, en de Delta-route doet dat niet.
Via de Iceberg-route werkt DuckDB dus met de uitgedeelde sleutel van static-key, en via de Delta-route niet.

### 3. Rechten per tabel en login via OIDC met Zitadel

De uitkomst is "werkt met omweg".

Unity Catalog accepteert geen token van Zitadel op de API.
Een token van Zitadel direct op `GET /catalogs` gaf `HTTP 403 ... "message":"Invalid access token."`.
De client wisselt het token eerst in op `POST /api/1.0/unity-control/auth/tokens` (OAuth token exchange) voor een token van Unity Catalog.

| Stap | Uitkomst |
|---|---|
| Token van Zitadel met client credentials en de audience van het project | werkt, HTTP 200 |
| Token exchange voordat de gebruiker in Unity Catalog bestaat | geweigerd, HTTP 400 `User not allowed` |
| Gebruiker aanmaken via SCIM, met `externalId` gelijk aan de client-id uit Zitadel | werkt, HTTP 201 |
| Token exchange van `uc-reader` en `uc-none` | werkt, HTTP 200 |
| Token exchange van een token zonder de audience van het project | geweigerd, HTTP 401 `Invalid audience` |
| Grants `USE CATALOG`, `USE SCHEMA` en op één tabel `SELECT` voor `uc-reader` | werkt |
| `uc-reader` ziet alleen `t_open` in de lijst, `uc-none` ziet geen tabel | werkt |
| `uc-reader` krijgt credentials `READ` op `t_open`, en 403 op `READ_WRITE` en op `t_closed` | werkt |
| `uc-reader` leest `t_open` in DuckDB met `READ_ONLY true` en een eigen sleutel | werkt, 4 rijen |
| `uc-reader` leest `t_open` in DuckDB zonder `READ_ONLY` | faalt, HTTP 403 op `temporary-table-credentials` |
| `uc-reader` doet `INSERT` op `t_open` | geweigerd, HTTP 403 |
| `uc-reader` vraagt `t_closed` op in DuckDB | geweigerd, `Table with name t_closed does not exist!` |
| `uc-reader` leest `t_closed` met `delta_scan` en de eigen sleutel, buiten de catalogus om | werkt, 4 rijen |

De omweg zit op drie plekken.
Elke gebruiker en elke machine-client moet vooraf in Unity Catalog staan, want Unity Catalog kent geen groepen of rollen uit het token.
Een machine-client zonder `email`-claim koppelt via `externalId`, dus de client-id van Zitadel moet in Unity Catalog staan.
DuckDB vraagt bij een gewone `ATTACH` om `READ_WRITE`, ook voor een SELECT, en een lezer moet daarom `READ_ONLY true` zetten.

De rechten gelden voor de metadata en voor de sleutels die Unity Catalog uitdeelt.
Wie een eigen sleutel heeft, leest de bestanden van elke tabel die die sleutel bereikt, zoals de laatste regel van de tabel laat zien.
Een login van een mens via de browser is niet getest.
De CLI en de UI van Unity Catalog noemen alleen Google als identity provider voor die login, en de UI zit niet in het image.

### 4. Tijdelijke toegang per tabel op OVHcloud

Op OVHcloud is de uitkomst "faalt".
Op de lokale S3-store met STS werkt het.

| Variant | Wat Unity Catalog uitdeelt op OVHcloud |
|---|---|
| endpoint-only | alleen endpoint, regio en path style, geen sleutel |
| static-key | de sleutel van de credential zelf, zonder session token, met een vernieuwtijd van 60 minuten |
| sts | niets, HTTP 500 `Failed to vend temporary storage credentials.` |

De log van de server noemt de oorzaak bij sts: `StsException: (Service: Sts, Status Code: 400, Request ID: tx3a00522ef75b4bd386844-006b2bf9bb)`.
Dat is dezelfde HTTP 400 met een request-ID van de vorm `tx...` die Lakekeeper in #94 kreeg.
OVHcloud beantwoordt de STS-aanroep op het S3-endpoint, maar geeft geen tijdelijke sleutel uit.

De sleutel van static-key is niet beperkt tot de tabel.
Met de sleutel die Unity Catalog voor `READ` op één tabel gaf, lukte een lijst van `unity-spike/` buiten de tabel en een schrijfactie in de tabel.
Dat geldt op OVHcloud en lokaal.

Lokaal geeft de variant sts een sleutel met session token die alleen voor de tabel geldt.
Een lijst buiten de tabel gaf `ACCESS_DENIED during ListObjectsV2`, en schrijven met de `READ`-sleutel werd geweigerd.
Unity Catalog kan dus tijdelijke toegang per tabel geven, zodra de opslag STS met AssumeRole ondersteunt.

### 5. Unity Catalog naast Lakekeeper en Polaris

| Punt | Unity Catalog OSS 0.8.0 (deze spike) | Lakekeeper v0.15.3 (#94) | Apache Polaris (#163) |
|---|---|---|---|
| Tabelformaat | Delta, en native Iceberg via de Iceberg-REST-API | Iceberg | Iceberg |
| DuckDB schrijft op OVHcloud | werkt met eigen sleutel; Delta alleen INSERT, Iceberg ook MERGE en DELETE | werkt met eigen sleutel, met MERGE en DELETE | werkt met eigen sleutel en `stsUnavailable: true`, met MERGE en DELETE |
| Rechten per tabel | ingebouwd, grants per catalogus, schema en tabel, of via OPA | ingebouwd, met OpenFGA | ingebouwd, grants per catalogus, namespace en tabel; lezen op één tabel werkt, de rest geeft HTTP 403, en een eigen sleutel schrijft toch in de bucket |
| Login via OIDC | token exchange, elke gebruiker en client vooraf via SCIM in Unity Catalog | niet getest in #94 | werkt met Keycloak; de principal en zijn rol staan vooraf in Polaris |
| Tijdelijke toegang op OVHcloud | faalt, STS HTTP 400 | faalt, STS HTTP 400 | faalt, STS HTTP 400 bij CREATE TABLE |
| Remote signing | niet aanwezig | werkt voor PyIceberg, niet voor DuckDB | `REMOTE_SIGNING` in de code van 1.9.1, niet getest |
| Beheer | REST-API en CLI; de UI is een los Node-project met alleen Google-login | REST-API voor management | REST-API voor management en een admin-tool voor de bootstrap; catalogi en grants blijven na een herstart |
| Geheugen na de run | 460 tot 560 MiB per server, JVM zonder heap-limiet op een host van 124 GiB | 40 MiB na een volledige lokale run, gemeten in #163 | 674 tot 714 MiB na de herstart, JVM zonder heap-limiet op een host van 124 GiB |
| Image | 1,17 GB | 229 MB, gemeten in #163 | 742 MB, plus 555 MB voor de admin-tool |
| Database | H2 in de container in de spike; PostgreSQL en MySQL kunnen | PostgreSQL | PostgreSQL |
| Leverancier en licentie | Apache-2.0, LF AI & Data, gestart en grotendeels gedragen door Databricks (VS) | Apache-2.0, Vakamo (Duitsland) | Apache-2.0, ASF, gestart door Snowflake |

De rol van datacatalogus voor data stewards uit #168 vervult Unity Catalog OSS niet.
De API kent een eigenaar en een commentaar op catalogus, schema, tabel en kolom.
Een glossary, tags en lineage ontbreken in de API van 0.8.0, en lineage staat op de roadmap zonder datum.
Een data steward kan zonder een tweede tool dus geen begrip aan een tabel koppelen, en de UI zit niet in het image.
Unity Catalog blijft voor #168 een technische catalogus naast een datacatalogus als OpenMetadata.

## Advies

Kies Unity Catalog OSS niet als catalogus voor Iceberg.
Lakekeeper doet in #94 hetzelfde met eigen sleutels per rol, en de Iceberg-tabellen van Unity Catalog bieden daarbovenop niets dat op OVHcloud werkt.
De voordelen van Unity Catalog, tijdelijke sleutels per tabel en rechten die ook de opslag afschermen, vallen op OVHcloud weg zolang OVHcloud geen STS met AssumeRole uitgeeft.
Zonder die sleutels houdt elke engine een eigen sleutel, en dan schermen de rechten van Unity Catalog alleen de metadata af, net als bij Lakekeeper.

Unity Catalog is alleen een kandidaat als het platform toch voor Delta kiest.
[Spike #248](2026-12-23-delta-duckdb-ovhcloud.md) adviseert Iceberg te houden, omdat DuckDB op Delta geen MERGE, UPDATE of DELETE doet.
Deze spike ziet hetzelfde via Unity Catalog.
Dan geldt dezelfde voorwaarde als bij DuckLake en bij Iceberg met Lakekeeper.
Elke rol krijgt een eigen S3-sleutel, een writer en een reader, en Unity Catalog gebruikt de standaard `endpoint-only`.
Zet `static-key` niet aan, want dan krijgt elke lezer de sleutel van de catalogus met schrijfrecht op de hele locatie.
Houd er rekening mee dat DuckDB op een Delta-tabel via Unity Catalog geen `DELETE` of `UPDATE` doet, en dat `deltalake` met `uc://` zonder uitgedeelde sleutel niet werkt.
Die twee punten raken de CDC-keten en de Flink-spike (#247), die verwijderingen moet kunnen schrijven.

Voor #247 betekent dit dat Unity Catalog geen reden geeft om van Lakekeeper af te wijken.
Als #164 een manier vindt om op OVHcloud tijdelijke sleutels te krijgen, is deze spike opnieuw te draaien met `just spike-unity-run ovh`, zonder andere wijzigingen.

## Bestanden en secrets

| Wat | Waar |
|---|---|
| Compose en script | `spikes/unity-catalog/compose.yml` en `spikes/unity-catalog/spike.py` |
| Recepten | `just spike-unity-run <local\|ovh>` en `just spike-unity-down` |
| Bucket en S3-gebruiker | die van #94 uit `deploy/opentofu/ovhcloud/iceberg-spike/`, met alleen de prefix `unity-spike/` |

De nieuwe secrets staan in `~/.config/srdp-hhs/unity-spike.secrets`, met mode 600.
Het recept maakt ze aan als het bestand ontbreekt, en `just spike-unity-down` verwijdert het bestand.

| Sleutel | Account |
|---|---|
| `UNITY_SPIKE_PG_PASSWORD` | gebruiker `postgres` van de database van de spike-Zitadel |
| `UNITY_SPIKE_ZITADEL_DB_PASSWORD` | gebruiker `zitadel` in die database |
| `UNITY_SPIKE_ZITADEL_MASTERKEY` | masterkey van de spike-Zitadel, 32 tekens |
| `UNITY_SPIKE_ZITADEL_ADMIN_PASSWORD` | eerste menselijke beheerder van de spike-Zitadel |
| `UNITY_SPIKE_UC_ENCRYPTION_KEY` | sleutel waarmee Unity Catalog de opslagsleutels in zijn database versleutelt |
| `UNITY_SPIKE_LOCAL_S3_ACCESS_KEY_ID`, `UNITY_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY` | root-gebruiker van de lokale S3-store |

De OVHcloud-sleutels komen uit het bestaande `~/.config/srdp-hhs/iceberg-spike.secrets` van #94.
De PAT van de spike-beheerder in Zitadel en het admin-token van Unity Catalog bestaan alleen in de volumes en in de omgeving van de run.
De client secrets van `uc-reader` en `uc-none` bestaan alleen in het geheugen van de runner.

## Reproduceren

`just spike-unity-run local` draait de spike op de lokale S3-store, en `just spike-unity-run ovh` op de bucket van #94.
Het recept start Zitadel, maakt het project aan, start daarna `uc-auth` met de audience van dat project, en draait dan de runner.
Aan het eind toont het recept het geheugen van de servers met `docker stats`.
`just spike-unity-down` ruimt de containers, de volumes en het secrets-bestand op.
De bucket blijft staan voor #163 en #164, en de run laat er niets achter onder `unity-spike/`.
