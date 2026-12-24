# Lakekeeper beperkt een lezer in de catalogus tot één tabel, en rollen uit het Zitadel-token tellen daarbij niet mee

DuckDB 2.0.1 en PyIceberg 0.12.0 loggen met client credentials van Zitadel in op Lakekeeper v0.15.3.
Een lezer met het recht `select` op één tabel leest alleen die tabel.
Lakekeeper verbergt de andere tabel met HTTP 404 en weigert INSERT, DELETE, CREATE TABLE en DROP TABLE met HTTP 403.
De rechten staan er na een herstart van Lakekeeper en OpenFGA nog.
Lakekeeper en OpenFGA gebruiken na een herstart samen 94 tot 97 MiB, en Polaris gebruikte in #163 na een herstart 674 tot 714 MiB.
De rol uit het token van Zitadel geeft geen recht.
Het lidmaatschap van een rol moet daarom ook in Lakekeeper staan, en het platform heeft daarvoor een eigen synchronisatie nodig.
De weigeringen gelden alleen in de catalogus, want in deze opzet heeft de lezer dezelfde S3-sleutel als de schrijver.
Het advies is Lakekeeper te houden als Iceberg-catalogus, met Polaris als terugvaloptie.

Deze notitie hoort bij #389 en bij de rij "Catalogus van de tabellen" in [keuzes nu en later](../reference/keuzes-nu-en-later.md).
Ze sluit het open punt uit het advies van [spike #163](2026-12-23-polaris-duckdb-ovhcloud.md), waar de login en de rechten van Lakekeeper nog niet getest waren.
De uitkomsten komen uit twee runs van `just spike-lakekeeper-authz-run` op 24 december 2026 op de Beelink, elk met een verse installatie van de spike-stack.
Beide runs geven 33 regels `RESULT` met dezelfde uitkomsten, namelijk 32 keer `works` en één keer `fails`.
De ene `fails` hoort bij de rol uit het token en staat bij vraag 1.
Twee eerdere runs, van vóór een verbetering in de beoordeling van de weigeringen, gaven dezelfde uitkomsten.
De tabellen bevatten alleen synthetische rijen.

## Versies en omgeving

| Onderdeel | Versie of waarde | Digest |
|---|---|---|
| Iceberg-catalogus | Lakekeeper v0.15.3 (`quay.io/lakekeeper/catalog`) | `sha256:44c71546537d905e6b0a4c4e0b754998e0f8c65b6eab0b7b3c40849082dfb628` |
| Rechten | OpenFGA v1.14.0 (`docker.io/openfga/openfga`) | `sha256:f0d5591d7ddda326ac4b84dbc9d9192cb13e97f79957749006ef0774b0d818f6` |
| OIDC-provider | Zitadel v4.11.1 (`ghcr.io/zitadel/zitadel`), eigen instantie van de spike | `sha256:a9f1ed98e0ab7f98cadecab90a47226b735ffad3ed0f318abd7817839518fb1a` |
| Databases | PostgreSQL 18 (`postgres:18-alpine`), één server voor Lakekeeper en OpenFGA en één voor Zitadel | `sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873` |
| Opslag | lokale S3-store `pgsty/silo` `RELEASE.2026-09-03T13-18-01Z` | `sha256:885275e0f42acfdf80304c577d2e46c2c3978a276619d60b9eedd7486f104b30` |
| DuckDB | 2.0.1, met de extensies `iceberg` (`f979b5b28a`) en `httpfs` (`f71cfdb4bf`) | niet van toepassing |
| Tweede engine | PyIceberg 0.12.0, met PyArrow als FileIO | niet van toepassing |
| Runtime | rootless Podman 5.8.4 met Docker Compose v5.8.1 op de Beelink | niet van toepassing |
| Rundatum | 24 december 2026, geheugenmetingen om 17:37 en 17:38 UTC | niet van toepassing |

Lakekeeper vraagt OpenFGA v1.11 of nieuwer en test zelf tegen v1.14 ([bron](https://github.com/lakekeeper/lakekeeper/blob/v0.15.3/docs/docs/authorization-openfga.md)).
DuckDB en PyIceberg hebben dezelfde versies als in de spikes #94 en #163, en Lakekeeper heeft dezelfde versie als in #94.

## Opzet

De spike is een los Compose-project `srdp-lakekeeper-authz-spike` in `spikes/lakekeeper-authz/`.
Het project publiceert geen poorten en raakt de demo-stack en de Zitadel van de demo niet.
De opslag werkt zonder STS en zonder remote signing, zoals de variant own-keys van #163.
Lakekeeper deelt dus geen S3-sleutels uit.
DuckDB en PyIceberg krijgen de S3-sleutel rechtstreeks in hun eigen instellingen, en de lezer en de schrijver gebruiken dezelfde sleutel.

| Account in Zitadel | Rol in Zitadel | Rechten in Lakekeeper |
|---|---|---|
| `beheerder` | geen | eerste beheerder, via `POST /management/v1/bootstrap` |
| `schrijver` | `schrijver` | `create` en `modify` op de namespace `spike`, en eigenaar van de tabellen die hij maakt |
| `lezer` | `lezer` | lid van de Lakekeeper-rol `lezer`, die `select` heeft op `spike.persons` |

De schrijver maakt twee tabellen, `spike.persons` en `spike.salaries`.
Na INSERT, MERGE en DELETE heeft `persons` vier rijen en een som van 40 op de kolom `scale`.
Op `salaries` krijgt de lezer geen enkel recht.

Elke weigering is op drie manieren getoetst.

1. De engine voert de actie uit als lezer, en de foutmelding moet de weigering tonen.
2. Een directe aanroep van de REST-API met het token van de lezer toetst hetzelfde recht.
   Voor INSERT en DELETE is dat dezelfde lege commit, en voor CREATE TABLE is het een staged create die geen tabel achterlaat.
3. De schrijver doet een aanroep op dezelfde tabel of namespace en moet HTTP 200 krijgen, zodat een ontbrekende tabel niet als weigering telt.

Een run heeft twee rondes.
De eerste ronde volgt op het laden van de data.
Daarna herstart het recept OpenFGA en vervolgens Lakekeeper.
In de tweede ronde draaien alle toetsen van de lezer opnieuw, zonder dat het script rechten opnieuw zet.

## De rechten schermen de catalogus af en de data in de bucket niet

Deze beperking geldt voor alle uitkomsten hieronder.
De lezer heeft in deze spike dezelfde S3-sleutel als de schrijver.
Per ronde bleven 7 losse objecten van geweigerde acties in de bucket achter, dus de lezer kan in de bucket schrijven.
Die 7 objecten zijn 2 van de INSERT in DuckDB, 3 van de INSERT in PyIceberg en 2 van de DELETE in DuckDB.
De engine schrijft de bestanden eerst met zijn eigen sleutel, en Lakekeeper weigert daarna de commit.
De tabel `persons` bleef op vier rijen en som 40.

Direct lezen van de bestanden van `salaries` met die sleutel is niet getest.
In deze opzet houdt niets dat tegen, want het is de sleutel waarmee de schrijver de tabel maakte.
Polaris had in #163 dezelfde grens.
Die notitie zegt dat de grants van Polaris zonder STS de catalogus afschermen, en dat de policy van de S3-sleutel de data afschermt.

## Vraag 1: login via OIDC en de koppeling met rechten

| Punt | Lakekeeper v0.15.3 (#389) | Polaris 1.9.1 (#163) |
|---|---|---|
| OIDC-provider in de spike | Zitadel v4.11.1 | Keycloak 26.8.2; login via Zitadel is niet getest |
| Login met client credentials | werkt in DuckDB en PyIceberg, met de gewone OAuth2-instellingen van de engine | werkt, de lezer haalt een token bij Keycloak en DuckDB werkt met dat token |
| Token met een verkeerde audience | geweigerd, HTTP 401 | niet genoemd; Polaris controleert de audience `polaris` |
| Koppeling van de gebruiker | `sub` uit het token wordt de gebruiker `oidc~<sub>` | `preferred_username` wijst naar een principal |
| Gebruiker vooraf aanmaken | niet nodig, een recht op `oidc~<sub>` kan vóór de eerste login | nodig, de principal moet vooraf in Polaris bestaan |
| Rol uit het token | geeft geen recht | Polaris activeert de rol; de principal role is ook in Polaris zelf toegekend |
| Rol alleen uit het token, zonder toekenning in de catalogus | faalt | niet getest |

### Gebruiker

Lakekeeper controleert het token tegen de issuer van Zitadel en tegen het id van het Zitadel-project als audience.
Een token zonder die audience kreeg HTTP 401 met de melding `Authentication failed`.
De log van Lakekeeper noemt de oorzaak, `Token rejected: audience is not accepted`.

De gebruiker in Lakekeeper heet `oidc~` gevolgd door de claim `sub`.
Dat bleek uit `GET /management/v1/whoami` met het token van de lezer.
Lakekeeper zoekt standaard eerst de claim `oid` en daarna `sub`, en raadt aan om `LAKEKEEPER__OPENID_SUBJECT_CLAIM` in productie zelf te zetten ([bron](https://github.com/lakekeeper/lakekeeper/blob/v0.15.3/docs/docs/configuration.md)).
Lakekeeper accepteert volgens dezelfde pagina alleen JWT-tokens.
De accounts in Zitadel staan daarom op het tokentype JWT.

Een gebruiker zonder enig recht komt niet door de eerste aanroep van een engine.
`GET /catalog/v1/config` geeft dan HTTP 404, alsof het warehouse niet bestaat.
Met `select` op één tabel werkt die aanroep wel, zonder een apart recht op het warehouse.

### Rol

De lezer had de rol `lezer` in Zitadel, en Lakekeeper had een rol `lezer` met `select` op `persons`.
De beheerder maakte de rol in Lakekeeper met `provider-id: oidc` en `source-id: lezer`, en Lakekeeper accepteerde die koppeling.
`LAKEKEEPER__OPENID_ROLES_CLAIM` wees naar de rolclaim van Zitadel, en die claim stond in het token.
De lezer kreeg toch HTTP 404 op `persons`, en DuckDB kon het warehouse niet openen.
Een ontbrekende koppeling van de rol aan de provider verklaart dat dus niet.
Nadat de beheerder de lezer via `POST /management/v1/role/{id}/members` lid had gemaakt, kreeg de lezer HTTP 200.

Er zijn twee mogelijke oorzaken, en de meting scheidt ze niet.

- De documentatie van Lakekeeper zegt dat de OpenFGA-backend rollen uit het token niet gebruikt: "The default OpenFGA implementation does not use token roles." ([bron](https://github.com/lakekeeper/lakekeeper/blob/v0.15.3/docs/docs/configuration.md), rij `LAKEKEEPER__OPENID_ROLES_CLAIM`).
- De rolclaim van Zitadel is een object met de rolnaam als sleutel, zoals `{"lezer": {"<organisatie-id>": "zitadel.zitadel"}}`.
  Lakekeeper verwacht volgens dezelfde rij een tekst of een lijst van teksten.
  Zitadel maakt de claim in `setUserInfoRoleClaims` ([bron](https://github.com/zitadel/zitadel/blob/v4.11.1/internal/api/oidc/userinfo.go)).

Een andere vorm van de claim lost het volgens de documentatie dus niet op zolang OpenFGA de backend is.

Het gevolg voor het beheer is dat een rol op twee plekken staat.
Zitadel kent de rol toe voor de apps, en Lakekeeper houdt een eigen lijst van leden bij.
Het platform heeft een eigen synchronisatie van Zitadel naar Lakekeeper nodig om die lijsten gelijk te houden.
Die synchronisatie bestaat nog niet.
Zonder synchronisatie houdt een gebruiker zijn leesrecht in Lakekeeper als een beheerder de rol alleen in Zitadel intrekt.
Dat laatste volgt uit de opzet en is niet apart getest.

Cedar is het alternatief binnen Lakekeeper.
Cedar gebruikt rollen uit het token wel en heeft geen extra dienst nodig, volgens de [documentatie](https://github.com/lakekeeper/lakekeeper/blob/v0.15.3/docs/docs/authorization-cedar.md).
Cedar hoort bij Lakekeeper Plus en vraagt een licentie.
Ook voor Cedar moet de claim een tekst of een lijst zijn, dus Zitadel moet de rollen dan in een andere vorm in het token zetten.
Cedar is in deze spike niet getest.

## Vraag 2: lezen op één tabel en weigeringen

De uitkomsten hieronder waren gelijk in beide runs, vóór en na de herstart.

| Actie van de lezer | Lakekeeper v0.15.3 (#389) | Polaris 1.9.1 (#163) |
|---|---|---|
| `persons` lezen in DuckDB | werkt, 4 rijen en som 40 | werkt, 4 rijen en som 40 |
| `persons` lezen in PyIceberg | werkt, 4 rijen en som 40 | niet getest als lezer |
| Tabellen in de namespace opvragen | ziet alleen `persons`; de schrijver ziet `persons` en `salaries` | niet genoemd |
| `salaries` lezen in DuckDB | geweigerd, HTTP 404 (1) | geweigerd, HTTP 403 |
| `salaries` lezen in PyIceberg | geweigerd, HTTP 404 (1) | niet getest als lezer |
| INSERT in `persons` in DuckDB | geweigerd bij de commit, HTTP 403 (2), met 2 losse objecten | geweigerd bij de commit, HTTP 403, met 2 losse objecten |
| INSERT in `persons` in PyIceberg | geweigerd bij de commit, HTTP 403 (2), met 3 losse objecten | niet getest als lezer |
| DELETE op `persons` in DuckDB | geweigerd bij de commit, HTTP 403 (2), met 2 losse objecten | niet getest als lezer |
| CREATE TABLE in `spike` in DuckDB | geweigerd, HTTP 403 (3) | niet getest als lezer |
| DROP TABLE `persons` in DuckDB | geweigerd, HTTP 403 (4) | niet getest als lezer |
| Nodige rechten voor de lezer | één, `select` op de tabel, via een rol met de lezer als lid | twee grants, `TABLE_READ_DATA` op de tabel en `NAMESPACE_READ_PROPERTIES` op de namespace |

Andere schrijfacties, zoals UPDATE, MERGE, ALTER TABLE en het hernoemen van een tabel, zijn als lezer niet getest.
De controle bij DROP TABLE is een leesactie van de schrijver, want een echte DROP zou de tabel verwijderen.

De beslissende meldingen, ingekort en met `<warehouse-id>` in plaats van het id:

1. De directe aanroep geeft HTTP 404: `{"error":{"message":"Error getting tabular from catalog","type":"NoSuchTableException","code":404,...}}`.
   DuckDB meldt `Catalog Error: Table with name salaries does not exist!`.
   PyIceberg meldt `NoSuchTableError: NoSuchTableException: Error getting tabular from catalog`.
   Het auditlog zegt `"decision":"denied","failure_reason":"cannot_see_resource"`.
2. De directe aanroep en beide engines geven HTTP 403 van het type `TableActionForbidden`: ``Table action `can_commit` forbidden on table 'spike.persons' in warehouse `<warehouse-id>` ``.
   DuckDB zet daar `returned a non-200 status code (Forbidden_403)` voor.
   Het auditlog zegt `"decision":"denied","failure_reason":"action_forbidden"`.
3. De directe aanroep en DuckDB geven HTTP 403: ``Namespace action `can_create_table` forbidden on namespace with name 'spike' in warehouse `<warehouse-id>` ``.
   Het auditlog zegt ook hier `"failure_reason":"action_forbidden"`.
4. De directe aanroep geeft HTTP 403: ``Table action `can_drop` forbidden on table 'spike.persons' in warehouse `<warehouse-id>` ``.
   DuckDB geeft ook `Forbidden_403` en noemt `can_drop`, en de log kapt de rest van die melding af.
   Het auditlog zegt ook hier `"failure_reason":"action_forbidden"`.

### Waarom 404 hier een weigering is

Lakekeeper geeft voor een tabel zonder leesrecht hetzelfde antwoord als voor een tabel die niet bestaat.
De lezer kan uit de catalogus zo ook niet afleiden dat `salaries` bestaat.
De tekst van de engine alleen bewijst de weigering daarom niet.
Twee andere waarnemingen bewijzen die wel.

- De schrijver kreeg op dezelfde URL HTTP 200, dus de tabel bestaat.
- Het auditlog van Lakekeeper meldt `cannot_see_resource`, en bij een tabel die echt ontbreekt meldt het `resource_not_found`.

Voor het beheer betekent dit dat een melding "tabel bestaat niet" van een gebruiker ook een ontbrekend recht kan zijn.
Het auditlog geeft dan het antwoord, en het noemt de gebruiker als `oidc~<sub>` zonder naam.

## Vraag 3: rechten na een herstart

| Punt | Lakekeeper v0.15.3 (#389) | Polaris 1.9.1 (#163) |
|---|---|---|
| Wat is herstart | OpenFGA en daarna Lakekeeper | Polaris |
| Rechten na de herstart | `select` van de rol en het eigenaarschap van de schrijver zijn er nog | beide grants zijn er nog |
| Lezen als lezer na de herstart | werkt in DuckDB en PyIceberg, 4 rijen en som 40 | niet genoemd; de herstartcontrole las de tabel met een root-token |
| Weigeringen na de herstart | alle zeven gelijk aan die van vóór de herstart | niet genoemd |
| Schrijven als schrijver na de herstart | werkt, `salaries` gaat van 1 naar 2 rijen | niet genoemd |
| Waar de rechten staan | in de PostgreSQL-database van OpenFGA | in de PostgreSQL-database van Polaris |

De lezer las na de herstart via zijn rol, dus het lidmaatschap van de rol bleef ook bewaard.
De herstart gebruikte nieuwe client secrets en nieuwe tokens.
PostgreSQL en Zitadel bleven draaien.

## Vraag 4: geheugen en beheer

### Geheugen

De waarden komen uit `docker stats --no-stream`, in MiB.
Elke kolom is één meting in rust, vlak na het einde van de toetsen.
De tabel toont daarom geen piekgebruik.
De sommen zijn met een script uit de logs berekend.

| Container | Run 1, na het laden | Run 1, na de herstart | Run 2, na het laden | Run 2, na de herstart |
|---|---|---|---|---|
| Lakekeeper | 50,70 | 46,36 | 50,41 | 48,17 |
| OpenFGA | 59,45 | 47,95 | 50,44 | 48,84 |
| **Lakekeeper en OpenFGA samen** | **110,15** | **94,31** | **100,85** | **97,01** |
| `db`, PostgreSQL voor catalogus en rechten | 138,10 | 136,80 | 141,40 | 138,00 |
| **Samen met `db`** | **248,25** | **231,11** | **242,25** | **235,01** |
| Zitadel, zonder zijn eigen database | 88,66 | 90,24 | 81,48 | 89,44 |

| Punt | Lakekeeper v0.15.3 (#389) | Polaris 1.9.1 (#163) |
|---|---|---|
| Catalogus met rechten, na een herstart en een korte controle | 94 tot 97 MiB in twee metingen, Lakekeeper en OpenFGA samen | 674 tot 714 MiB in zes metingen |
| Catalogus met rechten, na het laden | 101 tot 110 MiB in twee metingen | niet gemeten |
| Database | 137 tot 141 MiB, één server voor catalogus en rechten | niet genoemd |
| OIDC-provider | Zitadel, 81 tot 90 MiB in vier metingen | Keycloak in `start-dev`, 975 tot 1028 MiB in zes metingen |

Alleen de metingen na de herstart vielen onder vergelijkbare omstandigheden, want ook Polaris is na een herstart en een korte controle gemeten.
Polaris vraagt in die stand ongeveer zeven keer zoveel geheugen als Lakekeeper en OpenFGA samen.
De container van Polaris had in #163 geen geheugenlimiet op een host met 124,9 GiB, en een JVM stemt de grootte van zijn heap af op het geheugen dat hij ziet.
Met een geheugenlimiet kan de verhouding dus anders zijn.
De controle na de herstart was bij Lakekeeper zwaarder, met lezen, zeven geweigerde acties en een INSERT.
Bij Polaris las die controle alleen de catalogi, de tabellen en de grants.
Geen van beide spikes heeft gemeten onder belasting.

Drie verschillen beperken de vergelijking verder.

- Polaris bewaart de grants in zijn eigen database, en het geheugen van die database staat niet in de notitie van #163.
- Lakekeeper en OpenFGA delen in deze spike één PostgreSQL-server, dus het deel van OpenFGA in `db` is niet apart te geven.
- De OIDC-provider verschilt, en het platform heeft Zitadel al.
  De cijfers van Zitadel en Keycloak tellen daarom niet mee in de keuze.

### Beheer

| Punt | Lakekeeper v0.15.3 (#389) | Polaris 1.9.1 (#163) |
|---|---|---|
| Draaiende diensten voor catalogus en rechten | twee, Lakekeeper en OpenFGA, naast PostgreSQL | één, Polaris, naast PostgreSQL |
| Eenmalige containers | `migrate` van Lakekeeper en `migrate` van OpenFGA | de admin-tool voor de bootstrap |
| Databases | twee, `lakekeeper` en `openfga` | één, met het schema `polaris_schema` dat vooraf moet bestaan |
| Images, volgens `docker image ls` | 229 MB voor Lakekeeper en 78,9 MB voor OpenFGA | 742 MB, plus 555 MB voor de admin-tool |
| Extra secret tussen de diensten | de sleutel waarmee Lakekeeper bij OpenFGA inlogt | geen genoemd |
| Rollen bijhouden | lidmaatschap via de management-API, met een eigen synchronisatie | principal en rol staan vooraf in Polaris |
| Upgrade | niet gemeten | niet gemeten |

De rechten en de catalogus staan bij Lakekeeper in twee databases, en die horen in dezelfde back-up.
Na een herstel op verschillende momenten kunnen ze uit elkaar lopen.
Het commando `lakekeeper openfga reconcile` herstelt dan de structuur en laat rechten en lidmaatschappen ongemoeid ([bron](https://github.com/lakekeeper/lakekeeper/blob/v0.15.3/docs/docs/authorization-openfga.md)).
Een verloren database van OpenFGA betekent dus dat alle rechten opnieuw gezet moeten worden.

De losse objecten van geweigerde schrijfacties staan niet in de catalogus en blijven in de bucket staan.
De ingebouwde opruimtaak daarvoor hoort bij Lakekeeper Plus ([bron](https://github.com/lakekeeper/lakekeeper/blob/v0.15.3/docs/docs/table-maintenance.md)).

## Niet getest

- Tijdelijke sleutels via STS en remote signing.
- OVHcloud Object Storage met login en rechten; de opslag was lokaal.
- Direct lezen van de bestanden van `salaries` met de S3-sleutel van de lezer.
- Een aparte S3-sleutel per rol, met een policy op de bucket.
- Als lezer zichzelf een recht of een lidmaatschap geven via de management-API.
- Als lezer een namespace aanmaken, of schrijven naar `salaries` en die tabel verwijderen.
- Rechten op views.
- Login van een mens via de browser.
- Een upgrade van Lakekeeper of OpenFGA, en een back-up met herstel.
- Cedar met Lakekeeper Plus.
- Een rol intrekken, en hoe lang een bestaand token daarna nog werkt.
- Geheugen onder belasting.

## Advies

Houd Lakekeeper als Iceberg-catalogus voor pad D, met OpenFGA voor de rechten, en houd Polaris als terugvaloptie.
Het advies hing aan drie voorwaarden, en alle drie gelden in beide runs.

1. De lezer leest precies één tabel, in DuckDB en in PyIceberg.
2. Lakekeeper weigert elke andere geteste actie, namelijk de andere tabel lezen, INSERT, DELETE, CREATE TABLE en DROP TABLE.
3. De rechten en het lidmaatschap van de rol overleven een herstart van Lakekeeper en OpenFGA.

Daarmee vervalt het open punt uit #163.
Op de login en de weigeringen doet Lakekeeper in deze toetsen niet onder voor Polaris.

Twee nadelen wegen mee.
Het zwaarste nadeel is de dubbele registratie van rollen, want het platform moet een synchronisatie van Zitadel naar Lakekeeper bouwen en bewaken.
Die synchronisatie moet ook leden verwijderen, omdat een vergeten lidmaatschap leesrecht laat staan.
Polaris is op dit punt niet aantoonbaar beter, want #163 kende de rol ook in Polaris zelf toe en testte de rol uit het token niet alleen.
Het tweede nadeel is de extra dienst OpenFGA, met een eigen database, migratie en secret.
Die dienst gebruikte 48 tot 59 MiB, en samen met Lakekeeper blijft dat ver onder het geheugen van Polaris.
Lakekeeper heeft met OpenFGA wel meer onderdelen om te beheren dan Polaris.
Het argument van #163 over de Duitse leverancier van Lakekeeper blijft staan.

Doe bij de invoering ook het volgende.

- Geef lezers een eigen S3-sleutel die alleen leest, en beperk per rol welke prefix de sleutel opent.
  De rechten in Lakekeeper schermen de data in de bucket zelf niet af.
  Deze spike heeft zo'n sleutel per rol niet met Lakekeeper getest.
  [Spike #164](2026-12-23-toegang-opslag-ovhcloud.md) testte op OVHcloud wel een S3-gebruiker per laag met een policy op zijn prefix, met boto3, DuckDB en DuckLake.
  Die gebruikers mochten binnen hun prefix ook schrijven.
  Een policy op een prefix kan grover zijn dan een recht op één tabel.
  In deze spike staan beide tabellen in dezelfde namespace, dus de scheiding vraagt mogelijk een eigen locatie per groep lezers.
  De sleutel per rol vervangt het recht per tabel in Lakekeeper daarom niet.
- Zet rechten op rollen, zodat de synchronisatie alleen lidmaatschappen hoeft bij te houden.
- Neem de databases van Lakekeeper en OpenFGA samen op in de back-up.

Deze uitkomsten zouden het advies veranderen.

- Polaris blijkt rechten te geven op alleen de rol uit een token van Zitadel, en de synchronisatie voor Lakekeeper blijkt te duur om te bouwen of te bewaken.
  Dan is Polaris de betere keuze.
- Het platform neemt Lakekeeper Plus af.
  Dan is Cedar de eerste optie om te testen.
  OpenFGA kan dan vervallen, en de synchronisatie ook als Zitadel de rollen als lijst in het token zet.
- Een upgrade of een herstel van een back-up laat rechten verloren gaan.
- Eén van de drie voorwaarden hierboven faalt in een latere versie.

## Bestanden en secrets

| Wat | Waar |
|---|---|
| Compose en databases | `spikes/lakekeeper-authz/compose.yml` en `spikes/lakekeeper-authz/postgres/init.sql` |
| Script | `spikes/lakekeeper-authz/spike.py`, met de modules `lk_catalog.py`, `lk_checks.py`, `lk_engines.py`, `lk_http.py`, `lk_results.py` en `lk_zitadel.py` |
| Recepten | `just spike-lakekeeper-authz-run` en `just spike-lakekeeper-authz-down`, met het hulprecept `_spike-lakekeeper-authz-secret` |
| Tests | `tests/spikes/test_lakekeeper_authz.py` |

De secrets staan in `~/.config/platform/lakekeeper-authz-spike.secrets`, met mode 600.
Het recept maakt het bestand aan als het ontbreekt, en `just spike-lakekeeper-authz-down` verwijdert het.

| Sleutel | Account |
|---|---|
| `LAKEKEEPER_AUTHZ_SPIKE_PG_PASSWORD` | gebruiker `spike` van de database van Lakekeeper en OpenFGA |
| `LAKEKEEPER_AUTHZ_SPIKE_ZITADEL_PG_PASSWORD` | gebruiker `postgres` van de database van Zitadel |
| `LAKEKEEPER_AUTHZ_SPIKE_ZITADEL_DB_PASSWORD` | gebruiker `zitadel` van de database van Zitadel |
| `LAKEKEEPER_AUTHZ_SPIKE_ZITADEL_MASTERKEY` | master key van de spike-Zitadel |
| `LAKEKEEPER_AUTHZ_SPIKE_ZITADEL_ADMIN_PASSWORD` | eerste menselijke beheerder van de spike-Zitadel |
| `LAKEKEEPER_AUTHZ_SPIKE_ENCRYPTION_KEY` | sleutel waarmee Lakekeeper secrets in zijn database versleutelt |
| `LAKEKEEPER_AUTHZ_SPIKE_OPENFGA_KEY` | sleutel van Lakekeeper voor OpenFGA |
| `LAKEKEEPER_AUTHZ_SPIKE_S3_ACCESS_KEY_ID`, `LAKEKEEPER_AUTHZ_SPIKE_S3_SECRET_ACCESS_KEY` | root-gebruiker van de lokale S3-store |

De client secrets van `beheerder`, `lezer` en `schrijver` maakt Zitadel per ronde opnieuw, en ze bestaan alleen in het geheugen van de runner.
Het token van de Zitadel-beheerder `iam-admin` staat in het volume `zitadel-pat`, en dat volume verdwijnt met `just spike-lakekeeper-authz-down`.

## Reproduceren

1. Draai `just spike-lakekeeper-authz-run`.
2. Lees de regels `RESULT` en de twee blokken `STATS`.
3. Lees de regels van het auditlog aan het einde van de uitvoer, en zoek op `failure_reason`.
   Daar staat ook de regel met `audience is not accepted`, de oorzaak van de HTTP 401 bij een verkeerde audience.
4. Draai `just spike-lakekeeper-authz-down` om de containers, de volumes en het secretsbestand te verwijderen.

Elke run begint met `down -v --remove-orphans`.
