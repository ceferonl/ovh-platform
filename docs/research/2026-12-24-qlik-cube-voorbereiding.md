# Voorbereiding van de Qlik-test op Cube Core (#306)

Gemeten op 2026-12-24 op de Beelink met rootless Podman via `DOCKER_HOST`, verse installatie.
De commando's waren tweemaal `just spike-qlik-check`, daarna `just spike-qlik-open` zonder het compose-bestand van Qlik, en `just spike-qlik-close`.
De Qlik Data Gateway is niet gestart.
Het compose-bestand van Qlik was op de Beelink niet beschikbaar, en de maintainer koos ervoor de eerste start van de gateway te verplaatsen naar #317.
Deze notitie legt vast wat wel is gemeten en wat nog moet gebeuren.
Het Cube-model en de opzet van de ODS komen uit de eerdere spike ([notitie over #155](2026-12-23-cube-core-semantische-laag.md)).
De code staat in `spikes/cube-core/figures.py`, `spikes/qlik-gateway/run.py`, `spikes/qlik-gateway/cube.override.yml` en `spikes/qlik-gateway/gateway.override.yml`.
De tests staan in `tests/spikes/test_qlik_gateway.py` en de recepten in de `Justfile`.

## Samenvatting

De Cube-kant van de route is klaar en gemeten.
Via de SQL API van Cube geeft elke meting voor alle 21 organisatieonderdelen en het totaal dezelfde waarde als platinum.
Een tweede run gaf een identieke tabel.
De gateway-kant is niet getest.
Het recept `just spike-qlik-open` weigert zonder het bestand van Qlik, voordat het een container start.
De overige stappen staan onder "Voor #317".

## Versies

| Onderdeel | Versie | Bron |
|---|---|---|
| Docker Compose | v5.8.1 | gemeten, `docker compose version` |
| Cube Core | 1.8.46 | gemeten, `/cube/package.json` in de container |
| Cube-image | `cubejs/cube:v1.8.46@sha256:aced721af8f64e0fd29184511a9fb1343d1a32bf8ecdd392cc048f205475cd3e` | gemeten |
| Postgres-image | `dhi.io/postgres:18-alpine@sha256:8bffc47fc01fbad9a7346bb6ec483363bbf1731bf21e2981e4f18630a10bac75` | gemeten |
| Images van de Qlik Data Gateway | niet getest | het compose-bestand ontbrak |
| Versie van de Qlik Data Gateway | niet getest | het compose-bestand ontbrak |

## Gekozen route

De route is Qlik Data Gateway - Direct Access als container, in het Compose-project `srdp-qlik-gateway`.
De gateway deelt het netwerk `spike` met Cube en leest de SQL API van Cube als Postgres-bron.
De reden is dat de gateway alleen uitgaand verkeer gebruikt, namelijk HTTPS en WSS naar `<tenant>.<regio>.qlikcloud.com`.
Er is geen inkomende poort nodig, dus de SQL API van Cube blijft binnen het Compose-netwerk.
De overrides in `spikes/qlik-gateway/` laten Cube en de gateway geen enkele poort publiceren.

Het compose-bestand van de gateway komt alleen uit de Qlik-tenant.
Het bestand staat niet in de repo en heeft geen digest, dus de images zijn niet vastgepind.
Dat past niet bij de regel dat elke image op digest staat, en `tests/deploy/test_pinning.py` kan dit bestand niet controleren.
Het recept leest het bestand uit `~/.config/srdp-hhs/qlik-gateway/docker-compose.qlik-data-gateway-direct-access.yml`.

De terugval is een tijdelijke poort op de SQL API van Cube.
Die poort krijgt een allowlist op de uitgaande adressen van Qlik Cloud en TLS.
Deze terugval is niet gebouwd.

De servicenamen `direct-access-agent` en `dcaas` in `spikes/qlik-gateway/gateway.override.yml` komen uit de voorbeelden op de Qlik-pagina.
Ze zijn niet gecontroleerd tegen het echte bestand.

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
Zonder het bestand van Qlik slaat de test over, dus een groene run zonder dit bestand bewijst dit nog niet.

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
Geen enkele meting is op te tellen over alle onderdelen, omdat elk onderdeel zijn onderliggende onderdelen meetelt.
Een Qlik-app die over alle onderdelen optelt, krijgt een te hoog getal en moet het totaal uit Cube halen.
Binnen één bovenliggend onderdeel verschillen de metingen.
De drie onderdelen onder BEC tellen samen 9,4 + 10,9 + 10,4 = 30,7 FTE, en dat is precies de FTE van BEC.
Hun `active_employees` tellen samen 39 op, terwijl BEC er 36 heeft, omdat sommige medewerkers een contract bij twee onderdelen hebben.

## Voor #317

De eerste start van de gateway is verplaatst naar #317.
Dat issue heeft een comment met de stap om het bestand te downloaden.
De stappen in de sessie van #317 zijn deze.

1. Zet het bestand van Qlik op `~/.config/srdp-hhs/qlik-gateway/docker-compose.qlik-data-gateway-direct-access.yml`.
2. Controleer de servicenamen met `docker compose -f <bestand van Qlik> config --services`, en pas `spikes/qlik-gateway/gateway.override.yml` aan als ze afwijken van `direct-access-agent` en `dcaas`.
3. Draai `test_gateway_merged_config` in `tests/spikes/test_qlik_gateway.py`. De test moet slagen en mag niet overslaan.
4. Draai `just spike-qlik-open`.
5. Registreer de gateway in de tenant met de stappen van de Qlik-pagina, en maak de Postgres-verbinding met de waarden onder "Leesaccount".
6. Test de verbinding en de cijfers in Qlik, en vergelijk ze met de tabel hierboven.
7. Draai `just spike-qlik-close` en noteer de regel `qlik route: closed, 0 containers in project srdp-qlik-gateway`.

De stappen voor de container staan op de Qlik-pagina [Setting up Qlik Data Gateway - Direct Access in a container](https://help.qlik.com/en-US/cloud-services/Subsystems/Hub/Content/Sense_Hub/Gateways/direct-access-gateway-setup-container.htm).
