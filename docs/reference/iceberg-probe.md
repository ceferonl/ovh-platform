# Probe: Iceberg op Lakekeeper met Garage

Deze pagina legt vast wat DuckDB, dlt en Lakekeeper doen op een Iceberg-warehouse in Garage, met login via Zitadel over HTTPS.
De keuze tussen DuckLake en Iceberg per deploy (#382) bouwt op deze uitkomsten.
De meting liep op 24 december 2026 op de Beelink.
Twee volledige runs van `just iceberg-probe-run` gaven elk 111 regels met dezelfde uitkomsten.
De eerste run volgde op een verse installatie van de probe-stack, en de tweede op een tweede `just iceberg-probe-up`.
Een deel van de uitkomsten komt uit een losse controle buiten het script, en [Losse controles](#losse-controles) noemt die.
De tabellen bevatten alleen synthetische rijen.
De run op de volledige stack staat in [Live op de Beelink](#live-op-de-beelink).

[Spike #389](lakekeeper-rechten.md) beantwoordde de vragen over rechten per tabel, rollen en herstart al.
Deze probe herhaalt daarvan alleen wat door Garage, HTTPS of een recht op het warehouse kan verschillen.

## Uitkomst per vraag

| Vraag | Uitkomst |
|---|---|
| 1. Overschrijven | `DELETE` plus `INSERT` in één transactie werkt en houdt de historie. `CREATE OR REPLACE TABLE` werkt niet. |
| 2. Snapshots per overschrijving | Twee, één voor de `DELETE` en één voor de `INSERT`. Bij lege data zijn het er één of nul. |
| 3. `AT (VERSION => id)` na een schemawijziging | Werkt, met de kolommen van die snapshot. |
| 4. Twee tabellen tegelijk | Geen conflict, ook niet met een eigen registertabel in `_lake` per tabel. |
| 5. Login en weigeringen | Werkt. Een lezer met `select` krijgt HTTP 403 op `INSERT` en `DROP TABLE`. |
| 6. Rechten van de schrijver | `create` plus `modify` op het warehouse is de kleinste set die alles toestaat. |
| 7. Verwijderen | `DROP TABLE` werkt. `DROP SCHEMA ... CASCADE` werkt niet in DuckDB. |
| 8. Gelijktijdig een schema maken | De verliezer krijgt een `TransactionException` met `Conflict_409` en `AlreadyExistsException`. |
| 9. dlt | `append` werkt, en DuckDB leest de tabel als lezer. Na een `DROP TABLE` zonder purge komen de oude rijen terug. |

## Versies

| Onderdeel | Versie |
|---|---|
| DuckDB | 2.0.0, uit `uv.lock` |
| Extensies van DuckDB | `iceberg` `4c0c0874c4`, `httpfs` `77392a7207`, `avro` `345c3f4e82` |
| dlt | 1.33.0, uit `uv.lock` |
| PyIceberg | 0.12.0, met `pyiceberg-core` 0.11.0 en PyArrow 24.0.0 |
| s3fs | 2026.9.0 |
| Lakekeeper | v0.15.3, `sha256:44c71546537d905e6b0a4c4e0b754998e0f8c65b6eab0b7b3c40849082dfb628` |
| OpenFGA | v1.14.0, `sha256:f0d5591d7ddda326ac4b84dbc9d9192cb13e97f79957749006ef0774b0d818f6` |
| Zitadel | v4.11.1, `sha256:a9f1ed98e0ab7f98cadecab90a47226b735ffad3ed0f318abd7817839518fb1a` |
| Garage | v2.4.1, `sha256:9c96caa2612d3411acc5b0e6701fb238dbfba33e533a6d7d3d811a4b12d0d020` |
| PostgreSQL | `postgres:18-alpine`, `sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873` |
| Traefik | v3.6.2, als TLS-proxy voor Zitadel |

DuckDB 2.0.1 met `iceberg` `f979b5b28a` gaf bij een losse controle dezelfde drie uitkomsten voor `CREATE OR REPLACE`, `DROP SCHEMA ... CASCADE` en `DELETE` plus `INSERT`.
De andere vragen zijn op 2.0.1 niet herhaald.

## De stack

De probe draait in een eigen Compose-project `srdp-iceberg-probe`, met `deploy/docker/docker-compose.iceberg-probe.yml`.

| Doel | Commando |
|---|---|
| Starten en inrichten, ook als de stack al draait | `just iceberg-probe-up` |
| Alle vragen draaien, of een keuze | `just iceberg-probe-run` of `just iceberg-probe-run 4 7` |
| De login vanuit een container draaien | `just iceberg-probe-run-container` |
| De tests met de marker `lakekeeper` draaien | `just iceberg-probe-test` |
| Stoppen met behoud van data | `just iceberg-probe-stop` |
| Alles verwijderen, met secrets en CA | `just iceberg-probe-down` |

| Dienst | Adres op de host | Adres in het netwerk van het project |
|---|---|---|
| Lakekeeper | `http://127.0.0.1:18181` | `http://lakekeeper:8181` |
| Zitadel, de issuer | `https://auth.iceberg-probe.localhost:18443` | hetzelfde adres, als alias van `tls-proxy` |
| Lakekeeper met `allowall`, met een eigen database | `http://127.0.0.1:18182` | `http://lakekeeper-allowall:8181` |
| Garage, S3 | `http://s3.iceberg-probe.localhost:3900` | hetzelfde adres, als alias van `garage` |
| Garage, beheer | `http://127.0.0.1:13903` | `http://garage:3903` |

De S3-naam is op de host en in Lakekeeper gelijk, omdat `*.localhost` op de host naar loopback wijst.
Een test op de host heeft daarom geen aparte instelling voor S3 nodig.
Voor zo'n test is `LAKEKEEPER_TEST_URL` gelijk aan `http://127.0.0.1:18181`.
`LAKEKEEPER_ALLOWALL_TEST_URL` wijst naar de tweede server, die wel de login maar geen rechten controleert.
Die server heeft geen vast warehouse, want alleen de tests gebruiken hem.
De test leest alle andere instellingen uit het secretsbestand van de probe, en faalt als daar een waarde ontbreekt.
Elke test maakt een eigen warehouse met een eigen `key-prefix` in de bucket `lake`, en ruimt dat na afloop op.

De secrets staan in `~/.config/platform/iceberg-probe.secrets` met mode 600.
De clients staan daar als `ICEBERG_PROBE_CLIENTS__<ACCOUNT>__CLIENT_ID` en `ICEBERG_PROBE_CLIENTS__<ACCOUNT>__CLIENT_SECRET`, met `ADMIN`, `WRITER`, `READER` of `CANDIDATE` als account.
Het id van het Zitadel-project staat in `ICEBERG_PROBE_ZITADEL_PROJECT_ID`.
De CA staat in `~/.config/platform/iceberg-probe/certs/ca.crt`.

De databases van Lakekeeper en OpenFGA hebben elk een eigen rol zonder superuser.
De migratie van Lakekeeper maakt daarin zelf de extensies `uuid-ossp`, `pgcrypto`, `pg_trgm`, `btree_gin` en `btree_gist`.
Dat lukt omdat de rol eigenaar van zijn database is.

## Vraag 1: overschrijven

Elke vorm draaide op een bestaande tabel met één snapshot.

| Vorm | Uitkomst |
|---|---|
| `CREATE OR REPLACE TABLE ... AS` | `Not implemented Error: CREATE OR REPLACE not supported in DuckDB-Iceberg. Please use separate Drop and Create Statements` |
| `DROP TABLE` en `CREATE TABLE` in één transactie | `Not implemented Error: Cannot create table deleted within a transaction` |
| `DELETE` en `INSERT` in één transactie | werkt, historie blijft |
| `TRUNCATE` en `INSERT` in één transactie | werkt, historie blijft |
| `DELETE` en `INSERT` als losse statements | werkt, historie blijft, en een lezer kan de lege tabel ertussen zien |
| `ADD COLUMN`, `DELETE` en `INSERT` in één transactie | werkt |
| `DROP COLUMN`, `DELETE` en `INSERT` in één transactie | werkt |
| `INTEGER` verbreden naar `BIGINT` in die transactie | werkt |
| `INTEGER` wijzigen naar `VARCHAR` in die transactie | `Catalog Error: Column 'id' of type 'INTEGER' can't be altered to type 'VARCHAR'` |
| Dezelfde kolom met `DROP COLUMN` en `ADD COLUMN` een ander type geven | werkt, en de kolom komt achteraan |

Een tabel kan zijn laatste kolom niet verliezen, met de melding `Cannot drop column: table 'a' only has one column remaining!`.
Voeg nieuwe kolommen daarom toe voordat je oude verwijdert.

`ADD COLUMN` met een struct of een lijst geeft `Not implemented Error: ADD COLUMN for Nested Types not supported for Iceberg tables`.
Alleen `CREATE TABLE` kan zo'n kolom maken.

Een nieuwe kolom staat altijd achteraan, dus `INSERT INTO ... BY NAME` is nodig als de bron een andere volgorde heeft.

Iceberg kent niet elk type van DuckDB.

| Type in de bron | In de tabel |
|---|---|
| `TINYINT`, `SMALLINT`, `UTINYINT`, `USMALLINT` | `INTEGER` |
| `UINTEGER` | `BIGINT` |
| `HUGEINT` | `DECIMAL(38,0)` |
| `UBIGINT`, `TIMESTAMP_MS`, `INTERVAL`, `JSON`, `ENUM` | geweigerd, met een melding zoals `Column type UBIGINT is not a valid Iceberg Type.` |
| `TIMESTAMP_NS` | geweigerd, want dat type vraagt `format-version` 3 en DuckDB maakt versie 2 |

`iceberg_snapshots` geeft `snapshot_id` als `UBIGINT` en `timestamp_ms` als `TIMESTAMP_MS`.
Een registertabel heeft daarom `BIGINT` en `TIMESTAMP` nodig.

## Vraag 2: snapshots per overschrijving

| Geval | Nieuwe snapshots |
|---|---|
| `CREATE TABLE ... AS` | 1 |
| Rijen over rijen | 2 |
| Nul rijen over rijen | 1 |
| Rijen over een lege tabel | 1 |
| Nul rijen over een lege tabel | 0 |
| `CREATE TABLE ... AS` zonder rijen | 0 |

De nieuwe snapshots zijn vóór de `COMMIT` niet zichtbaar in `iceberg_snapshots`.
Een register kan het id dus pas na de commit van de datatabel schrijven.
De tussensnapshot van de `DELETE` is een leesbare, lege versie.

DuckDB schrijft een `DELETE` als merge-on-read en laat de oude databestanden in de tabel staan.

| Overschrijvingen van 100.000 rijen | Databestanden | Deletebestanden | Schrijven | Lezen |
|---|---|---|---|---|
| 1 | 2 | 1 | 0,12 tot 0,13 s | 0,06 tot 0,11 s |
| 30 | 31 | 30 | 0,26 tot 0,36 s | 0,17 tot 0,20 s |
| 60 | 61 | 60 | 0,34 tot 0,36 s | 0,16 tot 0,20 s |

De tijden zijn de laagste en de hoogste gemeten waarde.
De tabel groeit dus met elke overschrijving, en alleen onderhoud buiten DuckDB kan dat terugbrengen.
`write.delete.mode = copy-on-write` helpt niet, want DuckDB weigert dan de `DELETE` met `DuckDB-Iceberg only supports merge-on-read for deletes, updates and merges`.

## Vraag 3: een oudere versie lezen

De tabel kreeg eerst een kolom erbij en verloor daarna een andere kolom.
De lezer las daarna elke van de vijf snapshots met `AT (VERSION => id)`.
Elke snapshot toont de kolommen die hij had toen hij ontstond.
Een onbekend id geeft `Could not find snapshot with id 42`.

## Vraag 4: tegelijk committen

Twee processen openden elk een transactie, wachtten op elkaar en committen daarna tegelijk, tien rondes lang.

| Geval | Uitkomst |
|---|---|
| Twee tabellen overschrijven, elk met een eigen registertabel in `_lake` | 20 van 20 commits gelukt |
| Aan één tabel toevoegen met `INSERT` | 20 van 20 commits gelukt |
| Eén tabel overschrijven, als controle | in elke run mislukten commits met een conflict |

De melding bij het conflict is `TransactionException: TransactionContext Error: Failed to commit: Failed to commit Iceberg transaction: DELETE on "a" conflicts with a concurrent commit (scanned snapshot <id>, now at <id>); re-run the DELETE.`

## Vraag 5: login en weigeringen

### Lakekeeper vertrouwt de issuer

| Instelling van Lakekeeper | Waarde |
|---|---|
| `LAKEKEEPER__OPENID_PROVIDER_URI` | `https://auth.iceberg-probe.localhost:18443`, gelijk aan `iss` in het token |
| `LAKEKEEPER__OPENID_AUDIENCE` | het id van het Zitadel-project |
| `LAKEKEEPER__OPENID_SUBJECT_CLAIM` | `sub` |
| `SSL_CERT_FILE` | `/etc/certs/ca.crt`, een mount van het CA-bestand |

Lakekeeper haalt bij zijn start `/.well-known/openid-configuration` op bij de issuer, via de netwerkalias van de TLS-proxy.
Zonder `SSL_CERT_FILE` met de eigen CA stopt Lakekeeper met `invalid peer certificate: UnknownIssuer` en `Failed to create required OIDC authenticator for oidc`.
`SSL_CERT_FILE` vervangt de publieke CA's van de image, want met alleen de eigen CA weigerde Lakekeeper een publieke issuer.
Met een bestand dat de publieke CA's en de eigen CA bevat, vertrouwde Lakekeeper beide.
Zo'n bestand is nodig voor een deploy met een eigen CA en een opslag met een publiek certificaat.
Een deploy met alleen publieke certificaten laat de variabele weg.

De accounts in Zitadel hebben `ACCESS_TOKEN_TYPE_JWT`.
Het token is een JWT met `RS256`, met alleen het project-id in `aud`, en het is 43.200 seconden geldig.

### DuckDB logt in

```sql
INSTALL httpfs; INSTALL avro; INSTALL iceberg;
LOAD httpfs; LOAD iceberg;
SET ca_cert_file = '/etc/certs/ca.crt';
CREATE SECRET lakekeeper (
    TYPE iceberg,
    CLIENT_ID '<client-id>',
    CLIENT_SECRET '<client-secret>',
    OAUTH2_SERVER_URI 'https://auth.iceberg-probe.localhost:18443/oauth/v2/token',
    OAUTH2_SCOPE 'openid urn:zitadel:iam:org:project:id:<project-id>:aud'
);
CREATE SECRET garage (
    TYPE s3,
    KEY_ID '<key-id>',
    SECRET '<secret>',
    ENDPOINT 's3.iceberg-probe.localhost:3900',
    REGION 'garage',
    URL_STYLE 'path',
    USE_SSL false
);
ATTACH 'lake' AS ducklake (
    TYPE iceberg,
    ENDPOINT 'http://127.0.0.1:18181/catalog',
    SECRET lakekeeper,
    ACCESS_DELEGATION_MODE 'none'
);
```

- De extensie `iceberg` vraagt `avro`, ook als `avro` niet apart geladen wordt.
  Zonder `avro` faalt `LOAD iceberg` met `The iceberg extension requires the avro extension, but it could not be loaded.`
- `ca_cert_file` bestaat pas als `httpfs` geladen is.
- `ca_cert_file` vervangt de publieke CA's, net als `SSL_CERT_FILE` bij Lakekeeper.
  Een bestand met de publieke CA's en de eigen CA samen werkte ook voor de login.
- De omgevingsvariabelen `SSL_CERT_FILE` en `CURL_CA_BUNDLE` hebben op DuckDB geen effect.
- `CREATE SECRET` haalt het token al op, dus een fout met het certificaat komt uit dat statement.
- Zonder `OAUTH2_SCOPE` geeft Lakekeeper `Unauthorized_401` op `/catalog/v1/config`.
- Zonder `REGION`, `URL_STYLE` of `USE_SSL` in het S3-secret mislukt het schrijven naar Garage.
- Zonder `ACCESS_DELEGATION_MODE 'none'` gebruikt DuckDB het S3-secret niet, en Garage antwoordt met HTTP 403.
- Een open verbinding haalt zelf een nieuw token.
  Met een geldigheid van 20 seconden werkten lezen en schrijven na 110 seconden nog, terwijl Lakekeeper een los token uit dezelfde tijd met HTTP 401 weigerde.

### DuckDB in een container bereikt `*.localhost` niet

De standaard HTTP-client van DuckDB vertaalt elke naam op `.localhost` naar loopback en slaat de DNS van het netwerk over.
In een container faalt de tokenaanvraag aan `auth.iceberg-probe.localhost` daarom met `Could not connect to server`.
Python bereikte dezelfde naam vanuit dezelfde container wel.
Een luisteraar op `127.0.0.1:18443` in de container kreeg de verbinding van DuckDB, terwijl de DNS het adres van de proxy gaf.
Een naam zonder `.localhost` voor dezelfde proxy bereikte DuckDB wel.
De lokale stack heeft `auth.srdp.localhost` als issuer en krijgt dus dezelfde fout.

| Instelling in de container | Uitkomst |
|---|---|
| Alleen `ca_cert_file` | geen verbinding |
| `SET httpfs_client_implementation = 'httplib'` | login werkt, zonder controle van het certificaat |
| Ook `SET enable_server_cert_verification = true` | weigert een onbekende CA, met `SSL server verification failed` |
| Alle drie samen | login werkt, met controle van het certificaat |

**De client `httplib` controleert het certificaat standaard niet.**
Zet `enable_server_cert_verification` daarom altijd samen met `httplib`.
De standaardclient controleert het certificaat wel, ook als die instelling op `false` staat.

### Lezer en schrijver

De lezer heeft `select` op het warehouse en een eigen S3-sleutel die alleen leest.
De tabel ontstond na dat recht en na de login van de lezer.
De lezer zag het schema en de tabel, en las de rijen.

| Actie van de lezer | Met zijn eigen S3-sleutel | Met de S3-sleutel van de schrijver |
|---|---|---|
| `INSERT`, `DELETE` | Garage weigert het bestand, HTTP 403 | Lakekeeper weigert `can_commit`, HTTP 403 |
| `ALTER TABLE` | Lakekeeper weigert `can_commit`, HTTP 403 | hetzelfde |
| `CREATE TABLE` | Lakekeeper weigert `can_create_table`, HTTP 403 | hetzelfde |
| `DROP TABLE` | Lakekeeper weigert `can_drop`, HTTP 403 | hetzelfde |
| `CREATE SCHEMA` | Lakekeeper weigert `can_create_namespace`, HTTP 403 | hetzelfde |
| `DROP SCHEMA` | Lakekeeper weigert `can_delete`, HTTP 403 | hetzelfde |

De tabel hield zijn rijen.
De lezer kon zichzelf via de management-API ook geen `modify` geven en kreeg HTTP 403 op `can_grant_modify`.

### De lezer zonder rechtencontrole

Deze tabel komt van de tweede server, die met `LAKEKEEPER__AUTHZ_BACKEND=allowall` draait.
De login van de lezer is dezelfde, en Lakekeeper controleert zijn token nog steeds.

| Actie van de lezer | Met zijn eigen S3-sleutel | Met de S3-sleutel van de schrijver |
|---|---|---|
| `INSERT`, `DELETE` | Garage weigert het bestand, HTTP 403 | werkt |
| `ALTER TABLE`, `CREATE TABLE`, `CREATE SCHEMA`, `DROP TABLE` | werkt | werkt |

Een lezer kan dan dus een tabel verwijderen, ook met een S3-sleutel die alleen leest.
De tests `test_reader_cannot_write_or_drop` en `test_reader_writes_without_authorization` leggen beide tabellen vast.

### Wisselen tussen `openfga` en `allowall`

Een losse Lakekeeper met een eigen database en een eigen OpenFGA wisselde van backend, met `lakekeeper-init` na elke wissel.

| Volgorde | Uitkomst |
|---|---|
| Bootstrap onder `allowall`, daarna `openfga` | `lakekeeper-init` stopt met `Lakekeeper is bootstrapped by another identity than the one in ICEBERG_CLIENT_ID, which is no administrator.` |
| Bootstrap onder `openfga`, daarna `allowall` en weer `openfga` | `lakekeeper-init` werkt elke keer, en de tabellen van voor de wissel blijven leesbaar |
| Een schema of een tabel die onder `allowall` ontstond, daarna gelezen onder `openfga` | Schrijver en lezer krijgen `does not exist`. De schrijver kan de tabel ook niet verwijderen, en een schema met die naam geeft `Conflict_409` |

Onder `allowall` gebruikt Lakekeeper OpenFGA niet, dus daar ontbreken een nieuw schema en een nieuwe tabel.
Verwijder wat onder `allowall` ontstond daarom ook onder `allowall`.

## Vraag 6: rechten van de schrijver

Een eigen account kreeg per ronde één set rechten op het warehouse.
De tabellen van een ander tellen mee, want wie een schema of tabel maakt, is daar eigenaar van en mag er alles mee.

| Rechten op het warehouse | Eigen schema en tabel maken, overschrijven, verwijderen | Tabel maken in het schema van een ander | Tabel van een ander lezen | Tabel van een ander overschrijven, verwijderen |
|---|---|---|---|---|
| `describe` | nee | nee | ja | nee |
| `select` | nee | nee | ja | nee |
| `modify` | nee | nee | ja | ja |
| `create` | ja | ja | nee | nee |
| `create` en `select` | ja | ja | ja | nee |
| `create` en `modify` | ja | ja | ja | ja |
| `ownership` | ja | ja | ja | ja |

De schrijver krijgt `create` en `modify`, en de lezer krijgt `select`.
De schrijver heeft geen `ownership` nodig.
`describe` is genoeg om te lezen, omdat DuckDB de bestanden met zijn eigen S3-sleutel leest.
De S3-sleutel van de lezer schermt de data dus af, en het recht in Lakekeeper niet.

## Vraag 7: verwijderen

- `DROP TABLE` werkt, en een nieuwe tabel met dezelfde naam begint zonder oude snapshots.
  Een oud id geeft `Could not find snapshot with id <id>`.
- `DROP SCHEMA ... CASCADE` geeft `Not implemented Error: DROP SCHEMA <schema_name> CASCADE is not supported for Iceberg schemas currently`, ook op een leeg schema.
- `DROP SCHEMA` op een schema met een tabel geeft `Conflict_409` met `NamespaceNotEmptyException`.
- Eerst elke tabel verwijderen en daarna het schema werkt.
- `DROP TABLE` laat alle bestanden in de bucket staan.
  DuckDB vraagt dat zelf, met `purgeRequested=false` in het adres van de aanroep.
  Dat adres staat in de melding van een geweigerde `DROP TABLE`: `Request to 'http://127.0.0.1:18181/catalog/v1/<warehouse-id>/namespaces/<schema>/tables/<tabel>?purgeRequested=false' returned a non-200 status code (Forbidden_403)`.
- Met `PURGE_REQUESTED true` in `ATTACH` verwijdert Lakekeeper de bestanden op de achtergrond, in de metingen na 0,4 tot 7,7 seconden.

## Vraag 8: gelijktijdig een schema maken

Twee verbindingen maakten tien rondes lang tegelijk hetzelfde schema, en in elke ronde kreeg één van de twee een fout.
De melding hieronder is ingekort, met `<...>` voor de ids.

```text
TransactionException: TransactionContext Error: Failed to commit: Failed to commit Iceberg transaction: Request to 'http://127.0.0.1:18181/catalog/v1/<warehouse-id>/namespaces' returned a non-200 status code (Conflict_409), with reason: Conflict, body: {"error":{"message":"Namespace name '<schema>' already exist in warehouse '<warehouse-id>'","type":"AlreadyExistsException","code":409,...}}
```

De verbinding is daarna nog bruikbaar.
`CREATE TABLE IF NOT EXISTS` heeft hetzelfde probleem, met een `HTTPException` met `Conflict_409`, `Tabular with the same name already exists in the namespace` en ook `AlreadyExistsException`.

## Vraag 9: dlt

dlt schrijft met de destination `filesystem` en `table_format="iceberg"` via PyIceberg.
Naast `pyiceberg` is `s3fs` nodig, uit de extra's `dlt[pyiceberg,s3]`.

| Sleutel in `iceberg_catalog_config` | Waarde |
|---|---|
| `type` | `rest`, ook als `iceberg_catalog_type` al `rest` is |
| `uri` | `http://127.0.0.1:18181/catalog` |
| `warehouse` | `lake` |
| `credential` | `<client-id>:<client-secret>` |
| `oauth2-server-uri` | het token-adres van Zitadel |
| `scope` | dezelfde scope als bij DuckDB |
| `s3.access-key-id`, `s3.secret-access-key` | de S3-sleutel van de schrijver |
| `s3.endpoint`, `s3.region`, `s3.force-virtual-addressing` | gezet in de probe, en ook zonder elk van deze drie apart lukte het schrijven |

De `bucket_url` is `s3://lake/warehouse`, dus de bucket met de `key-prefix` van het warehouse.

- Zonder `type` faalt dlt met `1 validation error for PyicebergCatalogConfig`.
- Zonder `scope` geeft Lakekeeper HTTP 401.
- `REQUESTS_CA_BUNDLE` of `ssl.cabundle` in de configuratie laat PyIceberg de CA vertrouwen.
  `SSL_CERT_FILE` werkt niet en geeft `CERTIFICATE_VERIFY_FAILED`.
- Een tweede `append` met een nieuwe kolom voegt de kolom toe, en de oude rij krijgt daar `NULL`.
- `replace` werkte in een losse controle en hield de oude snapshots.

**Na `DROP TABLE` komen de oude rijen terug.**
dlt zet elke tabel op een vaste plek, `<bucket_url>/<dataset>/<tabel>`.
Vindt dlt de tabel niet in de catalogus en staan daar nog metadata, dan registreert dlt de oude tabel opnieuw.
In de probe stonden na `DROP TABLE` en een nieuwe `append` de oude en de nieuwe rijen samen in de tabel.
Met `PURGE_REQUESTED true` en een pauze van 30 seconden bleef alleen de nieuwe rij over.
Een append binnen de seconden van de purge is niet getest.

**dlt bewaart de secrets van de catalogus leesbaar in `trace.pickle`.**
Staat `iceberg_catalog_config` in de configuratie van dlt, zoals in de probe, dan komen het client-secret en het S3-secret zo in de lokale werkmap van de pipeline.
In de bucket en in de logs staan ze niet.
`srdp.io.lake_dlt` geeft de catalogus daarom mee aan de destination, en dan staan ze ook niet in die werkmap.

dlt bewaart zijn status in `_dlt_loads`, `_dlt_pipeline_state` en `_dlt_version` als bestanden in de bucket, buiten de catalogus.
Een `DROP TABLE` of `DROP SCHEMA` raakt die bestanden niet.
De verwachting is dat een cursor van `incremental` dan blijft staan, want dlt haalt de cursor uit die bestanden.
Dat laatste is getest met een tweede run vanuit een lege werkmap, in `tests/io/test_lake_dlt_lakekeeper.py`.
Een run van `incremental` na alleen een `DROP TABLE` is niet gemeten.

## Gevolgen voor de bouw

- `replace_table` gebruikt `ALTER TABLE`, `DELETE` en `INSERT ... BY NAME` in één transactie, en `CREATE TABLE ... AS` als de tabel nog niet bestaat.
- Een type dat DuckDB niet kan verbreden, vraagt `DROP COLUMN` en `ADD COLUMN`.
- Het register volgt na de commit, en moet omgaan met een overschrijving zonder nieuwe snapshot.
- `ensure_schema` vangt een fout met `AlreadyExistsException` op, en `drop_schemas` verwijdert eerst elke tabel.
- Een reset van brons moet de bestanden van de tabel en de status van dlt ook verwijderen.
- De images hebben de extensies `iceberg` en `avro` nodig naast `httpfs`.
- De containers van de lokale stack hebben `httplib` met controle van het certificaat nodig, zolang de issuer op `.localhost` eindigt.

## Losse controles

Deze uitkomsten zijn één keer gemeten, buiten `iceberg_lakekeeper.py`.

- Lakekeeper zonder de eigen CA, met alleen de eigen CA op een publieke issuer, en met een bestand met beide.
- DuckDB met `SSL_CERT_FILE`, met `CURL_CA_BUNDLE`, met een verkeerde CA en met een bestand met publieke en eigen CA's.
- Een eigen CA in DuckDB op een publiek adres, dat daarna `SSL peer certificate or SSH remote key was not OK` gaf.
- Het nieuwe token van een open DuckDB-verbinding, met een tijdelijk kortere geldigheid in Zitadel.
- `ATTACH` zonder `ACCESS_DELEGATION_MODE`.
- De luisteraar op loopback en de andere naam van de proxy in de container.
- Een tabel van een miljoen rijen schrijven en lezen met `httplib` in de container.
- De lezer die zichzelf `modify` geeft.
- dlt met `replace`, en dlt zonder `s3.endpoint`, `s3.region` of `s3.force-virtual-addressing`.
- De wissel tussen `openfga` en `allowall`, op 25 december 2026.
- Het secret in `trace.pickle` van dlt, gemeten bij de bouw van `dlt_destination`.
- DuckDB 2.0.1.
- De laatste kolom verwijderen, `ADD COLUMN` met een genest type, en `CREATE TABLE ... AS` zonder rijen.

## Live op de Beelink

Op 25 december 2026 draaide de gedeelde Compose-stack op de Beelink op Iceberg, met rootless Podman.
De code stond op commit `fc47d18d`.
De controle zonder rechtencontrole liep op commit `6900f2a6`, die alleen `authorization = false` zet.
Beide commits zijn van vóór de merge met het dagelijkse onderhoud van DuckLake (#450).
De versies waren Lakekeeper v0.15.3, OpenFGA v1.14.0, Garage v2.4.1 en DuckDB 2.0.0.
Het warehouse, de bucket en de database van Lakekeeper waren nieuw, op een stack die al bestond.

| Stap | Uitkomst |
|---|---|
| `srdp-lakekeeper-init` | Maakte het warehouse en eindigde met `Warehouse 'lake' is ready.` |
| `uc3-chain` | `SUCCESS` in 1 min 14 s, met de start van het recept erbij |
| `check-lake-access refused`, met rechtencontrole | Exitcode 0 |
| `check-lake-access allowed`, met `authorization = false` en `allowall` | Exitcode 0 |
| `hr-seed cdc-reset` en een tweede keten | In elke tabel evenveel rijen als na de eerste keten |
| De kolomquery van de OpenMetadata-setup | 308 kolommen, en geen kolom van het type `UNKNOWN` |
| Terug naar DuckLake met `beelink-up` zonder opties | Geen container van Lakekeeper, OpenFGA of Garage meer |

De keten vulde alle lagen van brons tot en met platinum.

| Tabel | Rijen |
|---|---|
| `gold.hr_contract` | 12012 |
| `gold.hr_employee` | 11228 |
| `gold.hr_organisation` | 1176 |
| `platinum.fte_per_ou` | 21 |

De lezer mocht in beide controles `SELECT` doen, en de S3-sleutel weigerde in beide de `INSERT`.
Met rechtencontrole weigerde Lakekeeper `CREATE TABLE`, `CREATE SCHEMA` en `DROP TABLE`.
Zonder rechtencontrole waren die drie toegestaan.

Na de tweede keten had elke tabel met rijen in silver, quarantine, gold en platinum twee versies.
De tabellen in brons schrijft dlt, en die hebben geen register van versies.
Een tabel die nooit rijen had, heeft op Iceberg nul versies en op DuckLake één.

Een tweede run op dezelfde dag gebruikte commit `93cfe25d`, met het onderhoud van DuckLake (#450) erin.
Het warehouse en de database van Lakekeeper bestonden toen al, van de eerste run.
`srdp-lakekeeper-init` eindigde weer met `Warehouse 'lake' is ready.`
Daarna slaagden `hr-seed reset`, `hr-seed init`, `uc3-chain` en `check-lake-access refused`.
De schedule voor het onderhoud sloeg op Iceberg zijn run over, met een melding die naar `docs/04-architecture.md` verwijst.

Na de terugkeer naar DuckLake slaagden `hr-seed reset`, `hr-seed init` en een nieuwe keten.

De server van OpenMetadata draaide niet, dus `check-openmetadata` is niet gedraaid.
De chart in een cluster, de overlay voor productie, OVHcloud en een upgrade van een bestaande installatie op Iceberg zijn niet getest.

## Niet gemeten

- Object Storage van OVHcloud; [spike #369](lake-op-objectopslag.md) mat dat met andere versies en zonder deze login.
- Kubernetes, en Docker op de Mac.
- Een upgrade van Lakekeeper of OpenFGA.
- Overschrijven van grote tabellen, en onderhoud dat de oude bestanden opruimt.
  [Spike #602](openlakeforge.md#vergelijking-met-delete-plus-insert) verving daarna een tabel van 5 miljoen rijen, en ruimde met [Floe](openlakeforge.md#onderhoud-met-floe) snapshots en wezen op van een tabel die PyIceberg schreef.
- De snelheid van `httplib` tegenover de standaardclient.
- Een nieuw token in een dlt-run die langer duurt dan de geldigheid van het token.
