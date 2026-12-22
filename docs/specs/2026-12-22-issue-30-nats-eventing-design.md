# Ontwerp: NATS-events op de goudlaag (#30)

Issue: #30 (S1, stretch, UC1.8).
Status: vervallen op 2026-12-22. Kafka vervangt NATS als broker (besluit in #30), zodat pad A en pad D één broker delen. [Het Kafka-ontwerp](2026-12-22-issue-30-kafka-eventing-design.md) vervangt dit ontwerp; de keuzes uit §1 blijven, behalve de broker.
Basis: `origin/main` op `71a71fd`.

## 1. Doel en afbakening

Een afnemer krijgt een bericht zodra een goudtabel is vernieuwd, en hoeft de API of de database daarvoor niet te pollen.
De demo laat dat zien met een kleine listener die elk bericht als één logregel toont.

De maintainer heeft op 2026-12-22 vier keuzes vastgelegd in #30.

1. Er komt één event per geslaagde materialisatie van een goudasset, via een run-status-sensor in Dagster.
2. JetStream bewaart de events, zodat een consument die later start ze nog kan lezen.
3. Een kleine subscriber logt of toont het event in de demo.
4. De NATS-server draait als service in de bestaande Compose-stack, met een gelijke Kubernetes-manifest.

Buiten dit issue vallen events per gewijzigde rij, events op andere lagen, een Dagster-sensor die op NATS reageert, een NATS-cluster en toegang van buiten het Docker-netwerk.
Het issue is een stretch en valt als eerste af als de tijd niet past.
Daarom draait elk bestaand onderdeel door als de NATS-server stilligt.

## 2. Wat er al is

- De goudlaag heeft drie assets, namelijk `gold/hr_organisation`, `gold/hr_contract` en `gold/hr_employee` (`projects/hhs-hr/src/etl/gold.py:358`, `:364`, `:380`).
- De ketenjob draait alle assets (`projects/hhs-hr/src/etl/orchestration.py:18`), elke tien minuten (`:24`). Een volledige dag geeft dus hooguit 144 runs en 432 goudevents.
- De IO-manager zet `dagster/row_count` op elke materialisatie (`src/srdp/io/ducklake.py:577-579`).
- De naam van de DuckLake-tabel volgt uit de asset key via `asset_key_path_to_table_ref` (`src/srdp/io/ducklake.py:489`).
- De bestaande run-status-sensor logt alleen de run (`projects/hhs-hr/src/etl/orchestration.py:45-56`).
- De lineage-bridge laat zien hoe een sensor de materialisaties van een run leest (`src/srdp/lineage/openlineage_bridge.py:138-141`).
- De chart kent alleen de code location `cbs-example` (`deploy/kubernetes/srdp-chart/values.yaml:449-450`). De code location `hhs-hr` bestaat alleen in `deploy/docker/docker-compose.hhs.yml:38`.
- NATS of eventing komt in geen ADR voor. De enige inhoudelijke vermelding is een licentienotitie, die NATS als Apache 2.0-project van de CNCF beschrijft (`docs/research/2026-12-20-eu-soevereiniteit-notities/data_components.md:206-209`).

Aanname over #25, dat nog niet af is: volgens het plan in dat issue krijgt `hhs-hr` een eigen lineage-sensor in `etl/lineage.py`.
Dit ontwerp gebruikt niets uit #25.
Beide issues voegen een sensor toe aan de lijst in `projects/hhs-hr/src/etl/definitions.py:30`, dus daar is hooguit een tekstueel merge-conflict mogelijk.

## 3. Overzicht

```text
Dagster-run SUCCESS
  -> sensor hhs_hr_gold_event_sensor (dagster-code-hhs)
  -> NATS JetStream, stream GOLD_EVENTS (nats)
  -> durable consumer gold-event-listener
  -> logregel (gold-event-listener)
```

| Onderdeel | Plaats | Laag |
|---|---|---|
| NATS-server | `deploy/docker/docker-compose.yml`, met profiel `nats`, en `deploy/docker/nats-server.conf` | SRDP |
| Kubernetes-manifest | `deploy/kubernetes/srdp-chart/templates/nats.yaml` en `values*.yaml` | SRDP |
| Secrets | `deploy/secrets.toml` en `deploy/docker/.env.example` | SRDP |
| Aanzetten, publisher en listener | `deploy/docker/docker-compose.hhs.yml` | demo |
| SELinux-label op de config | `deploy/docker/docker-compose.beelink.yml` | demo |
| Eventmodel, settings en publiceren | `projects/hhs-hr/src/etl/events.py` | demo |
| Sensor | `projects/hhs-hr/src/etl/event_sensor.py` | demo |
| Listener | `projects/hhs-hr/src/etl/event_listener.py` | demo |

### 3.1 Waar de dienst landt

`AGENTS.md` vraagt dat Compose en Kubernetes samen wijzigen in SRDP-bestanden, en zegt dat een demo-overlay alleen Compose is.
Besluit 4 vraagt een Kubernetes-manifest.
Een NATS-dienst in alleen de HHs-overlay zou dat manifest geen tegenhanger geven.

De server is daarom een platformdienst in de SRDP-bestanden, en staat daar standaard uit.
Garage is het voorbeeld, met een Compose-profiel (`deploy/docker/docker-compose.yml:498-499`) en `garage.enabled: false` in de chart (`deploy/kubernetes/srdp-chart/values.yaml:660-661`).
De publisher en de listener zijn HHs-code en staan in de overlay.
Zij krijgen geen Kubernetes-manifest, omdat `hhs-hr` niet in de chart zit.
Op Kubernetes levert dit issue dus een werkende server zonder publisher.

## 4. Stream en subjects

Een subject heeft de vorm `srdp.<laag>.<tabel>.materialized`.
De laag en de tabel zijn de twee delen van de asset key.

- `srdp.gold.hr_organisation.materialized`
- `srdp.gold.hr_contract.materialized`
- `srdp.gold.hr_employee.materialized`

Een afnemer kan zo op één tabel filteren, of met `srdp.gold.*.materialized` op de hele laag.

| Instelling | Waarde | Reden |
|---|---|---|
| Naam | `GOLD_EVENTS` | Er is één stream voor één laag. |
| Subjects | `srdp.gold.*.materialized` | Een publicatie op een andere laag krijgt een fout. |
| Opslag | bestand, 1 replica | De events overleven een herstart van de server. |
| Retentie | `limits` | Een bericht blijft staan nadat een consument het heeft bevestigd, dus een tweede of latere consument leest het ook. |
| `max_age` | 7 dagen | Dat zijn ongeveer 3.000 berichten. |
| `max_bytes` | 64 MiB | Dit is een bovengrens tegen een volle schijf, ruim boven de verwachte paar megabyte. |
| `duplicate_window` | 1 uur | Zie §6. |

De publisher roept vóór het publiceren `add_stream` aan met deze configuratie.
Dezelfde aanroep nog een keer doen slaagt, en een aanroep met een andere configuratie geeft `BadRequestError` (gemeten, §12).
Wie later de retentie wijzigt, moet de bestaande stream dus bijwerken of verwijderen.

## 5. Payload

Het bericht is een CloudEvent 1.0 in JSON, in structured mode, met de header `Content-Type: application/cloudevents+json`.

```json
{
  "specversion": "1.0",
  "id": "3417c8a5-1430-48af-badb-9518dc7ccccb:gold/hr_employee",
  "source": "/srdp/hhs-hr",
  "type": "srdp.asset.materialized",
  "time": "2026-12-22T08:10:03Z",
  "subject": "gold/hr_employee",
  "datacontenttype": "application/json",
  "data": {
    "asset_key": ["gold", "hr_employee"],
    "table": "ducklake.gold.hr_employee",
    "run_id": "3417c8a5-1430-48af-badb-9518dc7ccccb",
    "job_name": "hhs_hr_chain_job",
    "row_count": 200
  }
}
```

**CloudEvents.**
Een event heeft sowieso een id, een bron, een soort en een tijdstip nodig.
CloudEvents geeft die velden een vaste naam en betekenis, en de NATS-binding beschrijft de header.
Dat kost geen dependency, omdat een Pydantic-model met deze velden genoeg is.
De CloudEvents-SDK voegt voor één eventsoort niets toe en blijft eruit.
De specificatie raadt een reverse-DNS-prefix aan voor `type`.
De demo heeft geen eigen domein en gebruikt daarom `srdp.` als prefix.

**Tijdstip.**
`time` is het tijdstip van de materialisatie, in UTC.
Het tijdstip van publiceren staat al in de metadata van JetStream.

**Verwijzing.**
`table` is de volledige DuckLake-naam.
Een afnemer haalt de gegevens zelf op, met zijn eigen rechten.

**Geen persoonsgegevens.**
Het model bouwt het event uit genoemde velden en kopieert de metadata van de materialisatie niet door.
Het model weigert onbekende velden met `extra="forbid"`.
`null_counts` en `dagster/column_schema` (`src/srdp/io/ducklake.py:580-583`) komen dus niet in het bericht.
Ontbreekt `dagster/row_count`, dan faalt het bouwen van het event met de asset key in de foutmelding.

## 6. Dubbele events

De publisher zet de header `Nats-Msg-Id` op hetzelfde id als het CloudEvent, namelijk `<run-id>:<asset key>`.
JetStream slaat een bericht met een bekend id binnen `duplicate_window` niet nog een keer op.
Het geheugen voor die id's overleeft een herstart van de server (gemeten, §12).

Een dubbele publicatie ontstaat als de sensor-tick stopt nadat er al is gepubliceerd, bijvoorbeeld door een herstart van de daemon of de code location.
Dagster heeft de cursor dan niet opgeslagen en biedt dezelfde run opnieuw aan.
De standaard van twee minuten is krap voor een herstart, dus het venster is één uur.

Na dat uur is een dubbel bericht mogelijk.
De bezorging aan een consument is bovendien at-least-once.
Een afnemer met neveneffecten moet dus zelf op `id` ontdubbelen.
De listener logt alleen en toont het id van de run, zodat een dubbele regel herkenbaar is.

## 7. Publiceren vanuit Dagster

`hhs_hr_gold_event_sensor` is een aparte run-status-sensor op `SUCCESS`, met `default_status=RUNNING`.
Hij staat los van `hhs_hr_run_success_sensor`, omdat `projects/hhs-hr/src/etl/orchestration_check.py:14` die sensor als bewijs voor P9 gebruikt.

Per run doet de sensor het volgende.

1. Hij leest de `ASSET_MATERIALIZATION`-records van de run en houdt de records met `gold` als eerste deel van de asset key.
2. Hij stopt zonder verbinding als er geen goudmaterialisatie is.
3. Hij bouwt alle events en publiceert ze over één verbinding.
4. Hij logt per event het subject en het volgnummer in de stream.

De client is `nats-py`, dat alleen asyncio kent, dus de sensor gebruikt `asyncio.run`.

### 7.1 NATS is onbereikbaar

De sensor draait na de run, dus een fout in de sensor verandert de status van de run niet.
De fout gaat zonder `except` de sensor uit.
Dagster zet de tick op `FAILURE` en toont de fout bij de sensor in de UI (`dagster/_daemon/sensor.py:1007-1012`, versie 1.13.20 uit `uv.lock:389`).
De code location start ook zonder NATS, omdat het laden alleen de settings leest en geen verbinding maakt.

Twee eigenschappen sturen het ontwerp.

- **De verbinding heeft een eigen tijdslimiet nodig.** Met `connect_timeout=3` en `allow_reconnect=False` bleef `nats-py` 2.17.0 bij een gestopte server 122 seconden proberen (gemeten, §12). De gRPC-limiet van een sensor is standaard 60 seconden, en na zo'n time-out blijft de tick dezelfde run opnieuw proberen. Verbinden en publiceren staan daarom samen in `asyncio.timeout(10)`. Dagster behandelt hooguit vijf runs per tick (`dagster/_core/definitions/run_status_sensor_definition.py:81`), dus een tick blijft onder die 60 seconden.
- **Dagster probeert een mislukte run niet opnieuw.** Na een fout in de sensor schuift de cursor toch door (`dagster/_core/definitions/run_status_sensor_definition.py:961-971`, `dagster/_daemon/sensor.py:1013-1015`). De events van die run zijn dan weg.

De demo accepteert dat verlies.
Elke run berekent goud volledig opnieuw, dus het event van de volgende run dekt ook de gemiste wijziging.
De mislukte tick noemt de run, zodat het verlies zichtbaar is.
Een outbox of een herhaalrecept is pas nodig als een afnemer elk event moet krijgen.

### 7.2 Runs die later falen

Slaagt goud en faalt daarna platinum, dan eindigt de run niet in `SUCCESS` en komt er geen event.
Dit volgt uit besluit 1.
De eerstvolgende geslaagde run meldt de goudtabellen alsnog.

## 8. Listener

`gold-event-listener` draait `python -m etl.event_listener` met de image van `hhs-hr`.
De module importeert `etl.events` en geen Dagster.

De listener gebruikt een durable pull-consumer met de naam `gold-event-listener`, die bij het oudste bewaarde bericht begint.
De server onthoudt de positie, dus na een herstart gaat de listener verder waar hij was.
Per bericht doet hij het volgende.

1. Hij leest het bericht in het Pydantic-model.
2. Hij schrijft één regel naar stdout en bevestigt daarna het bericht.
3. Bij een ongeldig bericht logt hij de fout en het volgnummer, en beëindigt hij de bezorging met `term`, zodat het bericht niet blijft terugkomen.

```text
2026-12-22T08:10:03Z gold/hr_employee rows=200 table=ducklake.gold.hr_employee run=3417c8a5-1430-48af-badb-9518dc7ccccb
```

Bestaat de stream nog niet, dan geeft NATS `NotFoundError` (gemeten, §12).
De listener wacht dan vijf seconden en probeert opnieuw.
Bij verlies van de verbinding blijft hij verbinden.

## 9. Server, authenticatie en secrets

### 9.1 Image en versies

- De server is `nats:2.15.4-alpine@sha256:fa092d225d8f01cf6a2e8dd0cb51f2dc9457a4cabc47996c18eb1c0bd79aa523`. Dat was op 2026-12-22 de nieuwste release, en de digest geldt voor amd64 en arm64.
- De client is `nats-py>=2.17.0` in de extra `hhs` van `pyproject.toml:51-54`, vastgezet door `uv.lock`.

De regel over `dhi.io` in `AGENTS.md` gaat over runtime-images die deze repo zelf bouwt.
De NATS-server is een image van derden, net als Postgres, Traefik en Garage, en krijgt daarom een exacte versie en een digest.
De listener gebruikt de `hhs-hr`-image, die al op `dhi.io/python` staat (`projects/hhs-hr/Dockerfile:26`).
De alpine-variant heeft `wget` voor de healthcheck, en de scratch-variant heeft dat niet.

### 9.2 Configuratie

`deploy/docker/nats-server.conf` bevat geen secret, omdat NATS `$NAAM` uit de omgeving leest.

```text
port: 4222
http: "127.0.0.1:8222"
jetstream {
  store_dir: "/data"
  max_memory_store: 0
  max_file_store: 256MB
}
authorization {
  users = [
    {
      user: publisher
      password: $NATS_PUBLISHER_PASSWORD
      permissions: {
        publish: ["srdp.>", "$JS.API.STREAM.CREATE.GOLD_EVENTS"]
        subscribe: "_INBOX.>"
      }
    }
    {
      user: subscriber
      password: $NATS_SUBSCRIBER_PASSWORD
      permissions: {
        publish: [
          "$JS.API.CONSUMER.INFO.GOLD_EVENTS.>",
          "$JS.API.CONSUMER.CREATE.GOLD_EVENTS.>",
          "$JS.API.CONSUMER.DURABLE.CREATE.GOLD_EVENTS.>",
          "$JS.API.CONSUMER.MSG.NEXT.GOLD_EVENTS.>",
          "$JS.ACK.GOLD_EVENTS.>"
        ]
        subscribe: "_INBOX.>"
      }
    }
  ]
}
```

De subscriber kan niet publiceren en de stream niet verwijderen.
De monitoringpoort heeft geen login en luistert daarom alleen binnen de container.
De verbinding gebruikt geen TLS, omdat het verkeer in het interne netwerk blijft en alleen metadata bevat.

### 9.3 Secrets

`deploy/secrets.toml` krijgt twee regels met `secret = "srdp-nats"` en `format = "alnum:24"`.

| Key | Variabele in `.env` | Gebruikt door |
|---|---|---|
| `publisher-password` | `NATS_PUBLISHER_PASSWORD` | server, `dagster-code-hhs` |
| `subscriber-password` | `NATS_SUBSCRIBER_PASSWORD` | server, `gold-event-listener` |

`just docker-secrets` vult ontbrekende waarden aan in een bestaande `.env` (`src/srdp/setup/local_secrets.py:138-141`), dus een draaiende stack heeft na `just hhs-up` of `just beelink-up` vanzelf wachtwoorden.
`.env.example` krijgt twee lege regels, want `tests/setup/test_local_secrets.py:62-65` eist ze.

De HHs-code leest `NATS_URL`, `NATS_USER` en `NATS_PASSWORD` in een `BaseSettings`-klasse met `env_prefix="NATS_"`, een `Secret` voor het wachtwoord en `hide_input_in_errors=True`.
Geen van de drie heeft een default.

### 9.4 Compose

In `docker-compose.yml` krijgt `nats` deze eigenschappen.

- Het profiel is `nats`, het netwerk is `db`, en er is geen gepubliceerde poort. `dagster-code` zit alleen op `db` (`deploy/docker/docker-compose.yml:381-382`), en `dagster-code-hhs` erft dat.
- `read_only: true`, `cap_drop: [ALL]` en `no-new-privileges` staan aan. De container draait als root zonder capabilities, net als Garage (`deploy/docker/docker-compose.yml:502-505`), omdat een nieuw volume van root is.
- Het volume `nats-data` staat op `/data`, en `nats-server.conf` is een read-only bind-mount.
- De healthcheck roept met `wget` `http://127.0.0.1:8222/healthz?js-enabled-only=true` aan.

In `docker-compose.hhs.yml` verandert het volgende.

- `nats` krijgt `profiles: !reset []`, zodat de demo de server altijd start. Een profiel in `.env` zou een handstap zijn, en een profiel in het recept zou `COMPOSE_PROFILES=s3` uit `.env` vervangen.
- `dagster-code-hhs` krijgt de drie `NATS_*`-variabelen. Hij krijgt geen `depends_on` op `nats`, omdat de keten zonder NATS moet starten.
- `gold-event-listener` is nieuw, met dezelfde image en `build` als `dagster-code-hhs`, `restart: unless-stopped`, het netwerk `db` en `depends_on` op een gezonde `nats`. Hij krijgt dezelfde drie beperkingen als `nats` en `/tmp` als tmpfs.
- De wachtwoorden gebruiken `${...:?...}`, zoals `HR_SOURCE_PASSWORD` (`deploy/docker/docker-compose.hhs.yml:22`). NATS accepteert namelijk een leeg wachtwoord in de config (gemeten, §12). Een bestaande `.env` zonder deze waarden laat andere HHs-recepten falen tot `just docker-secrets` of een `up`-recept heeft gedraaid.

### 9.5 Beelink

De Beelink-override krijgt één regel, namelijk de bind-mount van `nats-server.conf` met `:ro,z`.
SELinux vraagt dat label, en `tests/deploy/test_compose_beelink.py:134-145` controleert het.
Poort 4222 is niet bevoorrecht, er is geen gepubliceerde poort, en geen van beide diensten gebruikt een tmpfs met `uid=`.
Root in de container is onder rootless Podman de gebruiker op de host, dus het volume is schrijfbaar.
Dat laatste is een verwachting op basis van de andere diensten en is niet getest.

### 9.6 Kubernetes

`templates/nats.yaml` volgt `templates/garage.yaml`, met een ConfigMap, een PersistentVolumeClaim, een Deployment met `strategy: Recreate` en een Service op poort 4222.

- De pod draait als niet-root met `fsGroup`, een read-only root-filesystem, zonder capabilities en zonder service-account-token.
- De wachtwoorden komen uit het Secret `srdp-nats`.
- De readiness-probe is een `exec` met dezelfde `wget` als in Compose, omdat de monitoringpoort alleen op loopback luistert.
- `values.yaml` krijgt `nats.enabled: false`, de image en `size: 1Gi`. `values-local.yaml` zet `nats.enabled: true`.

De server staat aan in kind omdat twee bestaande tests dat vragen.
`test_compose_and_kind_feed_vars_alike` (`tests/deploy/test_chart.py:176-191`) en `test_compose_and_chart_run_the_same_versions` (`:938-950`) vergelijken elke Compose-dienst met de lokale renders.

## 10. De demo

Een nieuw recept `just hhs-events` volgt de log met `docker logs --follow srdp-gold-event-listener`.
De listener krijgt daarvoor die vaste `container_name`, zoals de andere diensten.
Het recept heeft zo geen `.env` nodig en werkt vanuit elke worktree.
Het leest alleen, dus het vraagt geen lease uit de [spec van #72](2026-12-22-issue-72-gedeelde-compose-stack-design.md).
De stappen hieronder die de stack wijzigen, vragen op de Beelink wel een lease zodra die bestaat.
`docs/demo/nats-events.md` beschrijft de stappen.

1. Start `just hhs-events` in een tweede terminal.
2. Draai `just hhs-seed mutate-fte` en materialiseer de keten, of wacht op de schedule.
3. Er verschijnen drie regels, één per goudtabel, met hetzelfde run-id als in Dagster.
4. Stop de listener, laat een run slagen en start de listener weer. De drie gemiste regels verschijnen alsnog.

Stap 4 laat zien waarom de keuze op JetStream viel.
Het demoscript van #29 kan deze stappen overnemen en werkt ook zonder NATS-stap.

## 11. Tests en acceptatiecriteria

Het issue heeft geen acceptatiecriteria.
Dit is het voorstel.

- [ ] **AC1.** Een geslaagde run van `hhs_hr_chain_job` geeft precies drie berichten in `GOLD_EVENTS`, één per goudasset, en elk bericht draagt het run-id van die run.
- [ ] **AC2.** Een listener die stilstond tijdens een geslaagde run toont na de start de drie events van die run.
- [ ] **AC3.** Twee keer publiceren voor dezelfde run binnen een uur laat het aantal berichten in de stream gelijk.
- [ ] **AC4.** Met een gestopte `nats` eindigt een run in `SUCCESS`, en eindigt de tick van `hhs_hr_gold_event_sensor` binnen 60 seconden in `FAILURE`. Na het starten van `nats` geeft de volgende run weer events.
- [ ] **AC5.** Een bericht bevat alleen de velden uit §5. Een test vergelijkt de verzameling velden exact.
- [ ] **AC6.** De subscriber-gebruiker kan niet publiceren op `srdp.>`, en een verbinding zonder geldig wachtwoord wordt geweigerd.
- [ ] **AC7.** Op de Beelink worden `nats` en `gold-event-listener` `healthy` of `running`, en publiceert geen van beide een poort.
- [ ] **AC8.** `helm template` met `values-local.yaml` rendert de server met dezelfde image en dezelfde configuratie als Compose. Zonder die overlay staat er geen NATS in de render.

Tests zonder server dekken het eventmodel, de filtering op goud, de headers, de tijdslimiet en de foutweg van de sensor, met een nagemaakte client.
Ze staan in `tests/projects/hhs_hr/etl/`.
De tests in `tests/deploy/` dekken AC8, de harding van beide diensten en de afwezigheid van poorten.
`HHS_REQUIRED_ENV` in `tests/deploy/test_compose_beelink.py:23-27` krijgt de twee nieuwe wachtwoorden.
De fixtures die `etl.definitions` laden krijgen de drie `NATS_*`-variabelen.
AC1 tot en met AC4, AC6 en AC7 vragen een draaiende stack, en het bewijs komt in de PR-body.

`DEMO-CHANGES.md` krijgt een rij per gewijzigd SRDP-bestand en per nieuw onderdeel.
De hook `check-yaml` slaat voortaan ook `docker-compose.hhs.yml` over (`.pre-commit-config.yaml:19`), omdat hij de tag `!reset` niet kent.
`tests/deploy/test_pinning.py:36-37` leest die tag al.
`tests/deploy/test_compose_hhs_login.py:29` leest het bestand met `yaml.safe_load` en moet daarom naar dezelfde `ComposeLoader`.
`docs/04-architecture.md` krijgt een rij voor de dienst en een rij voor het volume.

## 12. Wat gemeten is en wat niet

Gemeten op 2026-12-22, op een Mac (arm64), met de losse binary `nats-server` 2.15.4, `nats-py` 2.17.0 en Dagster 1.13.20.
Er draaide geen container en geen Compose-stack.
De config was die uit §9.2, met een andere `store_dir`.

- Een run-status-sensor die `asyncio.run` gebruikt, publiceert via een directe aanroep in een testinstance.
- Een tweede publicatie met hetzelfde `Nats-Msg-Id` geeft `duplicate=True` en hetzelfde volgnummer, ook na een herstart van de server.
- Een durable consumer die na het publiceren start, krijgt de eerdere berichten en krijgt ze na bevestiging niet nog een keer.
- De rechten uit §9.2 zijn genoeg voor beide rollen. Een publicatie en een `delete_stream` door de subscriber worden geweigerd, en een fout wachtwoord ook.
- Een gestopte server houdt `connect` 122 seconden bezig, en `asyncio.timeout(10)` breekt dat na 10 seconden af.
- 300 paren van willekeurige `alnum:24`-wachtwoorden die met een cijfer beginnen geven een geldige config. Een ontbrekende variabele stopt de server, een lege variabele niet.
- `docker compose config` (v5.1.4) haalt met `!reset []` het profiel weg.

Alleen uit documentatie of broncode bekend, en niet getest:

- het gedrag van de Dagster-daemon bij een mislukte tick en bij een gRPC-time-out;
- `max_age`, `max_bytes` en de standaard van twee minuten voor `duplicate_window`;
- de alpine-image met een read-only root-filesystem en zonder capabilities, inclusief de healthcheck;
- alles onder rootless Podman op de Beelink en alles op Kubernetes.

## 13. Zelf gekozen

| Keuze | Reden |
|---|---|
| Server in de SRDP-bestanden, standaard uit, en aan in de HHs-overlay | Compose en chart blijven gelijk, en SRDP-gebruikers merken er niets van (§3.1). |
| Aparte sensor | Een NATS-fout raakt het bewijs van P9 en de lineage niet (§7). |
| CloudEvents 1.0 zonder SDK | Vaste veldnamen kosten hier geen extra code of dependency (§5). |
| Subject `srdp.<laag>.<tabel>.materialized` | Een afnemer filtert op laag of tabel (§4). |
| Retentie van 7 dagen en 64 MiB, ontdubbelvenster van 1 uur | Ruim genoeg voor een demo, en klein op schijf (§4, §6). |
| Events van een run gaan verloren als NATS dan plat ligt | De volgende run meldt dezelfde tabellen, en een outbox past niet bij een stretch (§7.1). |
| Geen event als de run na goud faalt | Dit volgt uit de run-status-sensor van besluit 1 (§7.2). |
| De publisher maakt de stream aan | Een aparte setup-stap is niet nodig (§4). |
| Twee gebruikers met een wachtwoord, zonder TLS | De listener krijgt alleen leesrechten, en het verkeer blijft intern (§9.2). |
| Officiële alpine-image met digest | De regel over `dhi.io` geldt voor eigen images, en de healthcheck heeft `wget` nodig (§9.1). |
| De listener logt en heeft geen webpagina | Een logregel naast de Dagster-UI is genoeg om het event te laten zien (§10). |

## 14. Open vragen

Geen.
