# Spike: Prometheus-metrics van Gravitee 4.14 zonder Elasticsearch (#147)

Gemeten op de Beelink op 2026-12-23, met een wegwerp-gateway op een eigen wegwerpnetwerk.
De gateway draaide met een wegwerp-Postgres, zonder een gedeployde API.
De stack `srdp-*` is niet geraakt.

## Conclusie

Keuze B.
Gravitee 4.14.17 geeft per request een statuscode-label en een padlabel.
In de scrape zonder gedeployde API stond geen label voor de API, en de live scrape in Task 5 moet dat bevestigen.
Het dashboard leidt de API af uit het padlabel.
De responstijd is een Micrometer-summary met alleen `_count`, `_sum` en `_max`, dus zonder `_bucket`-reeksen.

## Versies

| Onderdeel | Versie |
|---|---|
| Gateway | `graviteeio/apim-gateway:4.14.17@sha256:45454728e38f9cd0c8845580153321f769448030a9eb3409b5bf429a6aedb2b5` |
| Postgres (wegwerp) | `postgres:18-alpine@sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873` |
| Curl-image | `docker.io/curlimages/curl@sha256:7e4453d5b75226300a567e6b7b865d8c0da503d1550bbf5cd57849d69c8d9d4c` (`latest` op 2026-12-23) |
| Prometheus | `dhi.io/prometheus:3.17.0@sha256:5b4beb4b7d371c60b08712cc6ec2a548620212421ff49e89fc1ba9cbef1af6be` |
| Grafana | `dhi.io/grafana:13.4.0@sha256:ff2ab6c569f08e33901de8ecb0976b27889db7705d8f86279f0d940a649ed83c` |

Beide `dhi.io`-images bestaan en `skopeo` leest ze zonder login.
Er is dus geen terugval op een upstream-image nodig.

## Wat werkt

- De standaardconfig van de gateway heeft `services.core.http` op poort 18082 met `host: localhost`, `authentication.type: basic` en de gebruiker `admin` met wachtwoord `adminadmin`.
- `services.metrics.enabled=true` en `services.metrics.prometheus.enabled=true` geven op `/_node/metrics/prometheus` (poort 18082, basic auth) een scrape van 224 regels.
- De labels `http_method`, `http_code` en `http_path` uit `services.metrics.labels` komen in de uitvoer als `method`, `code` en `path`.
- Een request naar `/oeapi/x` zonder gedeployde API geeft 404 en telt mee in `http_server_requests_total{code="404",method="GET",path="/oeapi/x"}`.
  Het padlabel bevat het ruwe pad van het request.

## Wat een omweg vraagt

- De node-API bindt standaard op `localhost`.
  Prometheus in een andere container bereikt haar alleen met `gravitee_services_core_http_host=0.0.0.0`.
- De node-API gebruikt standaard `admin:adminadmin`.
  Prometheus moet dus basic auth gebruiken, en voor productie hoort het wachtwoord uit een eigen secret te komen (`gravitee_services_core_http_authentication_users_admin`).
- Zonder `gravitee_reporters_elasticsearch_enabled=false` probeert de gateway Elasticsearch op `localhost:9200` en blokkeert hij de Vert.x-event-loop (`Thread blocked`).
  De scrape bleef dan hangen.
  De overlay zet die variabele al (`docker-compose.pad-d.yml:79`).
- Tijdens het opstarten (circa 35 seconden) geeft `/_node/health` status 500.
  Die requests staan als `code="500",path="/_node/health"` in de scrape.
- Het padlabel is het ruwe pad, gemeten voor `/oeapi/x`.
  Dat een pad met een id (bijvoorbeeld `/oeapi/persons/<id>`) per id een eigen reeks geeft, is afgeleid en niet gescraped.
  Het dashboard neemt daarom het contextpad uit `path` en laat de rest weg (zie Keuze).

## Wat faalt

- De responstijd heeft geen `_bucket`-reeksen, dus `histogram_quantile` werkt niet.
  Task 3 gebruikt `rate(..._sum)/rate(..._count)` voor de gemiddelde responstijd en `_max` voor de piek.
- De metrics tellen ook requests naar de node-API zelf (`/_node/health`, `/_node/metrics/prometheus`).
  Het dashboard filtert daarom op de contextpaden `/oeapi` en `/v2/oeapi`.

## Open controle: API-label

De scrape draaide zonder gedeployde API.
Dat er geen API-label bestaat, is dus niet bevestigd met een gedeployde API.
In de scrape staat zonder API alleen `method`, `code` en `path` naast `application` en `instance`.
Ik heb geen pagina uit de Gravitee-documentatie gelezen en kan de set van `services.metrics.labels` dus niet met een bron noemen.
De configuratie in dit spike gebruikt `http_method`, `http_code` en `http_path`, en die drie kwamen alle drie terug in de scrape.
Uit het geheugen noem ik ook `local` en `remote` als mogelijke waarden.
Dat is niet geverifieerd.
De live scrape in Task 5 op de Beelink-stack met de gedeployde API's `/oeapi` en `/v2/oeapi` bevestigt of er een API-label is.
Staat daar toch een API-label, dan vervalt de afleiding uit `path` en wordt dat label `API_LABEL`.

### Uitkomst van de live scrape

Op 2026-12-23 schraapte Prometheus de gateway op de Beelink-stack, met commit `c1eeaf4` en beide API-versies gedeployd.
Ook met gedeployde API's heeft `http_server_requests_total` geen API-label.
De labels zijn `application`, `code`, `method`, `path`, `exported_instance`, `instance` en `job`.
Prometheus hernoemt het label `instance` van Gravitee naar `exported_instance`, omdat het eigen targetlabel `instance` voorgaat.
Het label `path` bevat het volledige pad van het verzoek, met het contextpad ervoor.
De live waarden zijn `/oeapi/persons` en `/v2/oeapi/persons`.
De gateway telt ook de scrape zelf, met `path="/_node/metrics/prometheus"`.
Het filter op `path` in het dashboard houdt die reeks buiten de panels.
De afleiding van `api` uit `path` blijft dus nodig en klopt met de live waarden.

Gravitee maakt een reeks pas bij het eerste verzoek met die combinatie van pad en statuscode.
Het eerste monster van zo'n reeks bevat dus al de volledige telling.
`rate` en `increase` zien daarin geen toename, zodat de eerste aanroepen na een herstart van de gateway niet in de panels verschijnen.
De aanroepen daarna verschijnen wel.

## Keuze

Regel B: er is alleen een padlabel naast het statuslabel.
Zet `labels` op `http_method`, `http_code`, `http_path`.
Het dashboard leidt de API-versie af uit `path` met `label_replace` en de contextpaden `/oeapi` en `/v2/oeapi` (`scripts/gravitee_setup.py:68,74`).
`API_LABEL` is het afgeleide label `api`.

Prometheus verankert de regex van `label_replace` al aan begin en eind.
Task 3 gebruikt deze twee regels, in deze volgorde:

```text
label_replace(<expr>, "api", "oeapi-v1", "path", "/oeapi(/.*)?")
label_replace(<expr>, "api", "oeapi-v2", "path", "/v2/oeapi(/.*)?")
```

`/oeapi(/.*)?` komt niet overeen met `/v2/oeapi`, omdat de regex aan het begin verankerd is.
Een pad buiten beide contexten, zoals `/_node/health` of `/`, krijgt geen label `api`.
Het dashboard filtert op `api!=""`, zodat die requests niet meetellen.
Een `label_replace` zonder overeenkomst laat de reeks ongewijzigd, dus het filter is nodig.
Het zeldzame pad `/oeapi` zonder vervolg valt onder de eerste regel.
Pad C hoeft niet, dus `config/traefik/traefik.yml` blijft ongewijzigd.

## Namen voor Task 2 en 3

| Naam | Waarde |
|---|---|
| `CALLS_METRIC` | `http_server_requests_total` (counter) |
| `LATENCY_METRIC` | `http_server_response_time_seconds` |
| Soort van `LATENCY_METRIC` | summary: alleen `_count`, `_sum` en `_max`, geen `_bucket` |
| `API_LABEL` | `api` (afgeleid uit `path`, tot de live scrape in Task 5 een API-label laat zien) |
| `STATUS_LABEL` | `code` (configuratienaam `http_code`) |
| `PATH_LABEL` | `path` (configuratienaam `http_path`) |
| Overige labels | `method`, `application="gio-apim-gateway"`, `instance` |
| Scrape-pad | `/_node/metrics/prometheus` op poort 18082 met basic auth |

Omgevingsvariabelen voor de gateway:

```text
gravitee_services_core_http_host=0.0.0.0
gravitee_services_metrics_enabled=true
gravitee_services_metrics_prometheus_enabled=true
gravitee_services_metrics_labels_0=http_method
gravitee_services_metrics_labels_1=http_code
gravitee_services_metrics_labels_2=http_path
```

De gebruiker en het wachtwoord van de node-API zijn standaard `admin` en `adminadmin`.
De standaardwaarde van `services.core.http.host` is `localhost`.

## Images voor Prometheus en Grafana

| | `dhi.io/prometheus:3.17.0` | `dhi.io/grafana:13.4.0` |
|---|---|---|
| `User` | `65532` | `65532` |
| `Entrypoint` | `prometheus` | `grafana server --homepath=/usr/share/grafana --config=/etc/grafana/grafana.ini --packaging=docker` plus `cfg:default.paths.*` |
| `Cmd` | `--config.file=/etc/prometheus/prometheus.yml --storage.tsdb.path=/var/prometheus` | geen |
| Configpad | `/etc/prometheus/prometheus.yml` | `/etc/grafana/grafana.ini`, provisioning in `/etc/grafana/provisioning` |
| Datapad | `/var/prometheus` | `/var/lib/grafana` (ook `WorkingDir`) |
| Poort | 9090 | 3000 |

Het datapad van Prometheus wijkt af van `/prometheus`.
Task 2 mount het volume op `/var/prometheus`, of geeft een eigen `--storage.tsdb.path` mee.
De gebruiker `65532` moet op het volume kunnen schrijven.

## Ruwe scrape

De volledige scrape staat niet in de repository.
Relevante regels, met `application="gio-apim-gateway"` en `instance="9874b2f7f3a7"` weggelaten:

```text
http_server_requests_total{code="404",method="GET",path="/"} 1.0
http_server_requests_total{code="404",method="GET",path="/oeapi/x"} 1.0
http_server_requests_total{code="500",method="GET",path="/_node/health"} 16.0
http_server_response_time_seconds_count{code="404",method="GET",path="/oeapi/x"} 1
http_server_response_time_seconds_sum{code="404",method="GET",path="/oeapi/x"} 0.029395593
http_server_response_time_seconds_max{code="404",method="GET",path="/oeapi/x"} 0.029395593
http_server_active_requests{method="GET",path="/oeapi/x"} 1.0
# TYPE http_server_requests_total counter
# TYPE http_server_response_time_seconds summary
# TYPE http_server_response_time_seconds_max gauge
```
