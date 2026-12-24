# Qlik-test op Cube Core (#306, #317)

Gemeten op 2026-12-24 op de Beelink met rootless Podman via `DOCKER_HOST`, verse installatie.
Issue #306 bouwde en mat de Cube-kant van de route.
Issue #317 startte de Qlik Data Gateway en las Cube uit Qlik Cloud.
Het Cube-model en de opzet van de ODS komen uit de eerdere spike ([notitie over #155](2026-12-23-cube-core-semantische-laag.md)).
De code staat in `spikes/cube-core/figures.py`, `spikes/qlik-gateway/run.py`, `spikes/qlik-gateway/cube.override.yml` en `spikes/qlik-gateway/gateway.override.yml`.
De tests staan in `tests/spikes/test_qlik_gateway.py` en de recepten in de `Justfile`.

## Samenvatting

| Vraag van #317 | Uitkomst |
|---|---|
| Leest Qlik Sense een meting via de SQL API van Cube met een laadscript? | Ja. Alle 21 onderdelen en het totaal zijn gelijk aan platinum. |
| Leest Qlik Sense een meting via de SQL API van Cube met Direct Query? | Nee, niet via de Direct Access-gateway. Qlik Cloud stopt met een fout voordat de query bij de gateway aankomt. |
| Is het aantal unieke medewerkers gelijk aan platinum? | Na het laden wel, met 186 in totaal en 36 voor BEC. Met Direct Query is er geen getal. |

Het advies staat onder "Advies voor de demo".

## Versies

| Onderdeel | Versie | Bron |
|---|---|---|
| Docker Compose | v5.8.1 | gemeten, `docker compose version` |
| Cube Core | 1.8.46 | gemeten, `/cube/package.json` in de container |
| Cube-image | `cubejs/cube:v1.8.46@sha256:aced721af8f64e0fd29184511a9fb1343d1a32bf8ecdd392cc048f205475cd3e` | gemeten |
| Postgres-image | `dhi.io/postgres:18-alpine@sha256:8bffc47fc01fbad9a7346bb6ec483363bbf1731bf21e2981e4f18630a10bac75` | gemeten |
| Qlik-omgeving | Qlik Cloud Analytics, proeftenant van 30 dagen in regio `fr` | gemeten in de tenant |
| Qlik Sense-engine | 12.3056.0 | gemeten, `EngineVersion()` in het laadscript |
| Qlik Data Gateway - Direct Access | 1.8.3 | gemeten, beheerpagina van de tenant en log van de agent |
| Agent-image | `ghcr.io/qlik-download/direct-access-agent:1.8.3@sha256:20d713ae379d0c26f3d071092993e07e54114a3139e7c06057b5cabb1a460e1a` | gemeten |
| Connector-image | `ghcr.io/qlik-download/dcaas-dg:6.72.3@sha256:c8d40b7ac8912996af2e76529b736dda3907bb4da6306e9089984f4484c1563e` | gemeten |

Qlik Cloud heeft geen eigen versienummer voor Qlik Sense, omdat Qlik de dienst doorlopend bijwerkt.
De versie van de engine is daarom het nummer dat deze meting vastlegt.

## Gekozen route

De route is Qlik Data Gateway - Direct Access als container, in het Compose-project `srdp-qlik-gateway`.
De gateway deelt het netwerk `spike` met Cube en leest de SQL API van Cube als Postgres-bron.
De reden is dat de gateway alleen uitgaand verkeer gebruikt, namelijk HTTPS en WSS naar `<tenant>.<regio>.qlikcloud.com`.
Er is geen inkomende poort nodig, dus de SQL API van Cube blijft binnen het Compose-netwerk.
De overrides in `spikes/qlik-gateway/` laten Cube en de gateway geen enkele poort publiceren.

De downloadknop van het compose-bestand staat in het beheer van de Qlik-tenant.
Het bestand staat niet in de repo, en `tests/deploy/test_pinning.py` kan het niet controleren.
Het bestand noemt de images alleen met een tag, dus `gateway.override.yml` zet beide images op digest.
Het recept leest het bestand uit `~/.config/srdp-hhs/qlik-gateway/docker-compose.qlik-data-gateway-direct-access.yml`.
Het gebruikte bestand heeft `x-version` 1.8.3 en sha256 `ae8007b0ad95cb12a2f2b4ad5d7f4ad56b2f2488c143b83a4468ed5c9da9fc44`.

De terugval is een tijdelijke poort op de SQL API van Cube.
Die poort krijgt een allowlist op de uitgaande adressen van Qlik Cloud en TLS.
Deze terugval is niet gebouwd.

Het echte bestand noemt de services `direct-access-agent-1` en `dcaas-dg-1`.
De voorbeelden op de Qlik-pagina gebruiken andere namen.
Het bestand publiceert de poorten 9027 en 5052 op alle interfaces en 5050 op loopback, en de override verwijdert deze poorten.

## Gateway onder rootless Podman met SELinux

De gateway startte niet met alleen het bestand van Qlik en de netwerk-override.
Twee aanpassingen in `gateway.override.yml` waren nodig.

- De agent stopte steeds met `open("/tmp/.dotnet")` en `EACCES`.
  Podman kopieert `/tmp/.dotnet` uit het image naar de tmpfs, en die map is van root.
  De agent draait als uid 13600 en mag er niet in schrijven.
  De optie `notmpcopyup` op de tmpfs voorkomt de kopie.
- Een nieuwe agent-container kon `configuration.properties` in het volume niet lezen.
  SELinux geeft elke container een eigen niveau, en het bestand hield het niveau van de oude container.
  Beide services krijgen daarom hetzelfde vaste niveau `s0:c306,c317`.

Met deze aanpassingen draaiden beide containers zonder herstart.
Op de Mac is de gateway niet gestart.

## Recepten

`just spike-qlik-check` start Postgres en Cube in het project `srdp-qlik-gateway`, zonder gateway.
Het recept zet de ODS op met de actuele goudrijen, wacht tot Cube gezond is, en stuurt twee query's met `psql` naar de SQL API.
Daarna vergelijkt het alle cijfers met platinum en geeft exit 1 bij één afwijking.

`just spike-qlik-open` draait eerst dezelfde controle en start dan de gateway op het netwerk van Cube.
Het recept toont daarna de containers en de laatste regels van het log van de agent, met gemaskeerde geheimen.
Zonder het bestand van Qlik stopt het met exit 1 voordat een container start.

`just spike-qlik-close` verwijdert alle containers en volumes van het project en de map `.data/qlik-gateway` met de gegevens van Cube.
Het recept sluit met de regel `qlik route: closed, 0 containers in project srdp-qlik-gateway`, of meldt welke containers blijven staan.
Beide secret-bestanden blijven bestaan.

De test `test_gateway_merged_config` voegt het bestand van Qlik samen met de overrides.
Ze eist dat elke servicenaam in de override in het samengevoegde bestand staat, dat de services alleen het netwerk `spike` gebruiken en dat alleen Postgres een poort publiceert.
Zonder het bestand van Qlik slaat de test over, dus een groene run zonder dit bestand bewijst dit niet.
Op de Beelink, met het bestand van Qlik, gaf `tests/spikes/test_qlik_gateway.py` 17 geslaagde en 0 overgeslagen tests.

## Leesaccount

Het recept maakt `~/.config/srdp-hhs/qlik-cube.secrets` met mode 600 als het bestand ontbreekt.
Het bevat de sleutels `CUBE_QLIK_SQL_USER` en `CUBE_QLIK_SQL_PASSWORD`.
Het wachtwoord is willekeurig en staat alleen in dat bestand.
Cube Core vraagt een gebruiker en een wachtwoord op de SQL API, en de Qlik-bron gebruikt dit account.

De verbinding in Qlik gebruikt deze waarden.

| Veld | Waarde |
|---|---|
| Host | `cube` |
| Poort | 15432 |
| Database | `db` |
| Gebruiker en wachtwoord | de sleutels uit het bestand hierboven |

## Metingen via psql

Dit is de letterlijke uitvoer van de eerste run van `just spike-qlik-check` (exit 0).
De regels `INFO` komen van het opzetten van de ODS.
De organisatieonderdelen vormen een boom, en elk onderdeel telt zijn onderliggende onderdelen mee.
Geen enkele meting is daarom op te tellen over alle onderdelen.
`active_employees` is een telling van verschillende medewerkers en `total_fte` is de som van de FTE.

```text
INFO Created role 'ods_writer'.
INFO Created role 'ods_reader'.
INFO Created database 'ods' (owner 'ods_writer').
INFO Role 'ods_reader' reads 'ods', role 'ods_writer' owns it.
SELECT org_unit_id, MEASURE(active_employees), MEASURE(total_fte) FROM workforce GROUP BY 1 ORDER BY 1
BDV,36,28.2
BDV-FIN,12,8.9
BDV-HRM,12,11
BDV-INF,12,8.3
BEC,36,30.7
BEC-ACC,13,9.4
BEC-BKO,13,10.9
BEC-COM,13,10.4
DH,186,143.2
ONW,35,26.8
ONW-LER,13,10
ONW-PAB,12,9.3
ONW-PED,12,7.5
TEC,40,27.5
TEC-BOU,13,8.3
TEC-ICT,14,9.8
TEC-WTB,13,9.4
ZOR,39,30
ZOR-FYS,13,10.2
ZOR-VED,13,9.7
ZOR-VPK,14,10.1
SELECT MEASURE(active_employees), MEASURE(total_fte) FROM workforce
186,143.2
```

De tweede run gaf exit 0 en een identieke tabel met dezelfde `psql`-cijfers.
Alleen de `INFO`-regels verschilden, omdat de rollen en de database al bestonden.

## Vergelijking met platinum

Dit is de tabel van `render_comparison` uit de eerste run.
De kolom Platinum komt uit `platinum.fte_per_ou`, opgebouwd uit dezelfde seed.

| Meting | Onderdeel | Platinum | Cube | Gelijk |
| --- | --- | --- | --- | --- |
| active_employees | BDV | 36 | 36 | ja |
| total_fte | BDV | 28.2000 | 28.2000 | ja |
| active_employees | BDV-FIN | 12 | 12 | ja |
| total_fte | BDV-FIN | 8.9000 | 8.9000 | ja |
| active_employees | BDV-HRM | 12 | 12 | ja |
| total_fte | BDV-HRM | 11.0000 | 11.0000 | ja |
| active_employees | BDV-INF | 12 | 12 | ja |
| total_fte | BDV-INF | 8.3000 | 8.3000 | ja |
| active_employees | BEC | 36 | 36 | ja |
| total_fte | BEC | 30.7000 | 30.7000 | ja |
| active_employees | BEC-ACC | 13 | 13 | ja |
| total_fte | BEC-ACC | 9.4000 | 9.4000 | ja |
| active_employees | BEC-BKO | 13 | 13 | ja |
| total_fte | BEC-BKO | 10.9000 | 10.9000 | ja |
| active_employees | BEC-COM | 13 | 13 | ja |
| total_fte | BEC-COM | 10.4000 | 10.4000 | ja |
| active_employees | DH | 186 | 186 | ja |
| total_fte | DH | 143.2000 | 143.2000 | ja |
| active_employees | ONW | 35 | 35 | ja |
| total_fte | ONW | 26.8000 | 26.8000 | ja |
| active_employees | ONW-LER | 13 | 13 | ja |
| total_fte | ONW-LER | 10.0000 | 10.0000 | ja |
| active_employees | ONW-PAB | 12 | 12 | ja |
| total_fte | ONW-PAB | 9.3000 | 9.3000 | ja |
| active_employees | ONW-PED | 12 | 12 | ja |
| total_fte | ONW-PED | 7.5000 | 7.5000 | ja |
| active_employees | TEC | 40 | 40 | ja |
| total_fte | TEC | 27.5000 | 27.5000 | ja |
| active_employees | TEC-BOU | 13 | 13 | ja |
| total_fte | TEC-BOU | 8.3000 | 8.3000 | ja |
| active_employees | TEC-ICT | 14 | 14 | ja |
| total_fte | TEC-ICT | 9.8000 | 9.8000 | ja |
| active_employees | TEC-WTB | 13 | 13 | ja |
| total_fte | TEC-WTB | 9.4000 | 9.4000 | ja |
| active_employees | ZOR | 39 | 39 | ja |
| total_fte | ZOR | 30.0000 | 30.0000 | ja |
| active_employees | ZOR-FYS | 13 | 13 | ja |
| total_fte | ZOR-FYS | 10.2000 | 10.2000 | ja |
| active_employees | ZOR-VED | 13 | 13 | ja |
| total_fte | ZOR-VED | 9.7000 | 9.7000 | ja |
| active_employees | ZOR-VPK | 14 | 14 | ja |
| total_fte | ZOR-VPK | 10.1000 | 10.1000 | ja |
| active_employees | total | 186 | 186 | ja |
| total_fte | total | 143.2000 | 143.2000 | ja |

Alle 44 rijen zijn gelijk.
Deze kolom Platinum rekent met de vaste peildatum van de seed, 2027-01-04.
In de demo rekent platinum met de datum van de run.
Tot en met 2027-01-04 geeft dat dezelfde cijfers.
Vanaf 2027-01-05 geeft platinum 184 medewerkers en 141,6 FTE in totaal, omdat twee contracten bij `ONW` zijn afgelopen.
Vanaf 2027-01-22 zijn dat 183 medewerkers en 141,1 FTE, door een afgelopen contract bij `ZOR-VED`.
`BEC` blijft in de hele proefperiode op 36 medewerkers en 30,7 FTE.
Geen enkele meting is op te tellen over alle onderdelen, omdat elk onderdeel zijn onderliggende onderdelen meetelt.
Een Qlik-app die over alle onderdelen optelt, krijgt een te hoog getal en moet het totaal uit Cube halen.
Binnen één bovenliggend onderdeel verschillen de metingen.
De drie onderdelen onder BEC tellen samen 9,4 + 10,9 + 10,4 = 30,7 FTE, en dat is precies de FTE van BEC.
Hun `active_employees` tellen samen 39 op, terwijl BEC er 36 heeft, omdat sommige medewerkers een contract bij twee onderdelen hebben.

## Gateway registreren

Deze stappen koppelden de gateway aan de tenant, nadat `just spike-qlik-open` klaar was.

1. Zet het adres van de tenant met `docker exec direct-access-agent-1 dotnet ConnectorAgent.dll qcs set_config --tenant_url <tenant>.<regio>.qlikcloud.com`.
2. Maak de sleutels met `docker exec direct-access-agent-1 dotnet ConnectorAgent.dll qcs generate_keys`.
3. Toon de registratie met `docker exec direct-access-agent-1 dotnet ConnectorAgent.dll qcs get_registration`.
4. Maak in het beheer van de tenant een gateway van het type Direct Access, en plak de registratie.
5. Start de agent opnieuw met `docker restart direct-access-agent-1`.
6. Maak in een gedeelde space een verbinding "PostgreSQL (via Direct Access gateway)" met de waarden onder "Leesaccount".

De tenant toonde de gateway daarna als "Connected", en de test van de verbinding gaf "Connection succeeded".
`just spike-qlik-close` wist de sleutels van de gateway, dus een nieuwe start vraagt een nieuwe registratie.

## Laadscript

Dit laadscript liep zonder fouten in 7 seconden.

```text
LIB CONNECT TO 'spike317:cube_gateway';
units:
SQL SELECT org_unit_id, MEASURE(active_employees) AS active_employees, MEASURE(total_fte) AS total_fte FROM workforce GROUP BY 1 ORDER BY 1;
totals:
SQL SELECT MEASURE(active_employees) AS all_employees, MEASURE(total_fte) AS all_fte FROM workforce;
```

Het script schreef daarna elke geladen rij met `TRACE` naar het log van de laadactie.
Dit is de letterlijke uitvoer, zonder de statusregels van Qlik aan het begin en het eind.

```text
units << QueryResult
Lines fetched: 21
totals << QueryResult
Lines fetched: 1
BDV,36,28.2
BDV-FIN,12,8.9
BDV-HRM,12,11
BDV-INF,12,8.3
BEC,36,30.7
BEC-ACC,13,9.4
BEC-BKO,13,10.9
BEC-COM,13,10.4
DH,186,143.2
ONW,35,26.8
ONW-LER,13,10
ONW-PAB,12,9.3
ONW-PED,12,7.5
TEC,40,27.5
TEC-BOU,13,8.3
TEC-ICT,14,9.8
TEC-WTB,13,9.4
ZOR,39,30
ZOR-FYS,13,10.2
ZOR-VED,13,9.7
ZOR-VPK,14,10.1
total,186,143.2
sum of BEC children,39,30.7
engine 12.3056.0
```

De 22 regels met onderdelen en totaal zijn gelijk aan de tabel onder "Metingen via psql", en dus aan platinum.
De regel `sum of BEC children` is een som die Qlik zelf over de drie onderdelen van BEC maakte.
Die som geeft 39 medewerkers, terwijl Cube en platinum er 36 geven.
Een geladen meting is dus alleen juist op het niveau waarop Cube haar heeft berekend.

### Tabellen kiezen in de wizard

De wizard "Add data" toont de Cube-views `active_contracts`, `org_unit_ancestors` en `workforce` als tabellen.
Een voorbeeld van `workforce` toont losse rijen met 1 in de kolom `active_employees` en de FTE van het hele onderdeel op elke rij.
Dat past bij een query zonder `MEASURE()` en zonder `GROUP BY`, maar de query van de wizard zelf is niet vastgelegd.

Dezelfde kolommen zonder `MEASURE()` gaven via `psql` 576 rijen.

| Som over de losse rijen | Uitkomst | Platinum |
|---|---|---|
| Medewerkers van BEC | 39 | 36 |
| Medewerkers van DH | 192 | 186 |
| FTE van BEC | 1197,3 | 30,7 |
| FTE van DH | 27494,4 | 143,2 |

Wie de tabel in de wizard kiest en daarna optelt, krijgt dus foute cijfers zonder een foutmelding.
Het laden van een app met het script van de wizard zelf is niet getest.

## Direct Query

De documentatie van Qlik sluit Direct Query op een verbinding via de Direct Access-gateway uit, op de pagina [Direct Query](https://help.qlik.com/en-US/cloud-services/Subsystems/Hub/Content/Sense_Hub/DirectQuery/direct-access-with-direct-query.htm).
De test bevestigt dat.

Dit script draaide in een lege app en hoort die om te zetten naar Direct Query.

```text
LIB CONNECT TO 'spike317:cube_gateway';
SECTION DIRECTQUERY;
workforce: SELECT org_unit_id, MEASURE(active_employees) AS active_employees FROM workforce GROUP BY 1;
```

Qlik stopte met deze fout.

```text
Error during Qsl Direct Query Custom SQL processing using connection 'spike317:cube_gateway' (Unable to process 1 Direct Query script statement:
1: 3: workforce: POST /getPreview could not execute SQL 'SELECT org_unit_id, MEASURE(active_employees) AS active_employees FROM workforce GROUP BY 1' - info: 'Value cannot be null. (Parameter 'value')')
```

Een script zonder `MEASURE()` op `db.public.workforce` gaf dezelfde fout.
Het log van de connector in de gateway toont op het moment van beide pogingen geen enkel verzoek.
De fout ontstaat dus in Qlik Cloud, en Cube heeft de query niet gezien.
Of Cube de query's van Direct Query aankan, is daarmee niet gemeten.

Een Postgres-verbinding zonder gateway ondersteunt Direct Query wel volgens Qlik.
Die route vraagt een poort op de SQL API van Cube die vanaf internet bereikbaar is, en is niet gebouwd of getest.

## Advies voor de demo

Het advies is om Qlik op Cube in de demo te tonen, met een laadscript via de Direct Access-gateway.
De opstelling laat zien dat Qlik een definitie uit het platform overneemt en exact het cijfer van platinum toont.
Er is geen inkomende poort nodig.

Voor deze opstelling gelden vier voorwaarden.

- Schrijf het laadscript met `MEASURE()` en een `GROUP BY` per niveau dat de app toont, en laad het totaal als aparte query.
- Tel een geladen aantal medewerkers in Qlik nooit op, en gebruik de wizard niet voor een view met metingen.
- Vertel erbij dat Qlik de cijfers van de laatste laadactie toont, en dat een nieuwe selectie geen nieuwe query naar Cube stuurt.
- Toon de app uiterlijk in de proefperiode van 30 dagen, of zet haar daarvoor over naar een tenant die blijft bestaan.

Toon Direct Query niet, want het werkt niet via de gateway.
Een poort naar internet openen voor alleen dat onderdeel is het risico niet waard.

Dit advies verandert de keuze uit [de notitie over #226](2026-12-23-trino-iceberg-cube.md) niet.
De definities kunnen in Qlik blijven zolang Qlik de enige afnemer is.
Een laadscript haalt een meting per niveau op en verliest daardoor het vrije selecteren van Qlik bij unieke aantallen.
Qlik op Cube is dus vooral een bewijs dat een tweede afnemer dezelfde definitie kan gebruiken.

## Afsluiting

De route is gesloten met `just spike-qlik-close`.
Het recept eindigde met exit 0 en deze regel.

```text
qlik route: closed, 0 containers in project srdp-qlik-gateway
```

Daarna waren er op de Beelink geen containers, volumes of netwerken van het project, en luisterde niets op de poorten 9027, 5052, 5050 en 15432.

De proefomgeving in Qlik Cloud blijft staan, omdat de maintainer Qlik op Cube in de demo wil tonen.
In de tenant staan de space `spike317` met de apps `cubetest` en `cubedirect`, de verbinding `cube_gateway` en de gateway `beelink`.
De app `cubetest` toont de geladen synthetische cijfers ook met de route dicht, zoals een controle na het sluiten liet zien.
De app heeft sinds #414 het werkblad "Medewerkers en FTE uit Cube", met twee totalen en een tabel met de 21 onderdelen.
De tabel gebruikt de geladen velden als dimensies, dus Qlik telt ze niet op.
De verbinding bevat het wachtwoord van het leesaccount, maar bereikt Cube niet zolang de route dicht is.
Opnieuw laden vraagt een open route en een nieuwe registratie van de gateway.
De proefperiode is op 2026-12-24 gestart en duurt 30 dagen.
De licentie van de tenant noemt 2027-01-23 als einddatum.
[Het draaiboek](../demo/draaiboek.md) toont het werkblad in DP-7 en beschrijft het opruimen na de demo in RS-4.

De stappen voor de container staan op de Qlik-pagina [Setting up Qlik Data Gateway - Direct Access in a container](https://help.qlik.com/en-US/cloud-services/Subsystems/Hub/Content/Sense_Hub/Gateways/direct-access-gateway-setup-container.htm).
