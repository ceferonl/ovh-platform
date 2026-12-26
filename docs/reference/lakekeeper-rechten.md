# Login en rechten in Lakekeeper

Deze pagina legt de uitkomsten vast van spike #389 over login via Zitadel en rechten per tabel in Lakekeeper.
Lakekeeper is de catalogus voor Apache Iceberg, en OpenFGA is de dienst die voor Lakekeeper de rechten bewaart en controleert.
De spike bouwde geen synchronisatie van rollen of rechten van Zitadel naar Lakekeeper.
De metingen liepen op 24 december 2026 op de demo-host, met lokale S3-opslag en synthetische data.
Twee runs van de code in `spikes/lakekeeper-authz/`, elk met een verse installatie, gaven dezelfde uitkomsten.

De versies waren Lakekeeper v0.15.3, OpenFGA v1.14.0, Zitadel v4.11.1, DuckDB 2.0.1 en PyIceberg 0.12.0.
Lakekeeper [vraagt OpenFGA v1.11 of nieuwer](https://github.com/lakekeeper/lakekeeper/blob/v0.15.3/docs/docs/authorization-openfga.md) en test zelf tegen v1.14.
De demo heeft een andere opzet, en [de probe met Garage](iceberg-probe.md) beschrijft wat daar is gemeten.

Het advies van de spike is Lakekeeper met OpenFGA te houden, met Apache Polaris als terugvaloptie.
Geef lezers daarbij naast de rechten een eigen S3-sleutel die alleen leest, en beperk per rol welke prefix de sleutel opent.
Zet de rechten op rollen, zodat een synchronisatie alleen lidmaatschappen hoeft bij te houden.
De login en de weigeringen van Lakekeeper doen in de toetsen niet onder voor die van Polaris 1.9.1 uit spike #163.
Na een herstart gebruikten Lakekeeper en OpenFGA samen 94 tot 97 MiB, en Polaris 674 tot 714 MiB zonder geheugenlimiet.
Het zwaarste nadeel is dat een rol twee keer geregistreerd staat, in Zitadel en in Lakekeeper.
Het tweede nadeel is de extra dienst OpenFGA, met een eigen database, migratie en secret.

Deze uitkomsten zouden het advies veranderen:

- Polaris geeft rechten op alleen de rol uit een Zitadel-token, en de synchronisatie voor Lakekeeper is te duur om te bouwen of te bewaken.
- Het platform neemt Lakekeeper Plus af, want dan is Cedar de eerste optie om te testen.
  OpenFGA kan dan vervallen, en de synchronisatie ook als Zitadel de rollen als lijst in het token zet.
- Een upgrade of een herstel van een back-up laat rechten verloren gaan.
- In een latere versie leest de lezer meer dan de ene tabel, slaagt een geweigerde actie of verdwijnen rechten bij een herstart.

## Login en gebruiker

DuckDB en PyIceberg loggen in met client credentials van Zitadel.
Lakekeeper controleert de issuer van het token, en het id van het Zitadel-project als audience.
Een token zonder dat project-id als audience krijgt HTTP 401 met `Authentication failed`.
De log van Lakekeeper noemt de oorzaak, `Token rejected: audience is not accepted`.
Lakekeeper accepteert volgens zijn [documentatie](https://github.com/lakekeeper/lakekeeper/blob/v0.15.3/docs/docs/configuration.md) alleen JWT-tokens.

De claim `sub` uit het token wordt de gebruiker `oidc~<sub>`.
Die gebruiker hoeft niet vooraf te bestaan, en een recht kan er al vóór de eerste login zijn.
Lakekeeper zoekt standaard eerst de claim `oid` en daarna `sub`.
Zet `LAKEKEEPER__OPENID_SUBJECT_CLAIM` daarom zelf.

Een gebruiker zonder enig recht krijgt HTTP 404 op `GET /catalog/v1/config`, de eerste aanroep van een engine.
Met `select` op één tabel werkt die aanroep, zonder apart recht op het warehouse.

## Rollen

De rol uit het Zitadel-token geeft geen recht in Lakekeeper.
Het lidmaatschap van een rol moet daarom ook in Lakekeeper staan.

In de spike had de lezer de rol `lezer` in Zitadel.
Lakekeeper had een rol `lezer` met `provider-id: oidc`, `source-id: lezer` en `select` op de tabel `persons`.
`LAKEKEEPER__OPENID_ROLES_CLAIM` wees naar de rolclaim, en die claim stond in het token.
De lezer kreeg toch HTTP 404 op `persons`.
Na `POST /management/v1/role/{id}/members` kreeg de lezer HTTP 200.

Er zijn twee mogelijke oorzaken, en de meting scheidt ze niet.

- De [documentatie](https://github.com/lakekeeper/lakekeeper/blob/v0.15.3/docs/docs/configuration.md) van Lakekeeper zegt: "The default OpenFGA implementation does not use token roles."
- De rolclaim van Zitadel is een object met de rolnaam als sleutel, en Lakekeeper verwacht een tekst of een lijst van teksten.
  Volgens de documentatie helpt een andere vorm van de claim niet zolang OpenFGA de backend is.

Een synchronisatie van Zitadel naar Lakekeeper is niet gebouwd.
Zo'n synchronisatie moet ook leden verwijderen, omdat een vergeten lidmaatschap leesrecht laat staan.

Cedar is een andere rechtenbackend van Lakekeeper, en die [gebruikt rollen uit het token wel](https://github.com/lakekeeper/lakekeeper/blob/v0.15.3/docs/docs/authorization-cedar.md).
Cedar hoort bij Lakekeeper Plus, vraagt een licentie, vraagt de claim ook als tekst of lijst en is niet getest.

## Lezen en weigeren

De lezer had alleen `select` op `spike.persons`, via de rol.
De schrijver maakte ook de tabel `spike.salaries`, en daarop had de lezer geen enkel recht.
`persons` had vier rijen met een som van 40, en bleef zo na de geweigerde acties.

| Actie van de lezer | Uitkomst | HTTP-code |
|---|---|---|
| `persons` lezen in DuckDB en PyIceberg | werkt, 4 rijen en som 40 | 200 |
| `salaries` lezen in DuckDB en PyIceberg | geweigerd, de tabel lijkt niet te bestaan | 404 |
| INSERT in `persons` in DuckDB en PyIceberg | geweigerd bij de commit, `can_commit` | 403 |
| DELETE op `persons` in DuckDB | geweigerd bij de commit, `can_commit` | 403 |
| CREATE TABLE in `spike` in DuckDB | geweigerd, `can_create_table` | 403 |
| DROP TABLE `persons` in DuckDB | geweigerd, `can_drop` | 403 |

Een 404 kan een ontbrekend recht zijn, want Lakekeeper verbergt een tabel zonder leesrecht.
DuckDB meldt dan `Catalog Error: Table with name salaries does not exist!`.
Het auditlog zegt `cannot_see_resource`, en `resource_not_found` bij een tabel die niet bestaat.
Bij een 403 zegt het auditlog `action_forbidden`.
Het auditlog noemt de gebruiker als `oidc~<sub>`, zonder naam.

Rechten in Lakekeeper schermen de catalogus af en de bestanden in de bucket niet.
In de spike had de lezer dezelfde S3-sleutel als de schrijver.
Een engine schrijft de bestanden altijd vóór de commit, en met die gedeelde sleutel lukte dat ook voor de lezer.
Lakekeeper weigerde pas daarna de commit.
De geweigerde schrijfacties lieten per ronde, vóór en na de herstart, 7 losse objecten in de bucket achter.
De ingebouwde opruimtaak voor zulke objecten [hoort bij Lakekeeper Plus](https://github.com/lakekeeper/lakekeeper/blob/v0.15.3/docs/docs/table-maintenance.md).
Een S3-beleid op een prefix kan grover zijn dan een recht op één tabel, dus een sleutel per rol vervangt dat recht niet.
In de spike staan beide tabellen in dezelfde namespace, dus de scheiding vraagt mogelijk een eigen locatie per groep lezers.

## Na een herstart

De spike herstartte OpenFGA en daarna Lakekeeper, en zette geen rechten opnieuw.
Rechten en lidmaatschappen bleven bestaan, in de PostgreSQL-database van OpenFGA.
De lezer las via de rol weer 4 rijen, en alle weigeringen waren gelijk aan die van vóór de herstart.

## Geheugen en beheer

De waarden komen uit `docker stats --no-stream`, in rust en zonder belasting, met twee metingen per moment.
Lakekeeper en OpenFGA gebruikten samen 94 tot 97 MiB na een herstart en 101 tot 110 MiB na het laden van de data.
Elke server gebruikte ten hoogste 60 MiB.
PostgreSQL voor de catalogus en de rechten gebruikte daarnaast 137 tot 141 MiB.

Neem de databases `lakekeeper` en `openfga` samen op in de back-up.
Na een herstel van back-ups van verschillende momenten kunnen de twee databases van elkaar verschillen.
Het commando [`lakekeeper openfga reconcile`](https://github.com/lakekeeper/lakekeeper/blob/v0.15.3/docs/docs/authorization-openfga.md) herstelt dan alleen de structuur, en geen rechten of lidmaatschappen.
Controleer de rechten en lidmaatschappen daarom zelf na een herstel.
Een lidmaatschap dat na de back-up is verwijderd, kan door het herstel terugkomen, en dat gevolg is niet getest.
Een verloren database van OpenFGA betekent dat alle rechten en lidmaatschappen opnieuw gezet moeten worden.

## Niet getest

- Tijdelijke sleutels via STS en remote signing, samen met login en rechten. [Toegang tot S3](ovhcloud-s3-toegang.md) meet beide zonder die rechten.
- OVHcloud Object Storage met login en rechten.
- Direct lezen van de bestanden van een tabel zonder leesrecht, met de S3-sleutel van de lezer.
- Een S3-sleutel per rol die met een policy alleen een deel van de bucket opent, samen met Lakekeeper.
- Als lezer zichzelf lid maken van een rol via de management-API.
- Als lezer schrijven naar een tabel zonder leesrecht, of die tabel verwijderen.
- UPDATE, MERGE, ALTER TABLE en het hernoemen van een tabel als lezer.
- Rechten op views.
- Login van een mens via de browser.
- Een upgrade van Lakekeeper of OpenFGA, en een back-up met herstel.
- Cedar met Lakekeeper Plus.
- Een rol intrekken, en hoe lang een bestaand token daarna nog werkt.
- Geheugen onder belasting.
