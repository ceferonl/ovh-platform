# Runbook voor de SRDP-compose op de Beelink

Deze pagina beschrijft hoe de demo-stack op de Beelink start, draait en stopt.
De stack draait onder rootless Podman van de gebruiker die de eigenaar-clone bezit.
De eigenaar-clone is `~/repositories/polder-stack`.
De variabele `SRDP_STACK_OWNER` overschrijft dat pad.
De Docker CLI met de Compose-plugin praat via `DOCKER_HOST` met de Podman-socket van die gebruiker.
Traefik bindt alleen op `SRDP_BIND_ADDRESS`, standaard `127.0.0.1`, op poort 80 en 443.
De Mac bereikt de stack via een SSH-tunnel.

## Hostvoorwaarden

Doe deze stappen één keer.
De Beelink draait Fedora met SELinux in de modus enforcing.
De Beelink-overrides geven elke bind-mount het label `z`, dus SELinux vraagt geen eigen stap.

1. Laat gebruikers vanaf poort 80 binden, met een bestand in `/etc/sysctl.d/`.

   ```bash
   echo 'net.ipv4.ip_unprivileged_port_start=80' | sudo tee /etc/sysctl.d/90-unprivileged-ports.conf
   sudo sysctl --system
   ```

   Rootless Podman publiceert de poorten van Traefik als de gebruiker, dus de host moet poort 80 en 443 toestaan.
2. Zet als de gebruiker de Podman-socket aan.

   ```bash
   systemctl --user enable --now podman.socket
   ```

3. Zet `DOCKER_HOST` in de shell-omgeving van de gebruiker.

   ```bash
   export DOCKER_HOST="unix://$XDG_RUNTIME_DIR/podman/podman.sock"
   ```

4. Zet de Docker CLI met de Compose-plugin, `uv`, `just` en `mkcert` in het pad van de gebruiker.
5. Log in op `dhi.io` met `just dhi-login`.
6. Maak de mkcert-CA met `mkcert -install`.
   Het commando vraagt `sudo` voor de trust store van het systeem.
7. Controleer dat poort 80 en 443 op loopback vrij zijn.

   ```bash
   ss -ltn '( sport = :80 or sport = :443 )'
   ```

   De uitvoer toont alleen de kopregel.

## De eigenaar-clone maken

Doe deze stappen één keer, als de gebruiker.
Doe ze alleen als geen sessie de stack gebruikt.
Het eenmalig overzetten van de stack die nu draait, staat in issue #84.

1. Clone de repo vanuit een bestaande checkout naar de map van de eigenaar.

   ```bash
   git clone "$(git remote get-url origin)" "${SRDP_STACK_OWNER:-$HOME/repositories/polder-stack}"
   ```

2. Verplaats `deploy/docker/.env`, `deploy/docker/certs/`, `deploy/docker/login-client.pat` en `deploy/zitadel-admin/` uit de oude checkout naar dezelfde paden in de eigenaar-clone.
   Gebruik daarvoor `mv`.
   Toon de inhoud van deze bestanden niet, want ze bevatten geheimen.
3. Werk daarna niet in de eigenaar-clone.
   Alleen de `beelink-*`-recepten wijzigen deze map.

## Starten, OIDC instellen en stoppen

Doe deze stappen als de gebruiker, in een eigen worktree met gecommitte code.
De stack draait uit de eigenaar-clone en niet uit je worktree.

1. Start de stack met `just beelink-up`.
   De stack start dan met de integratielaag.
   Start met `SRDP_STACK_PROFILE=lakehouse just beelink-up` de lakehouse zonder Kafka, Gravitee, SOAP en UC3.
   Het recept zet de commit van je worktree op de eigenaar-clone en start de stack daar.
   Het recept weigert als je worktree niet-gecommitte wijzigingen aan gevolgde bestanden heeft.
   Niet-gevolgde bestanden blokkeren de start niet.
   Het recept maakt `deploy/docker/.env` van de eigenaar aan als het ontbreekt.
   Het recept geeft de certificaten bij elke start opnieuw uit.
2. Controleer de status van de stack met `just beelink-status`.
   Het recept toont de houder, de tijden, de commit en de containers die afwijken.
   Voor de volledige lijst draai je in `deploy/docker` van de eigenaar-clone dit commando.

   ```bash
   COMPOSE_FILE="$(just --evaluate beelink_compose_files)" SRDP_DOMAIN="$(just --evaluate domain)" SRDP_LOGIN_PUBLIC_HOST="$(just --evaluate login_public_host)" docker compose ps -a
   ```

   Elke dienst moet `running` tonen.
   De eenmalige diensten `srdp-setup`, `lakekeeper-init`, `zitadel-init` en `zitadel-trusted-domain` tonen `exited` met code 0.
   Onder Podman toont `docker compose ps` geen healthstatus.
   Toon die per container met `podman inspect srdp-zitadel --format '{{.State.Health.Status}}'`.
3. Stel de OIDC-app van oauth2-proxy in met `just beelink-oidc`.
4. Stop de stack met `just beelink-down`.

De stack onthoudt `SRDP_STACK_PROFILE` niet, want de variabele geldt per commando.
Zet bij een lakehouse-stack de variabele ook voor `beelink-run`, `beelink-oidc`, `beelink-zitadel` en `beelink-lakekeeper`.
`just beelink-down` werkt voor beide standen zonder de variabele.
Een wissel van stand verwijdert geen volumes.
Zet de stack na een lakehouse-test terug met `just beelink-up`.

Een wissel van stand verandert de route van `hr` tussen CDC en dlt.
`chain_schedule` bouwt daarna Silver, Gold en de ODS opnieuw uit de andere route.
De dlt-route ziet geen DELETE en geen UPDATE die `mutatiedatum` gelijk laat.
Een verwijderde medewerker uit een eerdere lakehouse-periode kan daardoor weer in de API verschijnen.
Ook de Gold-historie en `modified_at` veranderen.
Draai na een wissel `just beelink-run hr-seed reset` en daarna `just beelink-run hr-seed init`, met de variabele van de nieuwe stand.
Deze commando's wissen de demodata.
De testset zet de data zelf terug, dus daar vervalt deze stap.

Zet `SRDP_BIND_ADDRESS` in de `.env` van de eigenaar-clone alleen als Traefik op een ander adres dan loopback moet binden.
Een ander adres dan loopback zet de stack open voor het netwerk van dat adres.

## Zitadel na een afgebroken eerste start

Zitadel kan bij de eerste start falen op `Errors.Instance.Domain.AlreadyExists`.
Dat gebeurt als een eerdere start de setup halverwege afbrak.
Deze stappen wissen de Zitadel-database met alle gebruikers, apps en sleutels.

1. Neem de lease met `just beelink-claim`.
2. Wis de database in de Postgres-container.

   ```bash
   docker exec srdp-postgres sh -c 'psql -U "${POSTGRES_USER:-postgres}" -d postgres -c "DROP DATABASE zitadel WITH (FORCE);"'
   ```

3. Verwijder de oude tokens in `deploy/docker` van de eigenaar-clone.

   ```bash
   rm -f login-client.pat ../zitadel-admin/admin.pat
   ```

4. Start de stack opnieuw met `just beelink-up`.
   De dienst `srdp-setup` maakt de database opnieuw aan.

## Pad D: CDC met Debezium

De Beelink-stack laadt standaard `docker-compose.integration.yml` en `docker-compose.hr-integration.yml` na de platform-overlay en de HR-overlay.
De eerste bevat naast Gravitee ook `srdp-kafka`, `srdp-kafka-init`, `srdp-gold-event-listener` en `srdp-kafka-connect`.
De tweede bevat `srdp-hr-source-cdc-init`.
Het bestand `docker-compose.beelink-integration.yml` geeft de bind-mounts van deze laag het label `z`.
Met `SRDP_STACK_PROFILE=lakehouse` laadt de stack deze drie bestanden niet.
Een bestaand slot `hr_cdc` houdt dan WAL vast, met een grens van 1 GB.
Volg bij een vervallen slot de sectie [Een vervallen slot](#een-vervallen-slot).
Debezium in `srdp-kafka-connect` leest de wijzigingen van `srdp-hr-source` en publiceert ze op `srdp-kafka`.
De job `chain_job` laadt de topics elke tien minuten in `bronze.hr_cdc_<tabel>` en leidt `silver.hr_cdc_<tabel>` af.
Dezelfde job bouwt daarna Silver, de koppelingen, de quarantaine, Gold, de ODS en Platinum uit die tabellen.
Er is geen aparte CDC-job meer.
De werking staat in [Integratie](../architecture/integration.md#wijzigingen-uit-een-bron).

### De demo draaien

1. Controleer dat `srdp-kafka` en `srdp-kafka-connect` gezond zijn.

   ```bash
   podman inspect srdp-kafka srdp-kafka-connect --format '{{.Name}} {{.State.Health.Status}}'
   ```

   De eenmalige diensten `srdp-kafka-init` en `srdp-hr-source-cdc-init` tonen `exited` met code 0.
2. Voeg medewerker `999001` toe, wijzig hem en verwijder hem met `just beelink-run hr-seed cdc-demo`.
3. Start de job `chain_job` in Dagster, of wacht op de volgende tick van `chain_schedule`.
4. Toon de drie events in `bronze.hr_cdc_employee` met `_cdc_op` `c`, `u` en `d`.
   Toon de medewerker in `silver.hr_cdc_employee` met `is_deleted = true`.

### Een wijziging en een verwijdering tot in de API

Medewerker `100050` heeft één actief contract en komt in geen ander seed-commando voor.

1. Wijzig de achternaam met `just beelink-run hr-seed cdc-update`.
   Het commando zet de achternaam op `Verbeek` en laat `mutatiedatum` staan.
2. Wacht 60 seconden, zodat Debezium de wijziging in de CDC-topics zet.
   Start dan de job `chain_job`, of wacht op de volgende tick van `chain_schedule`.
3. Controleer dat `bronze.hr_cdc_employee` een rij met `_cdc_op` `u` voor medewerker `100050` heeft.
   Controleer dat Gold en `GET /persons/{id}` de achternaam `Verbeek` tonen.
   Ontbreekt de `u`-rij, wacht dan 30 seconden en start de job opnieuw.
4. Verwijder de medewerker met `just beelink-run hr-seed cdc-delete`.
   Het commando laat contract `100050-1` in de bron staan.
5. Wacht weer 60 seconden en start de job `chain_job`.
6. Controleer dat `bronze.hr_cdc_employee` een rij met `_cdc_op` `d` voor medewerker `100050` heeft.
   Controleer dat Gold geen actuele rij voor de medewerker heeft.
   Controleer dat `GET /persons/{id}` een 404 geeft met `application/problem+json`.
   Controleer dat `quarantine.hr_employment` contract `100050-1` bevat met de regel `person_deleted`.

Een seed-commando geeft een `SourceStateError` als medewerker `100050` niet in de verwachte staat is.
Draai dan eerst `just beelink-run hr-seed reset` en daarna `just beelink-run hr-seed init`.

### Een vervallen slot

`srdp-hr-source` laat een slot vervallen dat meer dan 1 GB WAL vasthoudt.
De connector faalt dan, en de healthcheck van `srdp-kafka-connect` wordt `unhealthy`.

1. Neem de lease met `just beelink-claim`.
2. Verwijder het slot met `just beelink-run hr-cdc-drop-slot`.
3. Start de stack opnieuw met `just beelink-up`.
   De connector heeft `snapshot.mode=when_needed`, dus Debezium maakt een nieuw slot en een nieuwe snapshot.
   Een rij die tijdens de storing verdween, krijgt geen `d`-event en blijft in Silver en in Gold actueel.
   Een `seed reset` haalt haar niet weg, omdat de topics het oude INSERT zonder DELETE bewaren.
   Voeg de sleutel in de bron opnieuw toe en verwijder haar weer, of maak de topics opnieuw aan.
4. Geef de lease vrij met `just beelink-release`.

### Terugdraaien naar een commit zonder logische replicatie

Postgres start niet met een logisch slot en een `wal_level` lager dan `logical`.
Haal het slot daarom weg voordat je een commit zonder `wal_level=logical` uitrolt.

1. Neem de lease met `just beelink-claim`.
2. Rol de huidige commit uit zonder de integratielaag met `SRDP_STACK_PROFILE=lakehouse just beelink-up`.
   Het recept verwijdert `srdp-kafka-connect`, zodat het slot niet meer actief is.
   `wal_level=logical` blijft staan, want het staat in `docker-compose.hr.yml`.
3. Verwijder het slot met `SRDP_STACK_PROFILE=lakehouse just beelink-run hr-cdc-drop-slot`.
4. Zet je worktree op de oude commit.
5. Rol de oude commit uit met `just beelink-up`.
6. Geef de lease vrij met `just beelink-release`.

### Terug naar de oude namen

Deze stappen gelden voor elk pad.
Een uitrol van een commit van vóór de namen zonder `hr_` brengt `hr_chain_schedule` terug.
Die schedule staat nog uit als je hem vóór de uitrol van de nieuwe namen uitzette.
Dagster bewaart die stand ongeveer 12 uur na die uitrol.
Daarna verwijdert Dagster de stand, en staat de schedule weer standaard aan.
De sensoren `hr_gold_event_sensor`, `hr_openlineage_sensor` en `hr_openmetadata_sensor` gaan verder waar ze stopten, en verwerken de runs onder de nieuwe namen opnieuw.
De goudevents van die runs verschijnen daardoor nog een keer op `srdp.gold.materialized`.
UC3 levert niet dubbel, want zijn route slaat een verwerkte `ce_id` over.

1. Zet je worktree op de oude commit.
2. Rol de commit uit met `just beelink-up`.
3. Zet de schedule weer aan met `just beelink-run uc3-schedule on`.
4. Geef de lease vrij met `just beelink-release`.

## Monitoring van het platform

`docker-compose.beelink.yml` zet het profiel `monitoring` aan met `profiles: !reset []`.
Het profiel bevat `srdp-prometheus`, `srdp-loki`, `srdp-alloy`, `srdp-grafana`, `srdp-node-exporter`, `srdp-postgres-exporter` en `srdp-socket-proxy`.
Geen van deze containers publiceert een poort.
De geheugenlimieten zijn 384m voor Prometheus, 256m voor Loki, 128m voor Alloy, 384m voor Grafana en 64m voor node-exporter, postgres-exporter en socket-proxy.
Prometheus bewaart de metrics 7 dagen, met een bovengrens van 2GB.
Loki bewaart de logs 168 uur.
Grafana draait op `https://<domein>/grafana/` achter de SRDP-login.
Grafana is alleen een kijker en weigert zijn eigen logins.

Grafana heeft drie dashboards.

| Dashboard | Inhoud |
|---|---|
| `Pad D: API gateway` (`api-gateway`) | aanroepen, responstijd en fouten van de gateway en de panels van UC3 |
| `srdp-platform` | het platform en de host |
| `srdp-logs` | de logs per container |

Prometheus heeft deze jobs.

| Job | Bron |
|---|---|
| `traefik` | het entrypoint `metrics` van Traefik op poort 8082 |
| `postgres` | postgres-exporter, met de Postgres-rol `monitoring` in `pg_monitor` |
| `zitadel` | Zitadel over TLS met de mkcert-CA, uit een bestand dat `just docker-tls` schrijft |
| `node` | node-exporter |
| `prometheus` | Prometheus zelf |
| `gravitee-gateway` en `uc3-camel` | `config/prometheus/scrape.d/integration.yml` |

De rol `monitoring` gebruikt de secret `srdp-postgres-monitoring` met de sleutel `password`.
De `.env`-naam is `POSTGRES_MONITORING_PASSWORD`.
`just beelink-up` draait `just docker-secrets`, en dat vult een ontbrekende waarde in een bestaande `deploy/docker/.env` aan.
Een losse `docker compose`-opdracht met een `.env` zonder `POSTGRES_MONITORING_PASSWORD` of `GRAFANA_ADMIN_PASSWORD` stopt al bij de interpolatie, ook zonder het profiel `monitoring`.
Rol de stack dan eerst uit met `just beelink-up`.
`GRAFANA_ADMIN_PASSWORD` staat in het blok "Monitoring profile" van `.env.example`.

Alloy leest de logs met `loki.source.docker`, gefilterd op `com.docker.compose.project=srdp`.
Het leest ook gestopte containers, zoals de init-containers.
Alloy vervangt `code`, `state` en de waarde van `password=` door `<redacted>` voordat een regel naar Loki gaat.
`docker logs` toont de regel nog volledig.
Alloy heeft geen containersocket en leest de logs via `tcp://socket-proxy:2375`.
De Beelink-override koppelt de rootless Podman-socket alleen aan `socket-proxy`.
De proxy draait met `user: "65532:0"`, en groep 0 is de groep van de eigenaar van de socket.
Node-exporter en `socket-proxy` hebben `label=disable`.
De Podman-socket en de host-root `/` van node-exporter zijn zonder `z` gekoppeld.

De proxy laat alleen `GET` door op deze paden:

- `/_ping`
- `/networks`
- `/containers/json`
- `/containers/{id}/json`
- `/containers/{id}/logs`

Voor elk pad mag een versie staan, zoals `/v1.44`.
`{id}` is de volledige container-ID van 64 tekens, dus een verzoek met een containernaam krijgt 403.
Elk ander verzoek krijgt 403, zie `config/haproxy/socket-proxy.cfg`.
De proxy logt alleen weigeringen en ongeldige verzoeken.
Een geweigerd verzoek op `/_ping` zonder versie logt de proxy nooit, ook niet bij `HEAD`.

De proxy vraagt geen login, en de `inspect`-gegevens van een container tonen zijn omgevingsvariabelen met secrets.
Sinds #459 zit de proxy daarom alleen op het interne netwerk `srdp-socket`, en Alloy is de enige andere container daarop.
Alloy zit ook op `srdp-monitoring` om Loki te bereiken.
De andere containers op `srdp-monitoring` bereiken de proxy niet.
Starten, stoppen, verwijderen en volumes koppelen kan niet meer via de proxy.

In de basis-Compose draait `socket-proxy` ook als `65532:0`.
Bij rootful Docker met een `docker`-groep heeft die gebruiker geen toegang tot de socket.
Zet dan in een eigen override `user` van `socket-proxy` op `65532:<gid van die groep>`.
Rootful Docker en Docker Desktop zijn niet getest.

Kan de proxy de socket niet openen, dan geeft een toegestaan pad een 503.
De proxy logt die 503 niet en de container blijft `Up`.
`docker logs srdp-alloy` toont de fout.

1. Controleer dat de zeven containers draaien.

   ```bash
   podman ps --filter name=srdp-prometheus --filter name=srdp-loki --filter name=srdp-alloy --filter name=srdp-grafana --filter name=srdp-node-exporter --filter name=srdp-postgres-exporter --filter name=srdp-socket-proxy --format '{{.Names}} {{.Status}}'
   ```

2. Open `https://<domein>/grafana/` in de browser en controleer dat `srdp-platform` en `srdp-logs` data tonen.

### Meting van de socket-proxy

De meting is van 2026-12-24, op de Beelink met Podman 5.8.4.
De stack ging van commit `7abfee0` naar commit `15db1d1`.
Een eerdere uitrol op dezelfde dag ging van `293a6e8`, zonder socket-proxy, naar `7abfee0`.
Beide uitrollen waren een upgrade van een draaiende stack.
`srdp-alloy` draaide als gebruiker 473, met `config.alloy` als enige mount.
`srdp-socket-proxy` draaide als `65532:0`, read-only, zonder gepubliceerde poort en alleen op `srdp-monitoring`.
Beide containers hadden 0 herstarts en geen OOM.
Het geheugen komt uit `docker stats --no-stream`, bijna twee minuten na de start.

| Container | Gebruik | Limiet |
|---|---|---|
| `srdp-socket-proxy` | 21,6 MiB | 64 MiB |
| `srdp-alloy` | 66,0 MiB | 128 MiB |

Een curl-container op `srdp-monitoring` stuurde de volgende verzoeken.

| Antwoord | Verzoeken |
|---|---|
| 200 | `GET /_ping`, `GET /networks`, `GET /containers/json`, `GET /v1.44/containers/json`, `GET /_ping` met `Upgrade: tcp` |
| 403 | `POST /containers/create`, `DELETE /containers/<naam>`, `GET /secrets`, `GET /volumes`, `GET /version`, `HEAD /_ping`, `GET /libpod/containers/json`, `GET //volumes`, `GET /containers/json/../../volumes`, `GET /containers/%2e%2e/json`, `GET /containers/srdp-alloy/json` (naam in plaats van ID) |

Bij de Loki-meting draaiden 34 containers met het projectlabel `srdp`.
Het label-endpoint over 7 dagen gaf 45 namen, en geen van de 34 ontbrak.
`count_over_time` over 105 seconden, sinds de start van Alloy, gaf regels van 28 van de 34 containers.
De andere 6 schreven hun laatste regel binnen een seconde vóór of na de start van Alloy, en daarna niets.
Het gaat om deze containers:

- `srdp-gravitee-db`
- `srdp-gravitee-portal`
- `srdp-hub`
- `srdp-postgres`
- `srdp-prometheus`
- `srdp-uc3-sftp-receiver`

`count_over_time` over 139 seconden, sinds het begin van de uitrol, gaf regels van alle 34.

De proxy logde 11 regels: 10 weigeringen en 1 keer `<BADREQ>` met status 400.
De geweigerde `HEAD /_ping` staat volgens de configuratie niet in dat log.
Alloy gaf een minuut na de start één waarschuwing, `could not transfer logs`.

### Meting van het eigen netwerk

De meting is van 2026-12-25, op de Beelink met Podman 5.8.4.
De stack ging van commit `6c9bdef` naar commit `9e6e3504`.
De uitrol eindigde om 02:08:38 UTC met exitcode 0.
De oude stack had geen `srdp-socket-proxy`, niet in Compose en niet als container.
De overgang van een bestaande proxy is daarom niet gemeten.
De meting van 2026-12-24 hierboven beschrijft het oude netwerk, waarop een curl-container op `srdp-monitoring` nog antwoord kreeg.

`srdp-socket` is een intern netwerk met alleen `srdp-alloy` en `srdp-socket-proxy` als leden.
`srdp-socket-proxy` zit alleen op `srdp-socket`.
`srdp-alloy` zit op `srdp-monitoring` en `srdp-socket`.
Beide containers hadden 0 herstarts en geen OOM.

Voor de isolatiemeting deelde een curl-container de netwerk-namespace van de genoemde container.
Elk verzoek was `GET /_ping` op poort 2375 van de proxy, op naam en op IP-adres.

| Container | Op naam | Op IP-adres |
|---|---|---|
| `srdp-prometheus` | HTTP 000, exitcode 6 | HTTP 000, exitcode 28 |
| `srdp-loki` | HTTP 000, exitcode 6 | HTTP 000, exitcode 28 |
| `srdp-grafana` | HTTP 000, exitcode 6 | HTTP 000, exitcode 28 |
| `srdp-node-exporter` | HTTP 000, exitcode 6 | HTTP 000, exitcode 28 |
| `srdp-postgres-exporter` | HTTP 000, exitcode 6 | HTTP 000, exitcode 28 |
| `srdp-alloy` (controle) | HTTP 200, exitcode 0 | HTTP 200, exitcode 0 |

Exitcode 6 betekent dat de naam niet oplost, en exitcode 28 betekent een time-out.

De nulmeting is van 2026-12-25, rond 01:05 UTC, op de stack met commit `15db1d1`.
Dezelfde verzoeken gaven toen op naam HTTP 200 en exitcode 0 voor alle vijf containers en voor `srdp-alloy`.

De Loki-meting begon om 02:09:42 UTC, met 34 draaiende containers met het projectlabel `srdp`.
De kolom "Met logregels" is per container geteld met `docker logs --since <start>`.
De kolom "In Loki" is per container geteld met `count_over_time`.

| Venster | Met logregels | In Loki | Met logregels, niet in Loki |
|---|---|---|---|
| Sinds de start van elke container | 34 | 34 | 0 |
| Sinds de start van `srdp-alloy`, of sinds de start van de container als die later was | 29 | 29 | 0 |

In het tweede venster hadden deze 5 containers geen logregels:

- `srdp-gravitee-db`
- `srdp-gravitee-portal`
- `srdp-hub`
- `srdp-postgres`
- `srdp-uc3-sftp-receiver`

Een eerdere meting begon om 02:09:00 UTC, 22 seconden na de uitrol.
Toen stonden in Loki 15 van de 34 containers uit het eerste venster en 10 van de 29 uit het tweede.
Wacht daarom na een uitrol minstens 60 seconden met deze meting.

## Pad D: monitoring van de API-gateway

`docker-compose.integration.yml` breidt alleen `prometheus` uit.
De overlay voegt de netwerken `gravitee` en `uc3-metrics`, het secret van de gateway en het scrape-bestand `scrape.d/integration.yml` toe.
Het dashboard `Pad D: API gateway` staat in `docs/demo/api-gateway.md`.
`GRAFANA_ADMIN_PASSWORD` geldt alleen als Compose het volume `srdp-grafana-data` voor het eerst maakt.
Grafana negeert daarna een nieuwe waarde.
De eigen login van Grafana staat uit, dus het wachtwoord opent geen sessie.

1. Controleer dat beide containers draaien.

   ```bash
   podman ps --filter name=srdp-prometheus --filter name=srdp-grafana --format '{{.Names}} {{.Status}}'
   ```

2. Stuur verkeer naar de gateway, want zonder aanroepen blijft het dashboard leeg.
   Volg de stappen voor een 401 en een 429 in de sectie "Monitoring" van `docs/demo/api-gateway.md`.
3. Open `https://<domein>/grafana/` in de browser en controleer dat het dashboard data toont.

### Gemeten geheugen

Deze metingen komen uit de tijd dat de overlay van pad D nog een eigen Prometheus en Grafana had, met de limieten van toen.
De meting is van 2026-12-23, op de Beelink.
De stack ging van commit `e83a798` naar commit `c1eeaf4`, als upgrade van een draaiende stack.
De versies zijn Gravitee 4.14.17, Prometheus 3.17.0 en Grafana 13.4.0.
De getallen komen uit `docker stats --no-stream`, na verkeer op beide API-versies.

| Container | Voor | Na |
|---|---|---|
| `srdp-prometheus` | geen | 35,5 MiB |
| `srdp-grafana` | geen | 245,8 MiB |
| `srdp-gravitee-gateway` | 545,3 MiB | 557,3 MiB |

De monitoring kost samen ongeveer 293 MiB extra.
Dat is de som van Prometheus, Grafana en de toename van de gateway.
Grafana had bij deze meting een limiet van 256m en gebruikte daarvan 96 procent.
De cgroup van Grafana bereikte de limiet 430 keer, zonder dat de kernel Grafana stopte.

Daarom heeft Grafana nu een limiet van 384m, met `GOMEMLIMIT` op 300MiB.
Grafana slaat ook alerting, de nieuwsfeed, de preinstall van plugins en de check op plugin-updates over.
De nieuwe limiet is gemeten op 2026-12-23 in een losse testcontainer op de Beelink, met dezelfde image, provisioning en instellingen.
Na drie keer laden van het dashboard toonde `docker stats` 270,4 MiB, dat is 70 procent van 384m.
De cgroup had 257 MiB anoniem geheugen en 45 MiB bestandscache, bereikte de limiet niet en gebruikte geen swap.
Met dezelfde instellingen en een limiet van 256m was `memory.current` 252 MiB, met 37 MiB swap en 15 keer de limiet.

#### Gemeten op de stack met de limiet van 384m

De meting is van 2026-12-23, op de Beelink met Podman 5.8.4.
De stack ging van commit `eeabeed` naar commit `faa3a4c`, als upgrade van een draaiende stack met `just beelink-up 9`.
Het volume `srdp-grafana-data` bleef bestaan.
De versies zijn Gravitee 4.14.17, Prometheus 3.17.0 en Grafana 13.4.0.
De meting volgde na verkeer op beide API-versies met een 200, een 401 en een 429, en na drie keer laden van het dashboard.

| Container | Geheugen | Deel van de limiet |
|---|---|---|
| `srdp-grafana` | 291,1 MiB | 75,8 procent van 384m |
| `srdp-prometheus` | 40,2 MiB | 15,7 procent van 256m |
| `srdp-gravitee-gateway` | 560,0 MiB | geen limiet |

De getallen komen uit `docker stats --no-stream`.
De cgroup van Grafana had 277 MiB anoniem geheugen en 21 MiB bestandscache.
De piek van `memory.peak` was 353,5 MiB, dat is 92 procent van 384m.
De cgroup bereikte de limiet niet, gebruikte geen swap en `OOMKilled` was `false`.

Controleer na een update van Grafana of `docker inspect srdp-grafana --format '{{.State.OOMKilled}}'` `false` toont.

### UC3-metrics

Prometheus schraapt ook `uc3-camel`, op poort 9876 over het netwerk `uc3-metrics`.
Controleer het target met een curl-container op het netwerk `srdp-monitoring`.

```bash
docker run --rm --network srdp-monitoring docker.io/curlimages/curl@sha256:7e4453d5b75226300a567e6b7b865d8c0da503d1550bbf5cd57849d69c8d9d4c -s 'http://prometheus:9090/api/v1/targets?state=active'
```

Het target met `scrapeUrl` `http://uc3-camel:9876/observe/metrics` moet `health` `up` tonen.
De reeksen `uc3_deliveries_total`, `uc3_dead_letters_total` en `uc3_delivery_duration_seconds_count` staan er ook voor de eerste levering, met waarde 0.
Haal de reeks `uc3_deliveries_total` op met dezelfde curl-container.

```bash
docker run --rm --network srdp-monitoring docker.io/curlimages/curl@sha256:7e4453d5b75226300a567e6b7b865d8c0da503d1550bbf5cd57849d69c8d9d4c -s 'http://prometheus:9090/api/v1/query?query=uc3_deliveries_total'
```

#### Gemeten geheugen van uc3-camel

De meting is van 2026-12-23, op de Beelink met Podman, als upgrade van een draaiende stack naar commit `dcf771b`.
De getallen komen uit `docker stats --no-stream`, na een geslaagde en een mislukte levering.

| Container | Geheugen | Limiet |
|---|---|---|
| `srdp-uc3-camel` | 286,5 MiB | geen containerlimiet, de JVM draait met `-Xmx192m` |
| `srdp-prometheus` | 35,0 MiB | 256m, dat is 13,7 procent |

Het target `uc3-camel` was `up` zonder fout.

## Pad D: Kafka-events

De integratie-overlay `docker-compose.integration.yml` bevat `srdp-kafka`, `srdp-kafka-init` en `srdp-gold-event-listener`.
De sensor `gold_event_sensor` publiceert goudevents op `srdp.gold.materialized`.
De demo staat in `docs/demo/kafka-events.md`.

1. Controleer dat `srdp-kafka` gezond is.

   ```bash
   docker inspect srdp-kafka --format '{{.State.Health.Status}}'
   ```

   Controleer dat de uitvoer `healthy` is.
2. Controleer dat `srdp-gold-event-listener` draait.

   ```bash
   docker inspect srdp-gold-event-listener --format '{{.State.Status}}'
   ```

   Controleer dat de uitvoer `running` is.

3. Controleer dat de eenmalige dienst `srdp-kafka-init` met code 0 eindigde.

   ```bash
   docker inspect srdp-kafka-init --format '{{.State.ExitCode}}'
   ```

   Controleer dat de uitvoer `0` is.

## Testset voor een cloudrun

De testset van `docs/demo/testset-cloudrun.md` draait ook op de Beelink.
De Beelink gebruikt een mkcert-certificaat, dus geef het CA-bestand mee.
De set wist de demodata.
Het profiel `lakehouse` draait op beide standen van de stack.
Het profiel `integratie` vraagt een stack met de integratielaag.
De genummerde stappen hieronder zijn voor de stack met de integratielaag.
Volg voor het bewijs zonder Kafka de sectie [Testset zonder de integratielaag](#testset-zonder-de-integratielaag).

1. Zet de commit van je worktree op de stack.
   Het recept neemt ook de lease.

   ```bash
   just beelink-up
   ```

2. Draai het profiel `lakehouse`.

   ```bash
   just beelink-run testset "$(just --evaluate domain)" lakehouse compose "$(mkcert -CAROOT)/rootCA.pem"
   ```

3. Draai het profiel `integratie`.

   ```bash
   just beelink-run testset "$(just --evaluate domain)" integratie compose "$(mkcert -CAROOT)/rootCA.pem"
   ```

   Controleer dat beide runs met code 0 eindigen.

4. Geef de lease vrij met `just beelink-release`.

### Testset zonder de integratielaag

1. Zet de commit van je worktree op de stack zonder de integratielaag.
   Het recept neemt ook de lease.

   ```bash
   SRDP_STACK_PROFILE=lakehouse just beelink-up
   ```

2. Draai het profiel `lakehouse`.

   ```bash
   SRDP_STACK_PROFILE=lakehouse just beelink-run testset "$(just --evaluate domain)" lakehouse compose "$(mkcert -CAROOT)/rootCA.pem"
   ```

   Controleer dat de run met code 0 eindigt.

3. Sla het profiel `integratie` over.
4. Zet de stack terug met de integratielaag.

   ```bash
   just beelink-up
   ```

5. Geef de lease vrij met `just beelink-release`.

## De stack delen

Meerdere sessies delen één stack.
Een lease in `$XDG_RUNTIME_DIR/srdp-stack/lease.json` bepaalt wie de stack mag wijzigen.
De houder van de lease is het pad van een worktree.
De lease duurt 60 minuten vanaf elk commando van de houder.

Gebruik deze commando's.

| Commando | Wat het doet |
|---|---|
| `just beelink-up` | Neemt of verlengt de lease en zet de commit van je worktree op de stack. |
| `just beelink-up <minuten> --env KEY=VALUE --compose-file <naam>` | Start de stack met andere instellingen, zie [Extra opties van `beelink-up`](#extra-opties-van-beelink-up). Geef eerst het aantal minuten. |
| `just beelink-run <recept> [args]` | Draait een recept bij de eigenaar. Alleen de recepten in `ALLOWED_RECIPES` van `scripts/beelink_stack.py` mogen draaien. `platform-up`, `platform-down` en `demo-accounts` staan daar niet in. |
| `just beelink-zitadel [secrets-map]` | Zet de Zitadel-instellingen van het platform bij de eigenaar, zoals `demo-accounts` dat doet. |
| `just beelink-lakekeeper` | Maakt de accounts van Lakekeeper bij de eigenaar, zie [De stack op Iceberg draaien](#de-stack-op-iceberg-draaien). |
| `just beelink-claim [minuten]` | Houdt de lease langer vast. De standaard is 60 minuten en het maximum is 480. |
| `just beelink-release` | Geeft de lease terug. |

Een normale live test ziet er zo uit.

```bash
just beelink-up
just beelink-run hr-seed reset
just beelink-run check-orchestration
just beelink-release
```

Als een ander de lease houdt, stopt het commando met exitcode 75.
Het commando stopt ook met exitcode 75 als een commando van een andere worktree het slot langer dan 30 seconden vasthoudt.
Rond dan eerst ander werk af en probeer het opnieuw met `just beelink-up 9`.
Het getal is het aantal minuten dat het recept wacht, met een nieuwe poging elke 15 seconden.
Exitcode 1 betekent bij `beelink-claim`, `beelink-release` en `beelink-status` dat het recept de actie weigert.
`beelink-up`, `beelink-run`, `beelink-oidc`, `beelink-zitadel`, `beelink-lakekeeper` en `beelink-down` weigeren ook met exitcode 1.
Als ze niet weigeren, geven ze de exitcode van het recept bij de eigenaar door.
Een andere exitcode dan 0 kan dus ook betekenen dat dat recept faalde.
Exitcode 2 betekent een fout in het gebruik.

### Extra opties van `beelink-up`

`--env` en `--compose-file` veranderen de stack tot de volgende `just beelink-up`.
De `.env` van de eigenaar blijft daarbij gelijk.
Je mag `--env` vaker geven.

| Optie | Toegestane waarden |
|---|---|
| `--env LAKE_FORMAT=` | `ducklake` of `iceberg` |
| `--env COMPOSE_PROFILES=` | namen van profielen met een komma ertussen, zoals `iceberg,s3` |
| `--env LAKEKEEPER_AUTHZ_BACKEND=` | `openfga` of `allowall` |
| `--env SETUP_GARAGE_ENABLED=` | `true` of `false` |
| `--compose-file` | `docker-compose.lake-compare.yml`, als de commit van je worktree dat bestand bevat |

`COMPOSE_PROFILES` vervangt de waarde uit de `.env` van de eigenaar.
Noem daarom ook elk profiel dat al aanstaat.
Elke andere sleutel, waarde of naam geeft exitcode 2.

De lease bewaart de opties, en `just beelink-status` toont ze op de regel `extras`.
`beelink-run`, `beelink-oidc`, `beelink-zitadel`, `beelink-lakekeeper` en `beelink-down` gebruiken ze ook.
Een `just beelink-up` zonder opties wist ze, ook als een andere sessie dat doet.
Dezelfde variabelen in je eigen shell hebben geen effect, en `SRDP_EXTRA_COMPOSE_FILE` ook niet.
Bevat de lease een onbekende optie, dan negeert het script de opties met een waarschuwing.
`beelink-status`, `beelink-claim` en `beelink-release` werken dan nog, en `beelink-run` weigert tot de volgende geslaagde `just beelink-up`.

Compose laat de containers van een uitgezet profiel staan, ook met `--remove-orphans`.
`beelink-up` en `beelink-down` verwijderen daarom zelf de containers van `iceberg` en `s3` als hun profiel uitstaat.
De volumes blijven staan.
Een branch zonder deze opties start de standaard-stack ook, maar ruimt deze containers niet op.
Zet de stack daarom zelf terug voordat je de lease vrijgeeft.

### Runs zonder proces na een uitrol

`just beelink-up` maakt elke container opnieuw aan.
Een Dagster-run die tijdens de uitrol liep, verliest zo zijn proces, want dat proces draait in de container van de code-server.
Na een geslaagde start draait `beelink-up` daarom het private recept `_beelink-fail-orphaned-runs`.
Dat recept zet een run met status `STARTED` op `FAILURE` als de container van zijn code-server na de start van de run is gestart.
Een run die na de nieuwe container startte, blijft lopen.
Een run zonder starttijd of zonder bekende container blijft ook staan.
De volgende `just beelink-run platform-demo` wacht in stap 0 daardoor niet op een run zonder proces.
Het recept draait `scripts/orphaned_runs.py` in de container `dagster-daemon` (#215).

`just beelink-status` leest de lease zonder er een te nemen.
Elke sessie mag dat altijd doen.

De recepten `platform-up` en `platform-down` weigeren zolang de map van de eigenaar bestaat.
Gebruik op de Beelink altijd de `beelink-*`-recepten.

Een maintainer of een agent kan een vastgelopen lease wissen.
Controleer eerst dat de sessie van de houder niet meer draait.
Verwijder daarna `$XDG_RUNTIME_DIR/srdp-stack/lease.json`.

### Het demoscript

Het demoscript doorloopt stap 0 tot en met 5 tegen de live stack.
Stap 6 draait alleen in pad D en voert `cdc-update` en `cdc-delete` uit, met een run na elk commando.
In pad D wacht het script na elk seed-commando maximaal 60 seconden op de CDC-topics.
Het draait twee keer achter elkaar.
Draai het op de Beelink zo.

```bash
just beelink-up
just beelink-run platform-demo
```

Elke run begint met `seed reset` en wist dus de demodata.
Het script pauzeert alleen `chain_schedule` tijdens de run.
Draai `just platform-demo` niet rechtstreeks op de Beelink, want dat omzeilt de lease.
Het script heeft het secretbestand `~/.config/platform/zitadel-service-accounts.secrets` nodig (#64).
`just beelink-zitadel` maakt dit bestand aan.
Het bestand moet bestaan in de thuismap van de Beelink-gebruiker die `beelink-run` draait.
De Entra-login is een handmatige test (#28).
Draai op de Mac `just platform-demo`.

## OpenMetadata aanzetten

OpenMetadata is een opt-in catalogus met het Compose-profiel `openmetadata`.
`docs/reference/srdp.md` beschrijft het profiel en de volgorde.
Wijzig de `.env` van de eigenaar-clone niet met de hand.
Doe deze stappen in een eigen worktree, met de lease.

1. Zet het profiel en de secrets in de `.env` van de eigenaar met `just beelink-run openmetadata-env`.
2. Start de stack opnieuw met `just beelink-up`.
   Wacht tot de keten minstens één keer gedraaid heeft.
3. Registreer de callback van `openmetadata.<domein>` met `just beelink-oidc`.
   Doe dit één keer, na de eerste start met het profiel.
4. Vervang het admin-wachtwoord en vul de catalogus met `just beelink-run openmetadata-setup`.
5. Zet de sensor aan met `just beelink-run openmetadata-env sensor=on`.
6. Start de stack opnieuw met `just beelink-up`.
7. Controleer de catalogus en de lineage met `just beelink-run check-openmetadata`.

Met het profiel toont `docker compose ps -a` vier diensten extra.
De eenmalige dienst `openmetadata-migrate` toont `exited` met code 0.
De diensten `openmetadata-db`, `openmetadata-search` en `openmetadata` tonen `running`.

Open `https://openmetadata.<domein>/` en log in bij Zitadel.
Log daarna in bij OpenMetadata met het admin-account uit `~/.config/platform/openmetadata.secrets`.
Onder Explore staan de tabellen van `srdp_ducklake` en `hr_source`.

![Explore in OpenMetadata met de hr-tabellen in srdp_ducklake](../images/beelink-openmetadata-explore.png)

`just beelink-run openmetadata-stop` en `just beelink-run openmetadata-start` stoppen en starten alleen de dienst `openmetadata`.

Zet OpenMetadata uit in deze volgorde.

1. Haal het profiel en de sensor uit de `.env` met `just beelink-run openmetadata-env off`.
2. Stop en verwijder de vier OpenMetadata-containers met `just beelink-run openmetadata-remove`.
   De volumes met de catalogus blijven staan.
3. Start de stack opnieuw met `just beelink-up 9`, zodat `dagster-code-hr` de sensor niet meer laadt.

## De stack op Iceberg draaien

De stack draait standaard op DuckLake.
`docs/04-architecture.md` beschrijft de opzet met Lakekeeper en OpenFGA.
`docs/reference/iceberg-probe.md` toont de uitkomsten van de live run van 25 december 2026.
Beide formaten bewaren hun eigen data.
Doe deze stappen in een eigen worktree, in deze volgorde.
Geeft een stap exitcode 75, rond dan eerst ander werk af en probeer de stap opnieuw.

1. Start de stack op DuckLake met `just beelink-up 9`.
   Zitadel moet draaien voordat het de accounts van Lakekeeper kan maken.
2. Houd de lease lang genoeg vast met `just beelink-claim 240`.
   Na een verlopen lease kan een andere sessie de stack overnemen terwijl die op Iceberg draait.
3. Maak de accounts met `just beelink-lakekeeper`.
   Het recept zet ze in de `.env` van de eigenaar.
   Zonder draaiende Lakekeeper eindigt het met `Lakekeeper does not run, so nothing restarts.`
4. Toon de profielen die al aanstaan.

   ```bash
   sed -n 's/^COMPOSE_PROFILES=//p' "${SRDP_STACK_OWNER:-$HOME/repositories/polder-stack}/deploy/docker/.env"
   ```

5. Pauzeer de schedule en wacht op de laatste run, zoals in [De keten met de hand draaien](#de-keten-met-de-hand-draaien).
6. Start de stack op Iceberg.
   Zet de profielen uit stap 4 vóór `iceberg,s3`, met een komma ertussen.

   ```bash
   just beelink-up 9 --env LAKE_FORMAT=iceberg --env COMPOSE_PROFILES=iceberg,s3 --env SETUP_GARAGE_ENABLED=true
   ```

7. Controleer dat `docker logs srdp-lakekeeper-init` eindigt met `Warehouse 'lake' is ready.`
   Faalt de start, zoek de melding dan op in `docs/07-troubleshooting.md`.
8. Vul een lege bron met `just beelink-run hr-seed init-if-empty`.
   Een gevulde bron blijft gelijk.
   Bevat het lakehouse op Iceberg al data van een eerdere keer, draai dan `just beelink-run hr-seed reset` en daarna `just beelink-run hr-seed init`.
9. Wacht 60 seconden als stap 8 de bron vulde, zodat Debezium de rijen in de CDC-topics zet.
10. Draai de keten met `just beelink-run uc3-chain`.
    Ga pas verder na exitcode 0.
11. Controleer de rechten van de lezer met `just beelink-run check-lake-access refused`.
12. Blijf je op Iceberg werken, zet de schedule dan aan met `just beelink-run uc3-schedule on`.

Beide formaten delen de lokale staat van dlt in het volume `srdp-dlt-state`.
Alleen een wissel naar een leeg lakehouse is gemeten, en die laadt alles opnieuw.
In een lakehouse dat al data bevat, kan dlt wijzigingen overslaan.
Dlt houdt namelijk zijn lokale staat als die een hogere versie heeft dan de staat in het lakehouse.
Dit volgt uit de code van dlt en is niet gemeten.
Draai daarom na elke wissel naar een gevuld lakehouse `hr-seed reset` en `hr-seed init`.

De controle maakt als schrijver de tabel `access_check.orders`, probeert die als lezer te wijzigen en ruimt hem weer op.
De schrijver is het account van `srdp-dagster-code`, en de lezer is het account van `srdp-marimo`.
Exitcode 0 betekent deze uitkomst.

| Actie van de lezer | Met `refused` | Met `allowed` |
|---|---|---|
| `SELECT` | toegestaan | toegestaan |
| `INSERT` | geweigerd door de S3-sleutel | geweigerd door de S3-sleutel |
| `CREATE TABLE`, `CREATE SCHEMA` en `DROP TABLE` | geweigerd door Lakekeeper | toegestaan |

De S3-sleutel van de lezer kan alleen lezen, dus `INSERT` zegt niets over Lakekeeper.
De andere drie acties wijzigen alleen de catalogus en tonen dus de rechten in Lakekeeper.

### De keten met de hand draaien

Gebruik deze commando's op een draaiende stack, op DuckLake en op Iceberg.

1. Pauzeer `chain_schedule` met `just beelink-run uc3-schedule off`.
   Exitcode 0 betekent dat de schedule uitstaat.
   Dagster bewaart deze stand, ook na een nieuwe `just beelink-up`.
2. Wacht tot dit commando `(0 rows)` toont.

   ```bash
   docker exec srdp-postgres sh -c "psql -U \"\${POSTGRES_USER:-postgres}\" -d dagster -c \"SELECT run_id, pipeline_name, status FROM runs WHERE status NOT IN ('SUCCESS', 'FAILURE', 'CANCELED')\""
   ```

3. Start `chain_job` met `just beelink-run uc3-chain`.
   Het recept wacht maximaal 15 minuten en toont elke nieuwe status van de run.
   Aan het eind toont het `run_id=<run_id>`.
   Exitcode 0 betekent `SUCCESS`, en exitcode 1 betekent dat de run faalde of te lang duurde.
4. Zet de schedule weer aan met `just beelink-run uc3-schedule on`.

In de webinterface van Dagster staan de schakelaar van de schedule onder Automation en de runs onder Runs.

### Zonder rechtencontrole

Doe dit alleen voor een test, en alleen na de stappen 1 tot en met 11 van [De stack op Iceberg draaien](#de-stack-op-iceberg-draaien).
Lakekeeper laat tijdens deze stappen elke client alles wijzigen.
Een schema of een tabel die nu ontstaat, is onzichtbaar zodra de controle weer aanstaat.
Draai daarom geen `hr-seed reset` en geen `uc3-chain` tijdens deze stappen.
Push niet tussen de commits van stap 3 en stap 6, zodat `authorization = false` nooit op GitHub komt.

1. Houd de lease vast met `just beelink-claim 240`.
   Na een verlopen lease krijgt een andere sessie een stack zonder rechtencontrole.
2. Pauzeer de schedule en wacht op de laatste run, zoals in [De keten met de hand draaien](#de-keten-met-de-hand-draaien).
3. Zet `authorization = false` in `[setup.lakekeeper]` van `srdp.toml` en commit dat.
4. Start de stack met het commando van stap 6 van [De stack op Iceberg draaien](#de-stack-op-iceberg-draaien), en voeg `--env LAKEKEEPER_AUTHZ_BACKEND=allowall` toe.
5. Controleer de lezer met `just beelink-run check-lake-access allowed`.
6. Zet `authorization = true` terug en commit dat, ook als stap 4 of stap 5 faalt.
7. Ga terug naar DuckLake zoals in [Terug naar DuckLake](#terug-naar-ducklake), of draai stap 6 van [De stack op Iceberg draaien](#de-stack-op-iceberg-draaien) opnieuw.
   Zet na een start op Iceberg de schedule aan met `just beelink-run uc3-schedule on`.

### Terug naar DuckLake

1. Pauzeer de schedule en wacht op de laatste run, zoals in [De keten met de hand draaien](#de-keten-met-de-hand-draaien).
   Sla deze stap over als `just beelink-run` weigert, zoals na een mislukte `just beelink-up`.
   Doe de stap in dat geval direct na stap 4.
2. Start de stack zonder opties met `just beelink-up 9`.
3. Controleer dat dit commando geen uitvoer geeft.

   ```bash
   docker ps -a --format '{{.Names}}' | grep -xE 'srdp-(garage|openfga|openfga-migrate|lakekeeper|lakekeeper-migrate)'
   ```

   Staat het profiel `s3` in de `.env` van de eigenaar, dan hoort `srdp-garage` er wel te staan.
4. Herhaal stap 2 en stap 3 als de start faalt of als er nog een container van Lakekeeper of OpenFGA staat.
   Geef de lease niet vrij zolang zo'n container er staat.
5. Wis de bron en het lakehouse met `just beelink-run hr-seed reset`.
6. Vul de bron met `just beelink-run hr-seed init`.
   Geen dienst in Compose doet dit, dus zonder deze stap krijgt de volgende sessie een lege bron.
7. Wacht 60 seconden, zodat Debezium de rijen in de CDC-topics zet.
8. Draai de keten met `just beelink-run uc3-chain`.
   Ga pas verder na exitcode 0.
9. Zet de schedule aan met `just beelink-run uc3-schedule on`.
10. Geef de lease vrij met `just beelink-release`.

Deze onderdelen blijven achter en veranderen niets aan de stack op DuckLake:

- De databases `lakekeeper` en `openfga` staan nog in `srdp-postgres`.
- Het project `lakekeeper` staat nog in Zitadel, met de accounts `lakekeeper-admin`, `lakekeeper-writer` en `lakekeeper-reader`.
- De sleutels `LAKEKEEPER_*`, `OPENFGA_*`, `ICEBERG_S3_*` en `GARAGE_*` staan nog in de `.env` van de eigenaar.
- Het volume `srdp-garage-data` bevat nog de bucket met de Iceberg-tabellen.

De volgende start op Iceberg gebruikt ze opnieuw en begint dus met een gevuld lakehouse.

## DuckLake en Iceberg vergelijken

`just lake-parity` draait de HR-keten op beide formaten en vergelijkt Gold en Platinum.
`docs/04-architecture.md` beschrijft de opzet onder "Comparing both formats".

De run leegt het DuckLake-lakehouse van de stack.
Zet het daarna terug met stap 10 en stap 11.
De run mag niet over 00:00 UTC heen lopen, omdat de assets de datum van vandaag gebruiken.

De stack moet al een keer op Iceberg zijn gestart, zoals in [De stack op Iceberg draaien](#de-stack-op-iceberg-draaien).
Anders richt de vergelijking de server van Lakekeeper in zonder beheerder.
Een latere start op Iceberg faalt dan.
Dit volgt uit de code van `lakekeeper-init` en is niet gemeten.
Geen commando in dit runbook toont die eerdere start.
Weet je het niet zeker, doe dan eerst stap 1 tot en met 7 van die sectie en ga terug met [Terug naar DuckLake](#terug-naar-ducklake).

De melding van zo'n mislukte start en de oorzaak staan onder [Lakekeeper is bootstrapped by another identity](../07-troubleshooting.md#lakekeeper-is-bootstrapped-by-another-identity).
De herstelstappen daar gelden niet voor de Beelink, en voor de Beelink bestaat geen getest herstel.

De vergelijking heeft het standaardprofiel `integratie` nodig, omdat de route over de CDC-topics Kafka leest.
Draai `unset SRDP_STACK_PROFILE` en laat de variabele voor elke stap leeg.

Doe deze stappen in een eigen worktree, in deze volgorde.
Geeft een stap exitcode 75, rond dan eerst ander werk af en probeer de stap opnieuw.
Faalt een van de stappen 5 tot en met 9 met een andere exitcode, ga dan direct naar stap 10.
Dat geldt ook als stap 9 weigert.
Begin voor een nieuwe poging na stap 11 weer bij stap 1.

1. Start de gewone stack met `just beelink-up 9`.
   `just beelink-run` werkt pas na een geslaagde start vanuit je worktree.
2. Houd de lease vast met `just beelink-claim 240`.
3. Pauzeer de schedule en wacht op de laatste run, zoals in [De keten met de hand draaien](#de-keten-met-de-hand-draaien).
4. Zet `authorization = false` in `[setup.lakekeeper]` van `srdp.toml` en commit alleen die wijziging.
   Push niet tussen deze commit en de commit van stap 10.
5. Toon de profielen die al aanstaan, met het commando van stap 4 van [De stack op Iceberg draaien](#de-stack-op-iceberg-draaien).
6. Start de stack met de overlay.
   Zet de profielen uit stap 5 vóór `iceberg,s3`, met een komma ertussen.
   Geef `--env LAKE_FORMAT=iceberg` niet mee, want de stack blijft op DuckLake.

   ```bash
   just beelink-up 9 --compose-file docker-compose.lake-compare.yml --env COMPOSE_PROFILES=iceberg,s3 --env SETUP_GARAGE_ENABLED=true
   ```

7. Controleer dat `docker logs srdp-lakekeeper-init` eindigt met `Warehouse 'lake-compare' is ready.`
8. Vul een lege bron met `just beelink-run hr-seed init-if-empty`.
   Draaide de stack hiervoor als `lakehouse`, draai dan `just beelink-run hr-seed reset` en daarna `just beelink-run hr-seed init`.
   Wacht 60 seconden als deze stap de bron vulde, zodat Debezium de rijen in de CDC-topics zet.
9. Vergelijk de formaten met `just beelink-run lake-parity`.
10. Zet `authorization = true` terug en commit dat, ook als een eerdere stap faalde.
11. Ga terug naar de gewone stack met de stappen van [Terug naar DuckLake](#terug-naar-ducklake).
    Die stappen vullen het DuckLake-lakehouse opnieuw en geven de lease vrij.

De uitkomsten van stap 9 betekenen het volgende.

| Exitcode | Betekenis |
|---|---|
| 0 | Beide formaten geven dezelfde tabellen. |
| 1 met `no lease`, `no successful beelink-up` of `containers outside the owner` in de melding | `just beelink-run` weigert, en er is niets gedraaid. |
| 2 | Het recept weigert de stack en leegt niets. De melding noemt de oorzaak. |
| 75 | Een andere worktree houdt de stack, en er is niets gedraaid. |
| Een andere waarde, ook 1 zonder die melding | De vergelijking faalde, of de run stopte. Het lakehouse kan al leeg zijn. |

Noemt de melding `containers outside the owner`, dan bestaat er een container van de stack uit een andere map dan de eigenaar-clone.
`just beelink-status` toont zo'n container als `foreign container`.
`just beelink-up` in stap 11 maakt de containers van de actieve diensten opnieuw vanuit de eigenaar-clone, maar controleert niet of er daarna nog zo'n container staat.
Controleer dat na `just beelink-up` zelf met `just beelink-status`, want `just beelink-run` weigert zolang die er staat.

Het recept toont het rapport en bewaart het in `.lighthouse/work/parity-<stempel>.md` van de eigenaar-clone.
Het rapport noemt per route en per tabel het aantal rijen en het eerste verschil.
De route over de CDC-topics leest elk event dat Kafka nog bewaart, dus die telt meer rijen.

Na de terugweg blijven ook deze onderdelen achter, naast die van [Terug naar DuckLake](#terug-naar-ducklake):

- Het warehouse `lake-compare` staat nog in de database `lakekeeper`, met zijn bestanden onder de prefix `lake-compare` in de bucket.
- De image `hr-parity` staat nog op de host.
- Het netwerk `srdp-lake-compare` kan blijven staan.
- De rapporten staan nog in `.lighthouse/work/` van de eigenaar-clone.

## De stack openen vanaf de Mac

1. Kopieer alleen `rootCA.pem` uit de map die `mkcert -CAROOT` op de Beelink toont naar een eigen map op de Mac.
   De CA-sleutel `rootCA-key.pem` blijft op de Beelink.
2. Vertrouw de CA op de Mac.

   ```bash
   CAROOT="<map>" mkcert -install
   ```

   De Mac vertrouwt nu elk certificaat dat deze CA tekent, voor elk domein.
   De CA-sleutel blijft daarom op de Beelink.
   Maak dit ongedaan als de demo eindigt.

   ```bash
   CAROOT="<map>" mkcert -uninstall
   ```

3. Open de tunnel.

   ```bash
   sudo ssh -F "$HOME/.ssh/config" -N -L 127.0.0.1:443:127.0.0.1:443 <beelink>
   ```

   Vervang `<beelink>` door je eigen SSH-alias.
   Je hebt `sudo` nodig, omdat macOS alleen root poort 443 op loopback laat binden.
   Onder `sudo` wijst `~` in de SSH-config naar de home van root.
   Geef daarom je sleutel mee, bijvoorbeeld `sudo ssh -F "$HOME/.ssh/config" -i "$HOME/.ssh/<sleutel>" -N -L 127.0.0.1:443:127.0.0.1:443 <beelink>`.
   Dat is de betrouwbare route, want dit runbook toetst niet of `sudo` `SSH_AUTH_SOCK` behoudt.
   Bind de tunnel nooit aan `0.0.0.0` en gebruik nooit `-g`, want dan staat de stack open op het netwerk.
4. Open `https://dagster.<domein>` in de browser en log in via Zitadel.
   Het commando `just --evaluate domain` toont het domein.
   De standaardwaarde is `srdp.localhost`.

Poort 443 op de Mac is bezet zolang de tunnel open is.
Een lokale stack op de Mac kan dan niet tegelijk draaien.
