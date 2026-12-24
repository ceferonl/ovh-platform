# Testset voor een cloudrun

## Doel

Deze pagina beschrijft één testset voor de testruns van pad G (#345 tot en met #350).
Elke run gebruikt dezelfde controles, zodat de uitkomst per omgeving vergelijkbaar is.
De set kent twee profielen.
Het profiel `lakehouse` dekt het lakehouse met zijn API, login en lineage.
Het profiel `integratie` dekt daarnaast de CDC-keten, Kafka, UC3, SOAP en de gateway.

## Het commando

Draai een profiel met het recept `hhs-testset`.

```bash
just hhs-testset <domein> lakehouse
just hhs-testset <domein> integratie
```

Het recept heeft vier argumenten.

| Argument | Betekenis |
|---|---|
| `domein` | Het basisdomein van de omgeving, bijvoorbeeld het domein waaronder `api.<domein>` en `auth.<domein>` draaien. |
| `profiel` | `lakehouse` of `integratie`. |
| `target` | `compose` (standaard) of `kubernetes`. Het target bepaalt hoe de set de containers bereikt. |
| `ca` | Pad naar een CA-bestand. Laat het leeg om de systeemcertificaten te gebruiken. |

Op een cloud blijft `ca` leeg, omdat het certificaat publiek is.
Voor een mkcert-omgeving, zoals de Beelink, geef je het bestand `rootCA.pem` mee.
Het recept stopt met code 2 bij een onbekend profiel, een onbekend target of een `ca`-bestand dat niet bestaat.

Het profiel `integratie` draait na de pytest-run ook het SOAP-geval `valid`.
Op target `kubernetes` slaat het recept die stap over en schrijft het de regel `NOT RUN: SOAP case valid, the soap-stub is a Compose run only`.

Op de Beelink draai je het recept via `beelink-run`.
Het runbook beschrijft dat in de sectie "Testset voor een cloudrun" van `docs/demo/beelink-runbook.md`.

## Invoer van een cloudrun

Naast het domein leest de set vier instellingen.

- `SRDP_PROJECT_ID` is het Zitadel-project-ID.
  Zonder deze variabele leest de set `deploy/docker/.env`.
- `HHS_DEMO_CLIENTS_FILE` is het bestand met de client-ID en het secret van beide serviceaccounts.
  Zonder deze variabele leest de set het bestand `~/.config/ovh-platform/zitadel-service-accounts.secrets`.
- `SRDP_TESTSET_NAMESPACE` is de namespace van de SRDP-release op target `kubernetes`.
  De standaardwaarde is `srdp`.
- `KUBECONFIG` wijst `kubectl` op target `kubernetes` naar het cluster.
  Zonder deze variabele gebruikt `kubectl` zijn eigen standaardbestand.

Op een cloud zet je deze instellingen voor de omgeving van die run.
De bron staat in `e2e/oeapi.py` en `e2e/targets.py`.

## Profiel lakehouse

De set draait eerst de stappen 0 tot en met 5 van het demoscript (`e2e/test_demo.py`) en daarna de controles van `e2e/test_cloudrun.py`.

| Onderdeel | Controle | Commando | Op een cloud |
|---|---|---|---|
| HR-bron en dlt naar `bronze` | `test_step_1_init`, `test_step_2_mutate` | `just hhs-testset <domein> lakehouse` | ja |
| `silver` | `test_step_2_mutate` | `just hhs-testset <domein> lakehouse` | ja |
| `gold` | `test_step_2_mutate`, `test_step_4_fix_bad` | `just hhs-testset <domein> lakehouse` | ja |
| `platinum` | `test_step_1_init`, `test_step_2_mutate` | `just hhs-testset <domein> lakehouse` | ja |
| `quarantine` | `test_step_3_inject_bad`, `test_step_4_fix_bad` | `just hhs-testset <domein> lakehouse` | ja |
| Lees- en schrijfrol | `test_app_cannot_write` | `just hhs-testset <domein> lakehouse` | ja |
| Lineage | `test_lineage_in_marquez` | `just hhs-testset <domein> lakehouse` | ja |
| TLS van `api`, `auth`, `dagster` en `marquez` | `test_tls_certificate_valid` | `just hhs-testset <domein> lakehouse` | ja |
| Login | `test_login_redirects_to_zitadel`, `test_oidc_issuer_is_auth_host` | `just hhs-testset <domein> lakehouse` | ja. De login met Entra blijft handmatig (#28). |
| OEAPI met 401, 403 en de v6-schema's | `test_step_5_access` | `just hhs-testset <domein> lakehouse` | ja |

Op target `kubernetes` bereikt de set de containers via `kubectl` in plaats van `docker`.
Die weg is alleen offline getest.
De chart zet `HHS_CHECK_GRAPHQL_URL` voor `hhs-hr` op de Dagster-webserver in de eigen namespace, zodat de set de GraphQL-API van Dagster bereikt.
Dat geldt voor een Helm-installatie zonder de NetworkPolicy van pad C (`deploy/gitops/srdp/ovhcloud/traefik-private/networkpolicy.yaml`).
Die NetworkPolicy laat alleen de privé-Traefik bij de webserver.
Onder die NetworkPolicy bereikt de set de GraphQL-API niet, dus target `kubernetes` wordt daar niet groen.
Op Azure draait `just azure-testset` het profiel `lakehouse`.
De eerste live run is #345.

## Profiel integratie

Dit profiel draait alle controles van het profiel `lakehouse` en daarnaast de volgende.

| Onderdeel | Controle | Commando | Op een cloud |
|---|---|---|---|
| CDC tot gold | `test_step_6_cdc`, `test_cdc_chain_present` | `just hhs-testset <domein> integratie` | ja |
| ODS | `test_ods_matches_gold` | `just hhs-testset <domein> integratie` | ja |
| Kafka-toegang | `test_kafka_access_rules`, gelijk aan `just hhs-check-kafka-access` | `just hhs-testset <domein> integratie` | Alleen met Compose. Op target `kubernetes` slaat de controle zich over, omdat het Kubernetes-workload van `srdp-gold-event-listener` op #105 wacht. |
| UC3 door Camel | `test_uc3_delivery_lineage` | `just hhs-testset <domein> integratie` | Alleen met Compose. Op target `kubernetes` slaat de controle zich over, omdat de Kubernetes-manifesten van Camel op #105 wachten. |
| SOAP | geen pytest-test | `just hhs-soap-send valid` | Alleen met Compose. De soap-stub is een `compose run` met de testsleutels en de chart heeft geen manifest. |
| Gateway | `test_gateway_serves_oeapi_v2`, `test_tls_certificate_valid_integration` | `just hhs-testset <domein> integratie` | ja |
| Monitoring | `test_gateway_metrics_in_prometheus` | `just hhs-testset <domein> integratie` | Alleen met Compose. De controle vraagt Prometheus met een curl-container op het netwerk `srdp-monitoring`. Op target `kubernetes` slaat ze zich over. |

## Een rode controle zonder uitvoer

Een rode `test_lineage_in_marquez`, `test_kafka_access_rules` of `test_uc3_delivery_lineage` toont geen uitvoer van de controle.
Draai dan het recept van die controle om de oorzaak te zien.

```bash
just beelink-run hhs-check-lineage
just beelink-run hhs-check-kafka-access
just beelink-run hhs-check-uc3
```

Op een andere Compose-host draai je hetzelfde recept zonder `beelink-run`.

## Wat de set wist

De set draait stap 0 van het demoscript (`test_step_0_reset`).
Die stap wist de demodata uit het lakehouse.
Draai de set daarom nooit tegen een omgeving met echte data.
