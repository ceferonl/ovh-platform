# Ontwerp: integratielaag op het integratiecluster van dev (#105)

Issue: #105 (D9, milestone Pad D).
Basis: `origin/main` op `bb5aa86`.
Wacht op #246 (het integratiecluster van dev).
Stage en prod vallen buiten dit issue en staan in #280.
De namen in dit ontwerp zijn van vóór #418. Het plan `docs/specs/2026-12-24-issue-105-integratielaag-dev-plan.md` geeft onder "Namen na #418" de nieuwe namen, en die gelden.

Elke bewering over bestaande code noemt een bestand met regelnummer.
"Besluit" is een keuze van de maintainer in de sessie van 2026-12-23.
"Eigen keuze" is een keuze van de ontwerper, die de maintainer bij de review kan terugdraaien.

## Kern

- **Doel:** de keten van pad D draait in dev zoals op Compose. Een wijziging in de HR-bron gaat via Debezium en Kafka naar Bronze, Dagster maakt Gold en publiceert een goudevent, en UC3 levert een CSV-bestand af op de SFTP-ontvanger.
- **Waarom:** de milestone eist een integratiecluster in dev dat Flux uit git uitrolt. Tot nu toe draait de integratielaag alleen op Compose (`deploy/docker/docker-compose.pad-d.yml`).
- **Grens:** het integratiecluster koppelt via Kafka, de publieke API en twee databaserollen aan het dataplatform (spec #104, `docs/specs/2026-12-22-issue-104-integratiecluster-design.md:14`). Dit ontwerp voegt twee koppelingen op de managed Postgres toe: de database `gravitee` (D9-10) en de rol `hr_cdc`, waarmee Debezium de bron leest (D9-1, D9-12). De DuckLake-catalogus en Dagster blijven buiten bereik.
- **Omvang:** de integratielaag op het integratiecluster, de managed Kafka, en de Kafka-kant van Dagster op het datacluster van pad C (besluit).

## 1. Besluiten

| # | Besluit | Waarom |
|---|---|---|
| D9-1 | Debezium draait in een eigen Kafka Connect met de image `hhs-kafka-connect` van de demo, op het integratiecluster, met mTLS (besluit, advies van #165) | De managed Connect schrijft JSON zonder schema, en `Envelope` eist het veld `schema` (`projects/hhs-hr/src/etl/cdc.py:79-85`). De connector van de managed Connect komt alleen via de API, en dan rolt Flux hem niet uit git uit. De managed Connect blijft de geteste terugval (`docs/research/2026-12-23-managed-kafka-ovhcloud.md`, "Advies") |
| D9-2 | Kafka is de managed Kafka van OVHcloud, plan `production`, 3 nodes `b3-8` in RBX, op het privénetwerk (besluit, #165) | Het kleinste plan in RBX. De upgrade van 4.2 naar 4.3 verloor in de spike geen bericht (notitie #165, "Samenvatting en advies") |
| D9-3 | Kafka staat alleen aan tijdens de verificatie en de demo's. Een eigen OpenTofu-root `pad-d/envs/dev-kafka` met een eigen state, en de recepten `padd-kafka-up dev` en `padd-kafka-down dev` (besluit) | Kafka kost € 609 per maand. Het kostenakkoord op #105 vraagt testresources na de verificatie op te ruimen. Met een eigen root raakt aan- en uitzetten het cluster niet |
| D9-4 | De workloads van de integratielaag komen uit een eigen chart `hhs-integration` onder `deploy/kubernetes/hhs-integration-chart/`. `hhs-release.yml` brengt hem uit als OCI-chart. De leaf `integration-dev/apps` heeft er een HelmRelease voor (besluit) | Het issue vraagt HelmReleases. #280 promoveert dan één chartversie met eigen waarden per omgeving |
| D9-5 | De gateway is Gravitee CE 4.14.17, uit de upstream-chart `graviteeio/apim`, met een eigen HelmRelease (besluit van #97, `docs/specs/2026-12-22-issue-97-api-gateway-design.md:59`) | Gravitee is de enige kandidaat met een open-source developer portal (spec #97:61) |
| D9-6 | Eén integratiecluster per omgeving (besluit van #104, D8-1, spec #104:21) | Beslist in #104 en ADR 0023. Ontwerpvraag 2 van de triage is daarmee beantwoord |
| D9-7 | De SFTP-ontvanger en de SOAP-stub staan alleen aan in de waarden van de leaf `integration-dev`. De chart zet ze standaard uit (besluit) | Ontwerpvraag 4 van de triage. Stage en prod zijn pad F, dus een tweede schakelaar is niet nodig |
| D9-8 | Dagster schakelt mee met Kafka. Met Kafka aan draait `hhs-hr` in dev op de CDC-topics, en met Kafka uit op de bron, zoals nu (besluit) | `hhs-hr` kiest bij de start zijn modus op `HR_CDC_BOOTSTRAP_SERVERS` (`projects/hhs-hr/src/etl/definitions.py:67-70`). Zo blijft dev bruikbaar als Kafka uit staat |
| D9-9 | De gateway heeft in dit issue alleen een `ClusterIP`. Er komt geen publieke ingang *(eigen keuze)* | ADR 0023 geeft de enige load balancer van demo aan de tweede Traefik, en zegt dat de gateway eerst binnen het netwerk wordt getest (`docs/adr/0023-dev-integration-cluster-in-demo-project.md:54-55`). De publieke ingang krijgt een eigen issue (§11) |
| D9-10 | Gravitee bewaart zijn configuratie in een database `gravitee` op de gedeelde managed Postgres, met een eigen eigenaarsrol. `srdp-setup` maakt hem, zoals `uc3` *(eigen keuze)* | Hetzelfde patroon als D8-14 (spec #104:34, `deploy/kubernetes/srdp-chart/values-padc.yaml:35-41`). Gravitee draait op PostgreSQL met JDBC (spec #97:64). Een eigen Postgres in het cluster vraagt een volume en back-up |
| D9-11 | Kafka staat in het project `srdp-hhs-demo`, op het privénetwerk dat `pad-d/envs/dev` maakt op de VLAN van dev (`deploy/opentofu/ovhcloud/pad-d/envs/dev/main.tf:39-56`). De IP-restrictie van Kafka is de CIDR van het gedeelde subnet *(eigen keuze)* | Dev en het integratiecluster delen het subnet `10.10.0.0/20` op één VLAN (ADR 0023:56-58). Dagster op het datacluster en de clients op het integratiecluster bereiken Kafka dan zonder extra route. Kafka hoort zo bij de kosten van het integratiecluster |
| D9-12 | De gebruiker `hr_cdc` met de rol `replication` op de managed Postgres hoort bij de root `pad-c/envs/dev`. Hij blijft bestaan als Kafka uit staat *(eigen keuze)* | Een gebruiker kost niets. Dan zet `srdp-setup` de publicatie en de grant één keer, en hoeft geen recept het admin-wachtwoord te resetten, zoals de spike deed (notitie #165, "De bron") |
| D9-13 | Na een nieuwe Kafka laden de clients hun certificaat via ESO en een herstart door het recept. Er komt geen Reloader *(eigen keuze)* | Een nieuwe Kafka-gebruiker krijgt een nieuw certificaat (notitie #165, "Verschillen met #105"). De certificaten veranderen alleen bij `padd-kafka-up`, dus het recept weet wanneer een herstart nodig is |
| D9-14 | `padd-kafka-down` verwijdert het replicatieslot van Debezium voordat Kafka weggaat *(eigen keuze)* | Een slot zonder lezer houdt WAL vast op de managed Postgres, en de schijf loopt dan vol |
| D9-15 | De schakelaar van D9-8 is de aanwezigheid van de Kafka-Secrets. Hun ExternalSecrets houden de standaard `deletionPolicy: Retain`, en `padd-kafka-down` verwijdert die Secrets zelf na de destroy *(eigen keuze na spec-review, r1-f7)* | Met `Retain` blijft een oud Secret staan na de destroy. Of de OVH-provider van ESO 2.15.0 `Delete` ondersteunt, is niet bewezen (`deploy/gitops/platform/base/helmrelease.yaml:14`). Een ExternalSecret zonder bron maakt het Secret niet opnieuw, dus het recept bepaalt de schakelaar |
| D9-16 | De namespace `integration` krijgt een policy `allow-same-namespace` voor egress naar pods in dezelfde namespace *(eigen keuze na builder-check)* | `default-deny-egress` blokkeert nu UC3 naar de gateway en de SFTP-ontvanger, en de portal en de setup naar de management-API (`network/networkpolicies.yaml:3-11`, `:46-49`) |
| D9-17 | De SOAP-koppeling draait in dev, zoals het issue vraagt (aanpak punt 5). De SOAP-stub is een eenmalige afzender, net als op Compose, en draait als Job via het recept `padd-soap-send dev` *(eigen keuze na builder-check)* | Op Compose draait `soap-stub` alleen met `docker compose run` in het profiel `tools` (`deploy/docker/docker-compose.pad-d.yml:354-371`) |
| D9-19 | Elke nieuwe Kafka is een nieuwe CDC-generatie. `padd-kafka-up` wist vóór de herstart van `hhs-hr` de CDC-Bronze-tabellen `hr_cdc_*` en de dlt-state van de CDC-pipeline. Silver en Gold rekenen daarna opnieuw uit de snapshot van Debezium *(eigen keuze na spec-review, r1-f2)* | De lezer bewaart zijn offset per partitie in de dlt-state en begint op `max(stored, low)` (`projects/hhs-hr/src/etl/cdc.py:281`, `:316-324`). Bronze rangschikt versies op partitie en offset (`cdc.py:37`). Een nieuwe Kafka begint op offset 0, en zonder reset slaat de lezer de snapshot over |
| D9-18 | `just padd-secrets dev` maakt de demo-secrets van de integratielaag één keer aan en zet ze in het domein van de integratielaag in OKMS: de SFTP-sleutels van host en client, het admin-wachtwoord van Gravitee en de keystores van WS-Security. Een bestaande waarde blijft *(eigen keuze na builder-check)* | Op Compose maken `uc3-sftp-keys` en `soap-keys-init` ze (`docker-compose.pad-d.yml:308-331`, `:401`). `AGENTS.md` laat demo-secrets door de agent maken, en buiten git |

## 2. Wat er al is

### 2.1 Het integratiecluster (#104, #246)

- De root `deploy/opentofu/ovhcloud/pad-d/envs/dev/main.tf` maakt het cluster (`:71-96`), Flux met vier Kustomizations (`:98-115`) en de niet-geheime waarden in OKMS (`:118-155`).
- De integratielaag heeft een eigen OKMS-domein, `var.integration_okms_id` (`main.tf:119`).
- De leaf `deploy/gitops/clusters/ovhcloud/integration-dev/` heeft de mappen `infra`, `config`, `network` en `apps` (`kustomization.yaml:5-9`).
- `apps` bevat nu alleen de ExternalSecret `integration-db` (`apps/kustomization.yaml:4`). Die geeft `ODS_READER_PASSWORD`, `UC3_PASSWORD`, `PGHOST`, `PGPORT` en `ca.crt` (`apps/externalsecret-db.yaml:13-33`).
- Alleen `network` vervangt `${...}`, dus een `${...}` onder `apps` blijft letterlijk staan (`deploy/gitops/README.md:31`). Een test pint de volgorde en de `substitute_from` (`tests/deploy/test_pad_d.py:129-143`).
- De namespace `integration` weigert alle egress, behalve DNS, publieke TCP 443 en 22, en Postgres op `${DATA_SUBNET_CIDR}:${POSTGRES_PORT}` (`network/networkpolicies.yaml:3-71`).
- De recepten zijn `padd-plan`, `padd-apply`, `padd-use-kubeconfig`, `padd-down`, `padd-secrets` en `padd-netcheck` (`Justfile:868`, `:872`, `:876`, `:888`, `:976`, `:992`).
- Spec #104 laat de Kafka-controle van `padd-netcheck` aan #105 over (spec #104:224).

### 2.2 De keten op Compose

- De services `kafka-connect`, `camel` (SOAP), `soap-stub`, `uc3-sftp-receiver`, `uc3-camel` en `uc3-replay` staan in `deploy/docker/docker-compose.pad-d.yml:272`, `:333`, `:354`, `:422`, `:442` en `:460`, en Gravitee staat op `:51-166`.
- `uc3-replay` is een eenmalige run in het profiel `uc3-replay`, met `restart: "no"` (`docker-compose.pad-d.yml:460-468`).
- De topics en ACL's staan in `deploy/docker/hhs-kafka-init.sh:28-74`.
- Gravitee wordt ingericht door `scripts/gravitee_setup.py`, als eenmalige service op `dhi.io/python:3.13` (`docker-compose.pad-d.yml:141-147`).

### 2.3 Kafka-clients

Alle clients van de demo kennen alleen `SASL_PLAINTEXT` met `PLAIN`, en de managed Kafka werkt alleen met mTLS (notitie #165, "Verschillen met #105").

- Dagster: `projects/hhs-hr/src/etl/events.py:192-196` en `projects/hhs-hr/src/etl/cdc.py:231-235`.
- Kafka Connect: `deploy/docker/hhs-kafka-connect/start.sh:10-16`, met `bootstrap.servers=kafka:9092` vast in het script. Het script zet ook `storage.replication.factor=1` voor de interne topics (`:23`), en `database.hostname: hr-source` en poort 5432 voor de connector (`:38-39`).
- Camel SOAP: `integration/camel/src/main/resources/application.properties:17-20`.
- Camel UC3: `integration/uc3/src/main/resources/application.properties:35-38`.

Camel 4.22 laat `application.properties` voorgaan op `CAMEL_COMPONENT_KAFKA_*`-variabelen (notitie #165, vraag 2, "Camel").
De UC3-routes hebben ook `kafka:9092` en de host `uc3-sftp-receiver:2222` vast in het bestand (`integration/uc3/src/main/resources/application.properties:20`, `:35`).

### 2.4 Dagster op pad C

- `hhs-hr` draait op pad C uit `deploy/kubernetes/srdp-chart/values-padc.yaml:389`, met env uit Secrets (`:431-434`).
- Zonder `HR_CDC_BOOTSTRAP_SERVERS` komen Bronze en Silver uit de bron (pad A), en met die variabele uit de CDC-topics (`projects/hhs-hr/src/etl/definitions.py:67-70`).
- `GOLD_EVENTS_BOOTSTRAP_SERVERS` zet de sensor van het goudevent aan (`definitions.py:64`, `:91`).
- `HHS_UC3_EVENTS_BOOTSTRAP_SERVERS` zet de UC3-assets en de leveringssensor aan (`definitions.py:71-79`).
- `values-padc.yaml` zet nu geen van die drie variabelen.
- `srdp-setup` maakt op pad C de databases van `values-padc.yaml:22-41`, met `uc3` als eigen database met een eigen rol.

### 2.5 Uitbrengen

- `hhs-release.yml` bouwt de images `hhs-hr`, `srdp-hhs-api`, `srdp-hhs-setup` en `srdp-hhs-streamlit` (`.github/workflows/hhs-release.yml:75-86`).
- Dezelfde workflow pakt en tekent een chart (`hhs-release.yml:310-337`).
- Voor de images van de integratielaag is er nog geen image op ghcr en geen chart.

## 3. Kafka

### 3.1 De root `pad-d/envs/dev-kafka`

De root staat naast `pad-d/envs/dev`, met de state-key `pad-d/dev-kafka.tfstate` in dezelfde bucket.
Hij neemt de resources over uit `deploy/opentofu/ovhcloud/kafka-spike/kafka.tf:2-72`, met deze verschillen.

- De dienst staat in het project `srdp-hhs-demo` (`var.integration_service_name`), zoals het integratiecluster (`main.tf:60`).
- Elke node krijgt `network_id` en `subnet_id` van het netwerk en het subnet van `pad-d/envs/dev` (`main.tf:39-56`, D9-11).
- De IP-restrictie is de CIDR van het gedeelde subnet, en geen `/32` van de Beelink.
- `deletion_protection` blijft `false`, omdat `padd-kafka-down` de dienst verwijdert.
- De versie van Kafka is een variabele met de waarde van de spike na de upgrade, `4.3`.

De root leest het netwerk-ID, het subnet-ID en de CIDR via `terraform_remote_state` uit de outputs van `pad-d/envs/dev`. Die root heeft nu de outputs `kubernetes_version`, `gateway_ip`, `subnet_cidr`, `api_allowed_cidrs` en `kubeconfig` (`pad-d/envs/dev/outputs.tf`), dus hij krijgt de outputs `network_id` en `subnet_id` erbij.

De root heeft rechten nodig die `pad-c/access` nu niet geeft *(r1-f1)*:

- de acties voor `database` en `kafka` op het project `srdp-hhs-demo` voor de apply-account; `integration_apply_actions` noemt nu alleen netwerk-, gateway- en kube-acties (`deploy/opentofu/ovhcloud/pad-c/access/main.tf:22-83`);
- de state-key `pad-d/dev-kafka.tfstate` met zijn lock voor de S3-gebruikers van plan en apply, naast `state_key` en `padd_state_key` (`main.tf:5-6`);
- het verwijderen van een OKMS-secret in `apply_secrets`, want de destroy haalt de Kafka-secrets weg (`main.tf:272-292`).

`just padc-access dev` draait die wijziging vóór de eerste apply van `dev-kafka`.
De recepten roepen de root aan via `_ovhcloud-tofu` en de bewaakte apply van #261 (`Justfile:781-821`), met een eigen pad naar de root en het backend-bestand *(eigen keuze na spec-review, r1-f13)*.

De spike heeft geen privé-endpoint getest (notitie #165, "Verschillen met #105").
De eerste stap van de bouw is daarom een apply van alleen deze root, met een TCP- en TLS-test vanaf beide clusters.

### 3.2 Gebruikers, topics en ACL's

De gebruikers, topics en ACL's volgen `deploy/docker/hhs-kafka-init.sh:28-74`, als resources van OpenTofu.

| Gebruiker | Client | Cluster |
|---|---|---|
| `cdc-connect` | Kafka Connect met Debezium | integratie |
| `cdc-reader` | Dagster, de CDC-assets | data |
| `publisher` | Dagster, de sensor van het goudevent | data |
| `lineage` | Dagster, de UC3-sensoren | data |
| `uc3` | Camel UC3 en de replay | integratie |
| `camel-soap` | Camel SOAP | integratie |

De bouwer controleert of de demo nog andere gebruikers heeft, zoals `subscriber` (`deploy/docker/docker-compose.hhs.yml:204-206`), en neemt alleen de gebruikers die in dev een client hebben.
OpenTofu maakt alleen de datatopics.
De topic-resource van de provider kent geen `cleanup.policy` (`kafka-spike/kafka.tf:40-48`), en Kafka Connect weigert interne topics die niet compact zijn.
`cdc-connect` krijgt daarom de admin-ACL op `hr-cdc.connect-*`, en de worker maakt zijn drie interne topics zelf met `storage.replication.factor=3`, zoals in de spike *(r1-f3)*.
De gebruiker `verify` krijgt alleen `Read` op `srdp.hr.contract.changed`, voor de controle van `padd-soap-send` (§8.2). Zijn certificaat gaat alleen naar het domein van de integratielaag *(eigen keuze na spec-review, r1-f11)*.

### 3.3 Certificaten naar OKMS

De root schrijft per gebruiker het certificaat en de sleutel naar OKMS, plus één keer de CA en de bootstrap-URL.

- De gebruikers van het integratiecluster gaan naar het domein van de integratielaag, onder `integration/kafka-<user>`.
- De gebruikers van Dagster gaan naar het domein van het dataplatform, onder `srdp/hhs-kafka-<user>`.
- De bootstrap-URL en de CA gaan naar beide domeinen.

Zo leest het token van het integratiecluster geen secret van Dagster, en andersom (spec #104:198).
Connect en Camel lezen het certificaat en de sleutel als PEM, met `ssl.keystore.type=PEM`. De spike maakte de PKCS#12-keystore op de host met `openssl` (notitie #165, vraag 2), en `openssl` in de geharde image is niet bewezen. Werkt PEM niet, dan maakt een init-container de keystore *(eigen keuze na spec-review, r1-f8)*.

### 3.4 Netwerk

- De root `pad-d/envs/dev` krijgt een variabele `kafka_port` en schrijft hem als `kafka-port` in `integration/network` (`main.tf:118-128`).
- `config/externalsecret-network.yaml` krijgt `KAFKA_PORT` naast de drie bestaande sleutels (`:14-26`), met een test zoals `test_padd_network_secret_has_postgres_port` (`tests/deploy/test_pad_d.py:184`) *(r1-f4)*.
- `padd-kafka-up` controleert dat de poort van het endpoint van `dev-kafka` gelijk is aan `kafka_port`, en stopt anders.
- `network/networkpolicies.yaml` krijgt de policy `allow-kafka` naar `${DATA_SUBNET_CIDR}:${KAFKA_PORT:=0}`, zoals `allow-postgres` (`:56-71`).
- De policy blijft staan als Kafka uit staat, want hij opent alleen een poort naar het subnet.
- `network/networkpolicies.yaml` krijgt ook `allow-same-namespace` (D9-16).
- Het datacluster heeft geen egress-allowlist (spec #104:49), dus Dagster bereikt Kafka zonder een policy.

## 4. De chart `hhs-integration`

### 4.1 Onderdelen

| Onderdeel | Image | Soort | Standaard |
|---|---|---|---|
| `kafkaConnect` | `hhs-kafka-connect` | Deployment, `replicas` uit de values, standaard 0 | aan |
| `uc3` | `hhs-uc3` | Deployment, `replicas` standaard 0 | aan |
| `uc3Replay` | `hhs-uc3` met de replay-routes | Job, alleen via een recept | uit |
| `camelSoap` | `hhs-camel` | Deployment, `replicas` standaard 0 | aan |
| `soapStub` | `hhs-soap-stub` | Job, alleen via `padd-soap-send` (D9-17) | uit |
| `uc3SftpReceiver` | `hhs-uc3-sftp-receiver` | Deployment met een PVC | uit |
| `graviteeSetup` | zie §4.3 | Job, Helm-hook `post-install,post-upgrade` | aan |

- Elk onderdeel heeft `enabled` in de values.
- Elke container draait als non-root met `readOnlyRootFilesystem`, `allowPrivilegeEscalation: false` en `capabilities.drop: [ALL]`, zoals op Compose.
- Elke pod leest zijn secrets uit een Secret met een vaste naam, en die Secrets maakt ESO. De chart maakt geen Secret.
- De Kafka-env en de certificaatvolumes zijn optioneel (D9-8). Zonder Kafka start Camel niet, dus de recepten zetten de Kafka-workloads op nul replica's als Kafka uit staat (§6).
- Kafka Connect zet de replicatiefactor van zijn interne topics op 3, want de managed Kafka heeft drie nodes. De bron (`database.hostname`, poort, database) komt uit de omgeving.

### 4.2 Images

`hhs-release.yml` bouwt vijf images: `hhs-kafka-connect`, `hhs-uc3`, `hhs-camel`, `hhs-soap-stub` en `hhs-uc3-sftp-receiver`.
Ze hebben al een `dhi.io`-basis met een digest (`deploy/docker/hhs-kafka-connect/Dockerfile:13`, `integration/uc3/Dockerfile:2`, `:8`).
De bouwer controleert de Dockerfiles van de SOAP-stub en de SFTP-ontvanger tegen `tests/deploy/test_pinning.py:90`.
De workflow pakt de chart `hhs-integration` en zet de tag van die vijf images op de releaseversie, zoals hij de bestaande chart pint met `pin-chart` (`hhs-release.yml:302-310`, `scripts/hhs_release.py:74`).
De bouwer controleert of `tests/deploy/test_pinning.py:153` dan een digest eist voor de images in de nieuwe chart.

### 4.3 Gravitee

- De HelmRelease van `graviteeio/apim` zet de management-API, de gateway en de portal aan, met JDBC op de database `gravitee` (D9-10).
- MongoDB en Elasticsearch staan uit, zoals op Compose (spec #97:64).
- De images van Gravitee komen niet van `dhi.io`, net als op Compose (spec #97:88). Ze zijn gepind op digest.
- De gateway route naar `https://api.<domain>` (spec #104, D8-8, :28).
- `scripts/gravitee_setup.py` heeft de upstream vast op `http://api:8000` (`:29`, `:155`), en de URL van de spec ook (`:477`). Beide worden een instelling met die waarde als standaard *(r1-f5)*. De waarden van dev zetten de upstream op `https://api.<domain>`.
- In pad C staat `/openapi.json` achter de login van oauth2-proxy (`deploy/kubernetes/srdp-chart/templates/ingress-auth.yaml:361-389`). Alleen `/persons` en `/organisations` gaan zonder login. Het document openbaar maken toont ook de platformpaden (spec #97:25). Daarom bevat het image van de setup het OpenAPI-document van de API uit dezelfde build, en de chart zet de URL van de spec op dat bestand (`file://`). Compose houdt `http://api:8000/openapi.json` *(planreview r1-f2, besluit van de gebruiker)*.
- `scripts/gravitee_setup.py` draait als Job van de chart, in een eigen image op `dhi.io/python` met het script en het OpenAPI-document.
- `helmrelease-integration.yaml` krijgt `dependsOn` op de HelmRelease van Gravitee, want de setup wacht maar 300 s op de management-API (`scripts/gravitee_setup.py:34`) *(eigen keuze na spec-review, r1-f14)*.
- De gebruiker `admin` en zijn wachtwoord komen uit een Secret, zoals `config/gravitee/management-api.yml` op Compose (spec #97:131-132).

### 4.4 UC3 in dev

- UC3 vraagt een token aan Zitadel op `https://auth.<domain>` (spec #104:104), met de client `hhs-uc3-camel`.
- `just padc-oidc dev` maakt die client in Zitadel, en zet zijn gegevens in het domein van de integratielaag in OKMS.
- UC3 roept de OEAPI-router aan via de gateway in het cluster, en de gateway roept `https://api.<domain>` aan.
- De bron van de CA in `uc3.ca-file` wordt een variabele, want dev gebruikt geen mkcert (`integration/uc3/src/main/resources/application.properties:22`).

## 5. De leaf `integration-dev`

```
integration-dev/
  network/
    networkpolicies.yaml          + allow-kafka
  apps/
    kustomization.yaml
    externalsecret-db.yaml        + GRAVITEE_DB_PASSWORD
    externalsecret-kafka.yaml     nieuw, per client een Secret
    externalsecret-gravitee.yaml  nieuw
    externalsecret-uc3.yaml       nieuw, Zitadel-client en SFTP-sleutels
    helmrepository.yaml           nieuw, OCI ghcr.io/ceferonl en graviteeio
    helmrelease-integration.yaml  nieuw, chart hhs-integration, vaste versie
    helmrelease-gravitee.yaml     nieuw, chart graviteeio/apim 4.14.x, vaste versie
    integration-values.yaml       nieuw, waarden van dev met soapStub en uc3SftpReceiver aan
```

- De ExternalSecrets voor Kafka houden `deletionPolicy: Retain` (D9-15). Als Kafka uit staat, staan ze op een fout, en het Secret bestaat niet, omdat `padd-kafka-down` het verwijderde.
- De waarden van dev staan in een ConfigMap of in `valuesFrom`. #280 kopieert ze naar `integration-stage` en `integration-prod` met eigen waarden.
- Er komt geen nieuwe Kustomization, dus `test_padd_kustomization_order` blijft gelden (`tests/deploy/test_pad_d.py:129-143`).

## 6. Aan en uit

### 6.1 `just padd-kafka-up dev`

1. Het recept toont de prijs per maand en stopt zonder `--yes`.
2. `tofu apply` op `pad-d/envs/dev-kafka`.
3. ESO haalt de nieuwe secrets in beide clusters meteen op, via de annotatie `force-sync`.
4. Het recept zet de Kafka-workloads op het integratiecluster op hun replica's, en wacht tot de connector `RUNNING` is.
5. Het recept wist de CDC-Bronze-tabellen en de dlt-state van de CDC-pipeline (D9-19), en herstart dan de code location `hhs-hr` op het datacluster, zodat hij in de CDC-modus start (D9-8).
6. Het recept zet de prijs en de starttijd als comment op het issue dat in `--issue` staat, als die vlag gegeven is.

De replica's van stap 4 staan niet in git *(r1-f6)*.
De chart zet de Kafka-workloads standaard op 0, zodat een verse installatie met Kafka uit `Ready` wordt.
Het recept beheert een ConfigMap `integration-kafka-replicas` in de namespace `integration`, die niet in git staat.
De HelmRelease leest hem met `valuesFrom` en `optional: true`, en helm-controller zet zo het aantal bij elke upgrade.
`padd-kafka-up` zet de replica's op 1, en `padd-kafka-down` verwijdert de ConfigMap.
Er is geen `kubectl scale` en geen handmatige `helm install`.

### 6.2 `just padd-kafka-down dev`

1. Het recept zet de Kafka-workloads op het integratiecluster op nul.
2. Het verwijdert het replicatieslot van Debezium op de managed Postgres (D9-14).
3. `tofu destroy` op `pad-d/envs/dev-kafka`. Daarmee verdwijnen ook de Kafka-secrets uit OKMS.
4. Het recept verwijdert de Kafka-Secrets in beide clusters zelf (D9-15).
5. Het herstart `hhs-hr`, zodat hij zonder `HR_CDC_BOOTSTRAP_SERVERS` in de pad A-modus start.
6. Het meldt wat er nog draait en wat dat per maand kost.

`padd-down dev` roept eerst `padd-kafka-down dev` aan, als de state van `dev-kafka` resources heeft.
`test_padd_down_runs_in_order` krijgt die stap erbij (`tests/deploy/test_pad_d.py:386`).

### 6.3 Wisselen van modus

Elke nieuwe Kafka begint leeg op offset 0, en Debezium maakt dan een volledige snapshot van de bron.
Zonder reset slaat de lezer die snapshot over (D9-19), daarom begint elke `padd-kafka-up` een nieuwe generatie.
De bouwer schrijft eerst de test: twee generaties na elkaar, met offsets die opnieuw bij 0 beginnen, geven in Silver en Gold de actuele stand van de bron.
Een tweede test wisselt van de pad A-modus naar CDC en terug, en eist dezelfde stand.
Lukt een van beide niet, dan stopt de bouwer en meldt hij het op het issue, want dan klopt D9-8 niet.

## 7. Pad C-kant

### 7.1 Dagster

- `events.py`, `cdc.py` en de consumer van het leveringsevent krijgen een instelling `security_protocol` met `SASL_PLAINTEXT` en `SSL` als waarden. `SASL_PLAINTEXT` is de standaard, zodat Compose niet verandert.
- Met `SSL` lezen ze drie paden: de CA, het certificaat en de sleutel. Gebruikersnaam en wachtwoord zijn dan niet nodig.
- `values-padc.yaml` zet `HR_CDC_*`, `GOLD_EVENTS_*` en de UC3-variabelen voor `hhs-hr` uit Secrets met `optional: true`, en koppelt de certificaten als volume met `optional: true`.
- De sensor van het goudevent en de UC3-sensoren draaien in dezelfde code location, dus ze schakelen mee (D9-8).
- De ExternalSecrets voor de Kafka-gebruikers van Dagster komen in `deploy/gitops/srdp/ovhcloud/externalsecrets.yaml`, naast `srdp-kafka` (`:172-183`).

### 7.2 De bron

- De root `pad-c/envs/dev` maakt de gebruiker `hr_cdc` met de rol `replication` (D9-12).
- De seed-Job van `hr-source` maakt de publicatie met `FOR TABLE` op de tabellen van de bron, als de rol `hr` die de tabellen bezit, en geeft `hr_cdc` `SELECT` op die tabellen *(eigen keuze na spec-review, r1-f9)*. `srdp-setup` kan dat niet: hij draait vóór de seed-Job (`deploy/kubernetes/srdp-chart/templates/hr-source-seed-job.yaml:7-9`) als `avnadmin` (`values-padc.yaml:18-20`), en `FOR ALL TABLES` uit `deploy/docker/hhs-cdc-source.sql` vraagt een superuser.
- `just padd-secrets dev` kopieert het wachtwoord van `hr_cdc` naar het domein van de integratielaag, zoals het dat al doet voor `ods_reader` en `uc3` (`Justfile:976`).
- `srdp-setup` maakt ook de database `gravitee` met de rol `gravitee` (D9-10), en `padd-secrets` kopieert dat wachtwoord ook.

### 7.3 Kafka Connect

- `start.sh` leest de bootstrap-URL en het protocol uit de omgeving. Met `SSL` maakt het de keystore en schrijft het de SSL-regels vier keer, met de voorvoegsels `producer.`, `consumer.` en `admin.` (notitie #165, vraag 2).
- De connector wijst naar de database `hr` op de managed Postgres, met `hr_cdc`, de publicatie van §7.2 en `sslmode=verify-full`.

### 7.4 Camel

- De Kafka-regels in beide `application.properties` krijgen placeholders met de huidige waarden als standaard, zoals `{{env:KAFKA_SECURITY_PROTOCOL:SASL_PLAINTEXT}}`. Zo verandert Compose niet.
- De SSL-regels komen uit de spike (notitie #165, vraag 2, "Camel").
- De SFTP-URI van UC3 krijgt de host en de poort uit de omgeving.

## 8. Verificatie

### 8.1 Offline, in CI

- `tests/deploy/test_pad_d.py`, `test_gitops.py`, `test_pinning.py` en `test_flux_chart.py` blijven groen, en de leaf bouwt met `kustomize build`.
- Twee bewakingstests in `tests/deploy/test_gitops.py` veranderen met opzet: de set policies per namespace (`:724-730`) krijgt `allow-kafka` en `allow-same-namespace`, en de enige privé-poort (`:736-750`) krijgt `${KAFKA_PORT:=0}` erbij *(eigen keuze na spec-review, r1-f10)*.
- Een nieuwe test rendert de chart `hhs-integration` met de waarden van dev en eist de securityContext van §4.1, geen Secret in de output en de stubs alleen met de waarden van dev.
- `tofu validate` en een `tftest` voor `pad-d/envs/dev-kafka`.
- Tests voor `security_protocol` in `events.py` en `cdc.py`, en de test van §6.3.
- De Compose-tests van pad D blijven groen, en `uv run pytest tests/deploy/test_compose_beelink.py` ook.

### 8.2 Live in dev, verse installatie

| Criterium van #105 | Bewijs |
|---|---|
| Flux rolt de integratielaag uit git uit | `flux get helmreleases -n integration` toont beide HelmReleases `Ready` op de merge-commit en de uitgebrachte chartversie, want Flux volgt `main` (`pad-d/envs/dev/variables.tf:54-58`). De PR van de verificatie noemt dat er geen `helm install` is gedraaid *(eigen keuze na spec-review, r1-f12)* |
| UC3 levert een CSV-bestand na een wijziging in de HR-bron | Een recept `padd-uc3-check dev` doet een `UPDATE` in de bron, en wacht op een nieuw bestand op de SFTP-ontvanger. Het toont de naam en het aantal regels |
| De PR noemt de Kubernetes-versie, de componentversies en een verse installatie | De PR noemt de versie van `pad-d/envs/dev/main.tf:77`, Kafka, Debezium, Camel, Gravitee en elke image-digest |
| De PR noemt waar Debezium draait, met de reden | De PR noemt D9-1 |
| De SOAP-koppeling draait in dev (aanpak punt 5) | `padd-soap-send dev` stuurt een ondertekend bericht, en leest daarna als de gebruiker `verify` het canonieke event op `srdp.hr.contract.changed` |

`padd-netcheck dev` krijgt de Kafka-controle (spec #104:224): TLS naar de bootstrap-URL lukt, en een verbinding zonder certificaat faalt.
Na de verificatie draait `padd-kafka-down dev`, en de PR noemt wat er blijft draaien en wat dat kost.

## 9. Kosten

| Onderdeel | Per maand, zonder btw | Bron |
|---|---|---|
| Kafka `production` 3 × `b3-8` RBX | € 609,26, alleen als hij aan staat | notitie #165, vraag 4 |
| Kafka Connect, Camel en Gravitee | capaciteit op de bestaande nodes van het integratiecluster | niet gemeten |
| Extra node voor het integratiecluster | zie de prijs van `b3-8` in de catalogus | `pad-d/envs/dev/main.tf:87-92` |

De nodepool heeft nu één node met maximaal twee (`main.tf:87-92`).
Gravitee vraagt ongeveer 1,3 GB geheugen (spec #97:70).
De bouwer meet het geheugen van alle workloads op één `b3-8`, en verhoogt `desired_nodes` alleen als dat nodig is.
Voor de eerste betaalde resource zet de bouwer de schatting per maand op #105, zoals het kostenakkoord vraagt.

## 10. Risico's

- **Privé-endpoint van Kafka.** Niet getest in de spike. §3.1 test dit eerst.
- **Snapshot en wissel van modus.** Zie §6.3 en D9-19. Faalt de reset halverwege, dan start `hhs-hr` niet in de CDC-modus: het recept herstart pas na een geslaagde reset.
- **Een dubbel bericht in UC3.** Een lange retry kan na `max.poll.interval.ms` een bericht twee keer laten komen (milestone, Risks). UC3 heeft al een idempotente consumer op de database `uc3` (spec #98).
- **Certificaten na een nieuwe apply.** Een client die niet herstart, gebruikt een oud certificaat. `padd-kafka-up` herstart elke client.
- **Het replicatieslot.** Als `padd-kafka-down` faalt voor stap 2, blijft het slot bestaan. Het recept stopt dan met een melding en de opdracht om het slot te verwijderen.
- **Gravitee zonder `dhi.io`.** Dezelfde uitzondering als op Compose (spec #97:88).
- **Geheugen.** Eén node `b3-8` heeft 8 GB, en Gravitee, Connect en twee JVM's van Camel delen die.

## 11. Buiten dit issue

- Stage en prod (#280), en elke wijziging aan pad A.
- Een publieke ingang voor de gateway. De bouwer maakt daarvoor een issue, omdat ADR 0023 hem aan #105 toewees (`docs/adr/0023-dev-integration-cluster-in-demo-project.md:55`).
- Een schema registry (#166).
- OpenMetadata over de grens heen (#31).
- Het verhuizen van het integratiecluster naar het project van dev (#277).

## 12. Aan de bouwer

- Het mechanisme voor de replica's van §6.1.
- De image van de Gravitee-setup (§4.3).
- Wie de publicatie van §7.2 maakt.
- De precieze values van `graviteeio/apim` 4.14.x, gecontroleerd tegen de chart zelf.
- De verdeling van de PR's. Een voorstel is: (1) clients met `security_protocol` en placeholders, (2) chart en images, (3) Kafka-root en recepten, (4) leaf en pad C-waarden, (5) de live verificatie.
- Elke wijziging komt in `DEMO-CHANGES.md`, en `deploy/gitops/README.md` noemt de nieuwe bestanden onder `apps`.
