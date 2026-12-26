# Apache Polaris werkt met DuckDB op OVHcloud alleen met eigen S3-sleutels, net als Lakekeeper

Apache Polaris 1.9.1 accepteert OVHcloud Object Storage zonder STS als de catalogus de instelling `stsUnavailable: true` krijgt.
DuckDB 2.0.1 doet dan via Polaris CREATE met partitie, INSERT, MERGE INTO en DELETE met een eigen S3-sleutel, en PyIceberg 0.12.0 leest dezelfde stand terug.
Met STS aan faalt CREATE TABLE op OVHcloud, omdat OVHcloud Polaris geen tijdelijke sleutel geeft (HTTP 400).
Dat is dezelfde fout als bij Lakekeeper in #94.
Login via Keycloak en rechten op één tabel werken.
De lezer leest zijn eigen tabel, en Polaris weigert de andere tabel en elke schrijfactie met HTTP 403.
Op OVHcloud schermen die rechten alleen de catalogus af, want een geweigerde INSERT liet toch twee nieuwe bestanden in de bucket achter.
Catalogus, tabel, principal en grants staan er na een herstart van Polaris nog, omdat de metadata in PostgreSQL staat.
Het advies is Lakekeeper te houden als Iceberg-catalogus, met Polaris als bewezen terugvaloptie.

Deze notitie hoort bij #163 en bij de rij "Catalogus van de tabellen" in [keuzes nu en later](../reference/keuzes-nu-en-later.md).
Alle runs zijn gedaan op 23 december 2026 op de Beelink, met een verse installatie van de spike-stack per run.
De uitkomsten komen uit de laatste twee runs, `just spike-polaris-run local` (run `20261223T223223Z-3246fa`) en `just spike-polaris-run ovh` (run `20261223T223325Z-96f19d`).
Twee van de drie eerdere lokale runs en een eerdere OVHcloud-run gaven dezelfde uitkomsten.
De eerste lokale run week af, door een fout in het script die daarna is hersteld.
De tabellen bevatten alleen synthetische rijen.

## Versies en omgeving

| Onderdeel | Versie of waarde |
|---|---|
| Iceberg-catalogus | Apache Polaris 1.9.1 (`docker.io/apache/polaris`), met de bootstrap uit `docker.io/apache/polaris-admin-tool` 1.9.1, beide op digest in `spikes/polaris/compose.yml` |
| Catalogusdatabase | PostgreSQL 18 (`postgres:18-alpine`) in de container, met `relational-jdbc` en het schema `polaris_schema` |
| OIDC-provider | Keycloak 26.8.2 (`quay.io/keycloak/keycloak`) in `start-dev`, met de realm `polaris-spike` uit `spikes/polaris/keycloak/polaris-spike-realm.json` |
| DuckDB | 2.0.1, met de extensies `iceberg` en `httpfs` uit de standaard-repository |
| Tweede engine | PyIceberg 0.12.0, met PyArrow 27.0.0 als FileIO |
| OVHcloud | Object Storage, regio `GRA`, endpoint `https://s3.gra.io.cloud.ovh.net`, bucket `srdp-hhs-iceberg-spike-4a0b4a9c` van #94, met alleen de prefix `polaris-spike/` |
| Lokale baseline | S3-store `pgsty/silo` (MinIO-fork met STS), zelfde script |
| Runtime | rootless Podman 5.8.4 met Docker Compose v5.8.1 |

Polaris 1.9.1 was op 23 december 2026 de nieuwste stabiele release.
Keycloak 26.8.2 is de versie uit de Keycloak-gids van Polaris bij die release.
DuckDB en PyIceberg hebben dezelfde versies als in #94, zodat de vergelijking met Lakekeeper alleen de catalogus verandert.

## Opzet

De spike is een los Compose-project `srdp-polaris-spike` in `spikes/polaris/`.
Het project publiceert geen poorten en raakt de demo-stack niet.
De admin-tool van Polaris maakt eerst de realm `POLARIS` en de root-principal aan in PostgreSQL.
Daarna maakt `spike.py` per variant een eigen catalogus aan onder `polaris-spike/<run>/<variant>/` in de bucket, en logt een regel `RESULT` per uitkomst.

| Variant | Catalogus | DuckDB | PyIceberg |
|---|---|---|---|
| own-keys | `stsUnavailable: true` | `ACCESS_DELEGATION_MODE 'none'` plus een `s3`-secret met de sleutel van de spike-gebruiker | PyArrow-FileIO met dezelfde sleutel, zonder header voor access delegation |
| sts | STS aan, de standaard van Polaris | `ACCESS_DELEGATION_MODE 'vended_credentials'` | vended credentials |
| auth | de catalogus van own-keys | een lezer met een token van Keycloak en de eigen sleutel | niet gebruikt |

In de varianten own-keys en sts doet `spike.py` dezelfde reeks als #94, met de root-principal van Polaris.

1. Catalogus aanmaken via de management-API, en `CATALOG_MANAGE_CONTENT` geven aan de catalog role `catalog_admin`.
2. In DuckDB `ATTACH` op de REST-catalogus, `CREATE SCHEMA` en `CREATE TABLE ... PARTITIONED BY (org)`.
3. `INSERT` van vier rijen, `MERGE INTO` met één update en één nieuwe rij, en `DELETE` van één rij.
4. Lezen in DuckDB, en daarna lezen in PyIceberg.
   Beide moeten vier rijen en een som van 40 op de kolom `scale` geven.

De variant auth draait op de catalogus van own-keys.
De root-principal maakt de principal `service-account-polaris-reader`, de principal role `reader` en de catalog role `persons-reader` aan.
Hij kent `reader` toe aan de principal en `persons-reader` aan `reader`.
De catalog role krijgt `TABLE_READ_DATA` op de tabel `spike.persons`.
Een tweede tabel, `spike.salaries`, krijgt geen grant.
De lezer haalt bij Keycloak een token met client credentials en werkt daarna alleen met dat token.

Na de run herstart het recept Polaris met `docker compose restart polaris`.
Daarna controleert `spike.py` met een nieuw root-token of elke catalogus, elke tabel en de grants er nog zijn, en of de tabel nog vier rijen en som 40 geeft.
Aan het eind toont het recept het geheugen van de containers met `docker stats --no-stream`, en verwijdert de run alles onder zijn eigen prefix in de bucket.

## Uitkomsten op OVHcloud

De eerste tabel vergelijkt de route met eigen sleutels, de tweede de route met STS.
De kolom Lakekeeper komt uit spike #94, varianten eigen-sleutels en sts.
[De vergelijking van tabelformaten](../reference/tabelformaten.md) vat die spike samen.

| Operatie, eigen sleutels | Polaris 1.9.1 | Lakekeeper v0.15.3 (#94) |
|---|---|---|
| Catalogus of warehouse aanmaken | werkt | werkt |
| `ATTACH`, `CREATE SCHEMA` | werkt | werkt |
| CREATE TABLE met `PARTITIONED BY` | werkt | werkt |
| INSERT | werkt | werkt |
| MERGE INTO | werkt | werkt |
| DELETE | werkt | werkt |
| Lezen in DuckDB | werkt, 4 rijen en som 40 | werkt, 4 rijen en som 40 |
| Lezen in PyIceberg | werkt, 4 rijen en som 40, 3 snapshots | werkt, 4 rijen en som 40, 3 snapshots |
| Lezen na een herstart van de catalogus | werkt, 4 rijen en som 40 | niet gemeten in #94 |

| Operatie, STS | Polaris 1.9.1 | Lakekeeper v0.15.3 (#94) |
|---|---|---|
| Catalogus of warehouse aanmaken | werkt, want Polaris test STS hier niet | faalt (2) |
| `ATTACH`, `CREATE SCHEMA` | werkt | niet bereikt |
| CREATE TABLE met `PARTITIONED BY` | faalt (1) | niet bereikt |
| INSERT, MERGE INTO, DELETE | niet bereikt | niet bereikt |
| Lezen in DuckDB en PyIceberg | niet bereikt | niet bereikt |

Elke operatie met eigen sleutels geeft in de `RESULT`-regels "werkt".
Bij elkaar opgeteld werkt de route met eigen sleutels met een omweg, zoals bij Lakekeeper in #94.
De omweg is dat DuckDB en PyIceberg een eigen S3-sleutel krijgen, en dat de catalogus `stsUnavailable: true` krijgt.
De route met STS faalt op OVHcloud.

MERGE INTO en DELETE schrijven in DuckDB 2.0 merge-on-read, en PyIceberg past die delete-bestanden correct toe.
PyIceberg telt na de DELETE vier rijen en drie snapshots.

De foutmeldingen, ingekort tot de beslissende regel:

1. Polaris weigert CREATE TABLE met HTTP 400 en geeft de fout van STS door.
   `Request to 'http://polaris:8181/api/catalog/v1/sts-20261223T223325Z-96f19d/namespaces/spike/tables' returned a non-200 status code (BadRequest_400) ... {"error":{"message":"(Service: Sts, Status Code: 400, Request ID: tx8195579d2c39418babf67-006b2c4c63, ...)","type":"StsException"`.
   Polaris vraagt bij CREATE TABLE via STS een tijdelijke sleutel voor de nieuwe tabel.
   OVHcloud beantwoordt die aanroep op het S3-endpoint met een request-ID van de vorm `tx...`, en geeft geen sleutel uit.
   De fout komt van het endpoint voor tabellen, dus `CREATE SCHEMA` was al gelukt.
2. Lakekeeper weigert het warehouse met HTTP 412: `Storage validation failed [vended-credentials-issued]: Failed to create short-term credential: STS request failed: HTTP 400`.
   Lakekeeper test STS al bij het aanmaken van het warehouse, en Polaris pas bij de eerste tabel.

Remote signing is in deze spike niet getest.
De code van Polaris 1.9.1 kent een delegatiemodus `REMOTE_SIGNING` (`DefaultAccessDelegationModeResolver.java` bij de tag `apache-polaris-1.9.1`).
DuckDB 2.0.1 kan geen remote signing, zoals #94 liet zien, dus voor DuckDB verandert dat niets.

## Uitkomsten van de lokale baseline

Op de lokale S3-store met STS werken alle operaties in de varianten own-keys en sts, inclusief het lezen door PyIceberg.
In de variant sts lezen en schrijven DuckDB en PyIceberg met de tijdelijke sleutels die Polaris uitdeelt.
Na de herstart geven de catalogi van beide varianten weer vier rijen en som 40.
De variant auth geeft lokaal precies dezelfde uitkomsten als op OVHcloud.
Alleen de variant sts verschilt, en die verschilt omdat OVHcloud geen tijdelijke sleutels uitgeeft.

## Opslag zonder STS

Polaris accepteert een S3-opslag zonder STS met de instelling `stsUnavailable: true` in de `storageConfigInfo` van de catalogus.
De instelling staat in `spec/polaris-management-service.yml` bij de tag `apache-polaris-1.9.1` ([bron](https://github.com/apache/polaris/blob/apache-polaris-1.9.1/spec/polaris-management-service.yml)).
De beschrijving daar zegt dat Polaris dan geen STS-endpoints gebruikt, en dat Polaris daarmee ook geen opslagsleutels aan clients uitdeelt.
De instelling is volgens die beschrijving bedoeld voor S3-compatibele opslag zonder STS.

De catalogus van de spike heeft verder deze waarden in `storageConfigInfo`:

- `storageType: S3`, met `allowedLocations` gelijk aan de prefix van de catalogus.
- `endpoint` gelijk aan het S3-endpoint van OVHcloud, en `region` gelijk aan de regio.
- `pathStyleAccess: true`.

Polaris schrijft de metadata met een vaste sleutel uit de omgeving van de container (`AWS_ACCESS_KEY_ID` en `AWS_SECRET_ACCESS_KEY`).
Die sleutel geldt in deze spike voor alle catalogi.
Een sleutel per catalogus is niet getest.
Lakekeeper bewaart de opslagsleutel per warehouse, versleuteld in zijn database (#94).

De server zelf heeft alleen `polaris.features."SUPPORTED_CATALOG_STORAGE_TYPES": '["S3"]'` nodig.
`ALLOW_INSECURE_STORAGE_TYPES`, `endpointInternal` en de checksum-instellingen van de AWS SDK waren voor Polaris niet nodig.
De realm-vlag `SKIP_CREDENTIAL_SUBSCOPING_INDIRECTION` is niet gebruikt, omdat de beschrijving in `FeatureConfiguration.java` hem voor tests bedoelt en naar `stsUnavailable` verwijst.

## Rechten per tabel en login via OIDC

Polaris accepteert tokens van Keycloak met `polaris.authentication.type: mixed`.
In die stand blijft het tokenendpoint van Polaris zelf werken voor de root-principal.
Polaris controleert de audience `polaris`, neemt de naam van de principal uit `preferred_username` en zet de realm-rol `reader` om naar `PRINCIPAL_ROLE:reader`.
De instellingen staan in de [Keycloak-gids van Polaris 1.9.1](https://github.com/apache/polaris/blob/apache-polaris-1.9.1/site/content/guides/keycloak/docker-compose.yml) en in `spikes/polaris/compose.yml`.

| Stap | Uitkomst, lokaal en op OVHcloud |
|---|---|
| Principal, principal role, catalog role en tabel `spike.salaries` zonder grant aanmaken | werkt |
| Token van Keycloak met client credentials, met `aud` `polaris` en de realm-rol `reader` | werkt, `GET /api/catalog/v1/config` geeft HTTP 200 |
| `spike.persons` lezen met `TABLE_READ_DATA` op de tabel en `NAMESPACE_READ_PROPERTIES` op de namespace | werkt, 4 rijen en som 40 |
| `spike.salaries` lezen | geweigerd, HTTP 403 (3) |
| INSERT in `spike.persons` | geweigerd bij de commit, HTTP 403 (4), met 2 nieuwe objecten in de bucket |
| Principal en grants na een herstart | werkt, beide grants zijn er nog |

De volledige tekst van de meldingen komt uit een eerdere run van dezelfde dag, want de bewaarde logs van de laatste twee runs kappen ze af.
De foutmeldingen bij de weigeringen zijn:

3. `GetTableInformation endpoint returned response code Forbidden_403 with message "Principal 'service-account-polaris-reader' with activated PrincipalRoles '[reader]' and activated grants via '[persons-reader, reader]' is not authorized for op LOAD_TABLE"`.
4. `Failed to commit Iceberg transaction: Request to 'http://polaris:8181/api/catalog/v1' returned a non-200 status code (Forbidden_403). message: Principal 'service-account-polaris-reader' ... is not authorized for op COMMIT_TRANSACTION`.

Een directe aanroep van de REST-API met hetzelfde token gaf in beide gevallen ook HTTP 403.
De lezer had precies twee grants nodig, `TABLE_READ_DATA` op de tabel en `NAMESPACE_READ_PROPERTIES` op de namespace.
`NAMESPACE_LIST` en `TABLE_LIST` waren niet nodig.

De principal moet vooraf in Polaris bestaan.
Een token van Keycloak voor een principal die nog niet in Polaris bestond, kreeg in de eerste test HTTP 401 op de management-API.
De Keycloak-gids van Polaris maakt de principal ook eerst aan.
De spike kende de principal role `reader` daarnaast in Polaris zelf toe aan de principal.
De foutmeldingen noemen `activated PrincipalRoles '[reader]'`, dus Polaris activeert de rol uit het token.
Of de rol uit het token zonder die toekenning in Polaris genoeg is, is niet getest.
Login via Zitadel, de IdP van de demo, is niet getest.
Een login van een mens via de browser is ook niet getest.

De geweigerde INSERT liet op beide doelen 2 nieuwe objecten achter onder de prefix van de catalogus, 24 objecten vóór en 26 na de INSERT.
Met `ACCESS_DELEGATION_MODE 'none'` schrijft DuckDB de Parquet-bestanden met zijn eigen sleutel, en pas daarna weigert Polaris de commit.
De tabel bleef op vier rijen en som 40, zoals het lezen na de herstart laat zien.
Wie een eigen sleutel heeft, kan dus schrijven in de bucket, ook als Polaris de commit weigert.
Of die sleutel `spike.salaries` direct uit de bucket kan lezen, is in deze spike niet getest.
Bij Unity Catalog lukte dat wel in [spike #249](2026-12-23-unity-catalog-duckdb-ovhcloud.md).
De grants van Polaris schermen op OVHcloud zonder STS daarom de catalogus af, en de policy van de S3-sleutel schermt de data af.
Tijdelijke toegang per tabel kan dat verschil opheffen, en die vraag ligt bij spike #164.

## Vergelijking met Lakekeeper

| Punt | Apache Polaris 1.9.1 (#163) | Lakekeeper v0.15.3 (#94) |
|---|---|---|
| DuckDB schrijft op OVHcloud | werkt met eigen sleutel, met MERGE en DELETE | werkt met eigen sleutel, met MERGE en DELETE |
| Tijdelijke toegang op OVHcloud | faalt bij CREATE TABLE, STS HTTP 400 | faalt bij het warehouse, STS HTTP 400 |
| Rechten per tabel | ingebouwd, met principal roles, catalog roles en grants op catalogus, namespace en tabel; getest, lezen op één tabel werkt en de rest geeft HTTP 403 | niet getest in #94; volgens de vergelijking van #249 ingebouwd met OpenFGA |
| Login via OIDC | werkt met Keycloak; de principal en zijn rol staan vooraf in Polaris, en Polaris activeert de rol uit het token | niet getest in #94 |
| Beheer, bootstrap | eenmalige container met de admin-tool (`bootstrap --realm=POLARIS`); het schema `polaris_schema` moet vooraf bestaan, want Polaris 1.9.1 maakt het niet zelf aan | eenmalige container `migrate` uit hetzelfde image, en daarna `POST /management/v1/bootstrap` |
| Beheer, herstart | gemeten, catalogi, tabellen, principal en grants blijven | niet gemeten in #94 |
| Beheer, upgrade | niet gemeten | niet gemeten; het image heeft het commando `migrate`, dat #94 bij elke start draait |
| Geheugen | 674 tot 714 MiB in zes metingen, na de herstart en een korte controle | 40 MiB in één meting in #163, direct na een volledige lokale run van #94 |
| Extra dienst voor de login | Keycloak in `start-dev`, 975 tot 1028 MiB in zes metingen | geen in #94 |
| Image, volgens `docker image ls` | 742 MB, plus 555 MB voor de admin-tool | 229 MB, één image voor `migrate` en `serve` |
| Database | PostgreSQL 18, getest | PostgreSQL 17, getest |
| Leverancier en licentie | Apache-2.0, Apache Software Foundation (VS), gestart door Snowflake; [eusovereigntyscore](https://eusovereigntyscore.eu) 10 / 80 / 65 | Apache-2.0, Vakamo (Duitsland); geen score |

Het geheugen is niet onder gelijke omstandigheden gemeten.
Polaris is gemeten na de herstart, toen de JVM sinds zijn start alleen de korte herstartcontrole had gedaan.
Lakekeeper is in deze spike gemeten met `just iceberg-spike-run local` van #94, direct na de volledige reeks van die spike.
Geen van beide containers had een geheugenlimiet, en de host heeft 124,9 GiB.
Polaris is een JVM met Quarkus en Lakekeeper is een Rust-binary, dus een groot verschil ligt in de lijn der verwachting.
De exacte verhouding na dezelfde werklast is niet gemeten.
Keycloak hoort bij de kosten van de IdP, en een platform met Zitadel heeft die dienst al.

## Advies

Houd Lakekeeper als Iceberg-catalogus voor pad D, en houd Apache Polaris als terugvaloptie.
Op OVHcloud doen beide catalogi hetzelfde, want DuckDB schrijft de hele keten alleen met eigen sleutels en tijdelijke sleutels falen bij beide op dezelfde STS-fout.
Deze spike bewijst dat de rechten per tabel en de login via OIDC van Polaris werken.
Zonder STS schermen die rechten alleen de catalogus af, zoals de geweigerde INSERT met twee achtergebleven bestanden laat zien.
Met een writer- en een reader-sleutel per rol zijn de data even goed beschermd als bij Lakekeeper.
DuckLake werkt zo nu al en #94 adviseert het voor Iceberg.
Polaris kost daarbij meer.
De JVM van Polaris gebruikte ongeveer 700 MiB en Lakekeeper 40 MiB, maar die waarden zijn niet onder gelijke omstandigheden gemeten.
Polaris vraagt ook een aparte bootstrap-tool en een schema dat de beheerder vooraf aanmaakt.
Lakekeeper komt van een Duitse leverancier en Polaris van een Amerikaanse stichting, en dat weegt mee in de keuze voor een Europees platform.
Het open punt is dat de login via OIDC en de rechten van Lakekeeper nog niet getest zijn.
Faalt Lakekeeper daarop, dan is Polaris de terugvaloptie waarvan de rechten en de login nu bewezen zijn.
[Spike #389](2026-12-24-lakekeeper-oidc-rechten.md) heeft de login en de rechten van Lakekeeper daarna getest, en het advies blijft Lakekeeper met Polaris als terugvaloptie.
Als #164 een manier vindt om op OVHcloud tijdelijke sleutels te krijgen, is deze spike opnieuw te draaien met `just spike-polaris-run ovh`, zonder andere wijzigingen.

## Bestanden en secrets

| Wat | Waar |
|---|---|
| Compose, script, realm en schema | `spikes/polaris/compose.yml`, `spikes/polaris/spike.py`, `spikes/polaris/keycloak/polaris-spike-realm.json` en `spikes/polaris/postgres/create-polaris-schema.sql` |
| Recepten | `just spike-polaris-run <local\|ovh>` en `just spike-polaris-down`, met het hulprecept `_spike-polaris-secret` |
| Tests | `tests/spikes/test_polaris_compose.py` |
| Bucket en S3-gebruiker | die van #94 uit `deploy/opentofu/ovhcloud/iceberg-spike/`, met alleen de prefix `polaris-spike/` |

De nieuwe secrets staan in `~/.config/srdp-hhs/polaris-spike.secrets`, met mode 600.
Het recept maakt ze aan als het bestand ontbreekt, en `just spike-polaris-down` verwijdert het bestand.

| Sleutel | Account |
|---|---|
| `POLARIS_SPIKE_PG_PASSWORD` | gebruiker `postgres` van de database van Polaris |
| `POLARIS_SPIKE_ROOT_CLIENT_ID`, `POLARIS_SPIKE_ROOT_CLIENT_SECRET` | root-principal van de realm `POLARIS` in Polaris |
| `POLARIS_SPIKE_KEYCLOAK_ADMIN`, `POLARIS_SPIKE_KEYCLOAK_ADMIN_PASSWORD` | eerste beheerder van de spike-Keycloak |
| `POLARIS_SPIKE_READER_CLIENT_SECRET` | client `polaris-reader` in de realm `polaris-spike` van Keycloak |
| `POLARIS_SPIKE_LOCAL_S3_ACCESS_KEY_ID`, `POLARIS_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY` | root-gebruiker van de lokale S3-store |

De OVHcloud-sleutels komen uit het bestaande `~/.config/srdp-hhs/iceberg-spike.secrets` van #94.
De tokens van Polaris en Keycloak bestaan alleen in het geheugen van de runner.
De sleutels van de principal `service-account-polaris-reader` bestaan alleen in de database van Polaris, en die verdwijnt met het volume.

## Reproduceren

1. Draai `just iceberg-spike-bucket` als `~/.config/srdp-hhs/iceberg-spike.secrets` nog niet bestaat.
2. Draai `just spike-polaris-run local` voor de lokale baseline.
3. Draai `just spike-polaris-run ovh` voor de run op OVHcloud.
4. Lees de regels `RESULT` en de uitvoer van `docker stats` aan het eind van elke run.
5. Draai `just spike-polaris-down` om de containers, de volumes en het secrets-bestand te verwijderen.
6. Draai `just iceberg-spike-destroy` niet, want #164 gebruikt de bucket nog.

Het recept zet `DOCKER_HOST` zelf op de Podman-socket als die bestaat.
Elke run begint met `down -v --remove-orphans` en ruimt aan het eind zijn eigen prefix in de bucket op.
