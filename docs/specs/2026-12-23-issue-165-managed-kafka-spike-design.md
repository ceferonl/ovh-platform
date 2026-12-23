# Spike: managed Kafka en Kafka Connect van OVHcloud met de CDC-keten (#165)

## Doel en waarom

#105 zet de integratielaag van dev op de managed Kafka en Kafka Connect van OVHcloud, met Debezium uit de connectorcatalogus.
Niemand heeft die diensten met onze keten getest.
De demo draait één Kafka-container met `SASL_PLAINTEXT` en replicatiefactor 1 (`deploy/docker/docker-compose.hhs.yml:111-157`).
De spike levert het bewijs voor de keuze in #105: managed Kafka of een eigen cluster, en waar Debezium draait.
Na de spike draait er niets meer op OVHcloud.

## Wat al bekend is

Dit is gelezen op 2026-12-23, read-only via de API en de publieke catalogus van OVHcloud.

- Het project `srdp-hhs-demo` biedt de engines `kafka` 3.9, 4.1, 4.2 en 4.3 (standaard 4.2) en `kafkaConnect` 3.9 en 4.3 (`GET /cloud/project/{id}/database/capabilities`).
- Kafka bij OVHcloud werkt met mTLS: elke gebruiker krijgt een certificaat en een sleutel, de dienst geeft een CA, en ACL's geven rechten per topic ([docs](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/analytics/kafka-connect-cluster-cli), [ovhcloud-docs PR #1004](https://github.com/ovh/ovhcloud-docs/pull/1004)).
  SASL noemen de docs niet.
- Onze clients kennen alleen `SASL_PLAINTEXT` met `PLAIN`:
  - Dagster, in `projects/hhs-hr/src/etl/events.py:191-198` en `projects/hhs-hr/src/etl/cdc.py:232-233`;
  - Kafka Connect, in `deploy/docker/hhs-kafka-connect/start.sh:13-15`;
  - Camel, in `integration/camel/src/main/resources/application.properties:17-20` en `integration/uc3/src/main/resources/application.properties:34-37`.
- De connectorlijst van OVHcloud noemt Debezium PostgreSQL, maar de taalversies van de pagina verschillen per versie van Connect ([connectors](https://docs.ovhcloud.com/en/guides/public-cloud/databases/kafkaconnect-available-connectors)).
- De provider `ovh/ovh` kent `ovh_cloud_project_database` voor `kafka` en `kafkaConnect`, `ovh_cloud_project_database_kafka_topic`, `ovh_cloud_project_database_kafka_acl`, `ovh_cloud_project_database_integration` (type `kafkaConnect`) en de data source `ovh_cloud_project_database_kafka_user_access`.
  Een resource voor een connector is niet gevonden.
- De dev-Postgres is `discovery`, 1 node `b3-4`, versie 18, op het privénetwerk.
  De API staat `advancedConfiguration` en `integrations` toe.
  Of `wal_level=logical` en een rol met `REPLICATION` mogelijk zijn op de managed Postgres, is niet gelezen: de admin-client kreeg `Forbidden`.
- HR2Day heeft geen databaselog (`docs/reference/ontsluitingslaag.md:157`).
  Een Postgres-bron in de spike is dus een stand-in voor een andere databasebron.
- #105 zet Kafka op het privénetwerk van het integratiecluster in `srdp-hhs-demo` (ADR 0023, `docs/specs/2026-12-22-issue-104-integratiecluster-design.md:107`).
  Dat project heeft één gateway en één load balancer, en die zijn al vergeven (#236, #264).

Prijzen uit `GET /order/catalog/public/cloud?ovhSubsidiary=NL`, zonder btw.
De catalogus geeft een prijs per node per uur, en de tabel telt de nodes op:

| Dienst | Plan en flavor | Nodes | Per uur, alle nodes | Per 730 uur, alle nodes |
|:---|:---|---:|---:|---:|
| Kafka | `production` `b3-8` | 3 | € 0,83 | € 609 |
| Kafka | `business` `db1-4` | 3 | € 0,48 | € 353 |
| Kafka Connect | `discovery` `b3-4` | 1 | € 0,11 | € 77 |
| Kafka Connect | `production` `b3-8` | 3 | € 0,60 | € 440 |
| Postgres | `essential` `db1-4` | 1 | € 0,07 | € 54 |

Opslag komt daar nog bij, maar die is klein.
Of `business` voor Kafka nog te bestellen is, moet de bouwer lezen in `GET /cloud/project/{id}/database/availability`.

## Doelen, niet-doelen en anti-doelen

Doelen:

- Elke vraag uit #165 krijgt een antwoord in een notitie in `docs/research/`, met de uitvoer als bewijs.
- De spike is te herhalen met `just`-recepten.
- Na de spike toont de API dat er geen resource van de spike meer is.
- De hele opzet gaat met één recept aan en met één recept uit. De notitie meet hoe lang elk recept duurt, en wat er bij uit verloren gaat.

Niet-doelen:

- De clients van de demo ombouwen naar mTLS. Dat hoort bij #105. De spike noemt per client de instelling die werkt.
- Het privénetwerk testen. De spike draait publiek met IP-restricties, en de notitie noemt dat als verschil met #105.
- Een eigen cluster met drie nodes bouwen. Vraag 5 krijgt een vergelijking op papier.

Anti-doelen:

- De spike groeit uit tot de inrichting van #105.
- De spike raakt het project `srdp-hhs-dev`, of de demo-stack van pad A en pad D.
- Een resource blijft na de spike draaien en kost geld.

## Aanpakken

| Aanpak | Wat | Afweging |
|:---|:---|:---|
| 1. Gefaseerd, c en daarna a, op één Kafka-cluster *(gekozen)* | Eerst Debezium in een lokale Connect-container tegen de managed Kafka. Daarna managed Connect met een managed Postgres als bron. b alleen als terugval | Elke fase bouwt voort op de vorige. Een fout in fase a is te scheiden van een fout in Kafka of in de authenticatie |
| 2. a, b en c allemaal volledig | Drie bronnen naast elkaar | b gedraagt zich als de lokale bron, en kost een VM in een project met krappe quota |
| 3. Alleen c | Lokale Connect tegen de managed Kafka | Het goedkoopst, maar vraag 1 en de managed Connect blijven open |

De maintainer koos aanpak 1, met b als terugval.

## Opzet

### Fase 0: toegang en budget

- Een tijdelijke OAuth2-client `srdp-hhs-kafka-spike`, met één IAM-policy op het project `srdp-hhs-demo`.
  De policy staat `publicCloudProject:apiovh:*` toe op alleen dat project, zoals de netwerkproef *(eigen keuze na spec-review, r1-f7)*.
  Een policy op een instance die nog niet bestaat kan niet, en een instance leest ook flavors, images en regio's.
  De client is tijdelijk, en `kafka-spike-access-destroy` verwijdert hem na fase 5.
  Het patroon is `deploy/opentofu/ovhcloud/netproef/access/main.tf:17-23` en het recept `netproef-access` (`Justfile:1005-1031`).
- Het recept weigert te draaien als het project-ID dat van `srdp-hhs-dev` is, zoals de prelude van de netwerkproef (`Justfile:970-996`).
- `kafka-spike-access` zet vóór fase 1 een budgetalert op `srdp-hhs-demo`, met `POST /cloud/project/{id}/alerting` en een maandgrens van € 100.
  De alert is een waarschuwing per e-mail en geen grens. Werkt het endpoint niet, dan noemt de notitie de foutmelding en gaat de spike door.

### Fase 1: Kafka

- Eén `ovh_cloud_project_database` met engine `kafka`, versie 4.2, plan `production`, 3 nodes `b3-8`, regio `RBX`, publiek netwerk.
  Plan en flavor liggen vast, zodat elke run hetzelfde cluster meet *(eigen keuze na spec-review, r1-f4)*.
  Versie 4.2 is gekozen, omdat fase 4 dan een upgrade naar 4.3 kan meten.
- Versie en flavor zijn OpenTofu-variabelen, `kafka_version` en `kafka_flavor` *(eigen keuze na spec-review, r1-f3)*.
  Fase 4 wijzigt ze via `kafka-spike-apply`, zodat de state en de dienst gelijk blijven.
- `ip_restrictions` alleen voor het publieke adres van de machine die de spike draait, uit een variabele in het secretbestand.
- `deletion_protection` uit, zodat `destroy` werkt.
- Gebruikers per client, met ACL's per topic:

  | Gebruiker | Client | Rechten |
  |:---|:---|:---|
  | `spike-connect` | Debezium in Kafka Connect | `readwrite` op de CDC-topics, en `admin` op het patroon `spike.connect-*` van de interne topics |
  | `spike-dagster` | `confluent-kafka` zoals in `events.py` | `readwrite` op `spike.gold.events` |
  | `spike-camel` | Camel met `camel-kafka` | `readwrite` op `spike.camel` |
  | `spike-probe` | producer en consumer van fase 4 | `readwrite` op `spike.probe` |

- OpenTofu maakt de topics `spike.gold.events`, `spike.camel`, `spike.probe` en de CDC-topics `spike.hr-cdc.public.employee` (fase 2) en `spike.hr-cdc-managed.public.employee` (fase 3), met replicatiefactor 3 en `min_insync_replicas` 2.
- De interne topics van Connect (`spike.connect-configs`, `spike.connect-offsets`, `spike.connect-status`) maakt de worker zelf, als compacted topics *(eigen keuze na spec-review, r1-f1)*.
  De resource `ovh_cloud_project_database_kafka_topic` kent geen `cleanup.policy`, en Connect weigert een intern topic met `delete`.
  Daarom krijgt `spike-connect` `admin` op dat patroon.
  Weigert OVHcloud dat, dan noemt de notitie de foutmelding en zet de bouwer de policy via de API.

### Fase 2 (c): lokale Connect tegen de managed Kafka

Een Compose-bestand onder `docs/research/2026-12-23-managed-kafka-ovhcloud/`, zoals bij de Iceberg-spike (`Justfile:962-968`).

- Een synthetische Postgres met `wal_level=logical`, en één tabel met synthetische medewerkers.
- Kafka Connect met de image van `deploy/docker/hhs-kafka-connect/Dockerfile` (Kafka 4.4.0 en Debezium 3.8.0.Final), met een eigen workerconfig voor `SSL`.
  De image start `start.sh` als entrypoint (`deploy/docker/hhs-kafka-connect/Dockerfile:18`), en dat script schrijft een SASL-config voor `kafka:9092` (`start.sh:8-24`).
  De Compose-service vervangt daarom het entrypoint door `connect-distributed.sh` met de spike-workerconfig, en `start.sh` blijft ongewijzigd *(eigen keuze na spec-review, r1-f9)*.
  `kafka-spike-run` registreert de spike-connector met een PUT op de REST-API van Connect, met `topic.prefix` `spike.hr-cdc`.
- Een Python-script met `confluent-kafka` en `security.protocol=SSL`, dat een CloudEvent schrijft en weer leest.
- Een Camel-test met de `camel-kafka`-versie van de demo, met SSL-instellingen via de omgeving of een minimale route.

Resultaat: een `UPDATE` in de bron staat als bericht op `spike.hr-cdc.public.employee`, met de uitvoer van de consumer.
Per client noemt de notitie de instelling die werkt, of de foutmelding.

### Fase 3 (a): managed Connect en managed Postgres

- Een `ovh_cloud_project_database` met engine `postgresql`, versie 18, plan `essential`, 1 node `db1-4`, publiek netwerk.
- Een `ovh_cloud_project_database` met engine `kafkaConnect`, versie 4.3, het kleinste plan dat `availability` toont, en een `ovh_cloud_project_database_integration` van het type `kafkaConnect` naar de Kafka van fase 1.
- De bouwer leest de catalogus van Connect via de API, en noteert de naam en de versie van de Debezium-connector voor PostgreSQL.
- De connector komt via de API, omdat de provider er geen resource voor heeft.
- Resultaat: een `UPDATE` in de managed Postgres staat als bericht op een topic van de managed Kafka, of de notitie toont de foutmelding.

**Terugval (b).** Weigert de managed Postgres logische replicatie of een rol met `REPLICATION`, dan noteert de notitie de foutmelding.
Daarna start één VM `d2-2` met een publiek adres en een Postgres-container in `srdp-hhs-demo`, en de managed Connect leest die bron.
Een firewall op de VM laat poort 5432 alleen open voor de uitgaande adressen van de managed Connect, en SSH alleen voor `TF_VAR_client_cidr` *(eigen keuze na spec-review, r1-f8)*.
Security groups gebruikt de spike niet, omdat OVHcloud die nu weigert (#264).
Staat Debezium niet in de catalogus, dan is fase 2 het antwoord op "waar Debezium draait", en vervalt de terugval.

### Fase 4: uitval en upgrade

- Een producer schrijft genummerde berichten met `acks=all` en `enable.idempotence=true` op `spike.probe`.
  Een consumer telt de gaten en de dubbele berichten.
- Elk bericht draagt een run-ID, en de consumer telt alleen berichten van die run *(eigen keuze na spec-review, r1-f10)*.
  Ook de naam van de connector draagt de run-ID, zodat een tweede run geen oude offsets of berichten meetelt.
- Tijdens die run start de bouwer de upgrade van Kafka 4.2 naar 4.3, met `kafka-spike-apply kafka_version=4.3`.
  Een rolling upgrade herstart elke node, dus dit is de uitval die wij kunnen uitlokken.
  Weigert de API die upgrade, dan neemt de bouwer een flavorwissel van `b3-8` naar `b3-16` met `kafka_flavor`, ook een rolling restart *(eigen keuze na builder-check)*.
  Lukt die ook niet, dan een `maintenanceApply` via de API, en anders noemt de notitie de foutmelding.
- Ook de Debezium-keten van fase 2 of 3 loopt mee, met een teller in de bron.
- De notitie noemt de duur van de upgrade, de foutmeldingen bij de clients, en het aantal verloren en dubbele berichten.

### Fase 5: opruimen

- `kafka-spike-destroy` verwijdert alle resources van de spike.
  Daarna doet het recept, nog met de spike-client, `GET` op `database/kafka`, `database/kafkaConnect`, `database/postgresql` en `instance` in `srdp-hhs-demo`, en toont het de uitvoer.
  De admin-client kan dat niet, want die heeft geen leesrecht op `srdp-hhs-demo` (`deploy/opentofu/ovhcloud/netproef/access/main.tf:1-2`) *(eigen keuze na spec-review, r1-f5)*.
- Pas daarna verwijdert `kafka-spike-access-destroy` de OAuth2-client.
- De notitie noemt de kosten volgens `kafka-spike-cost`, en zegt dat de factuur van OVHcloud later volgt *(eigen keuze na spec-review, r1-f6)*.

### Kosten bewaken

De spike kent geen harde kostengrens (besluit van de maintainer).
Het recept `kafka-spike-cost` schat de kosten tot nu toe uit de aanmaaktijd van elke resource en de prijzen van de catalogus.
`kafka-spike-apply` en `kafka-spike-run` tonen die schatting, en geven een waarschuwing boven € 50 en boven € 100.
Kafka blijft tussen de fasen draaien, zodat de certificaten en ACL's blijven staan.
De budgetalert op het project is de tweede waarschuwing.

### Vraag 5: eigen cluster op papier

De notitie vergelijkt managed Kafka met een eigen cluster van drie nodes, bijvoorbeeld Strimzi op Managed Kubernetes van OVHcloud.
De vergelijking gaat over de kosten per maand, het beheer, de back-up, de levensduur van een versie en de upgrades.
Ze noemt per optie ook hoe eenvoudig de hele opzet aan en uit gaat, want dat is voorlopig de maatstaf van de maintainer.
De grens voor de maandprijs bepaalt de maintainer later.
#176 (Stackable) bouwt daarop voort.

## Onderdelen

| Onderdeel | Plek |
|:---|:---|
| OpenTofu voor client en policy | `deploy/opentofu/ovhcloud/kafka-spike/access/` |
| OpenTofu voor Kafka, Connect, Postgres en de terugval-VM | `deploy/opentofu/ovhcloud/kafka-spike/`, provider-pins als `deploy/opentofu/ovhcloud/iceberg-spike/versions.tf:3-23` |
| Recepten | `kafka-spike-access`, `kafka-spike-apply` (alles aan), `kafka-spike-run`, `kafka-spike-cost`, `kafka-spike-destroy` (alles uit) en `kafka-spike-access-destroy` in de `Justfile` |
| Compose, scripts en notitie | `docs/research/2026-12-23-managed-kafka-ovhcloud/` en `docs/research/2026-12-23-managed-kafka-ovhcloud.md` |
| Uitkomst | rij "Broker" in `docs/reference/keuzes-nu-en-later.md:35`, en een comment op #105 |

Bestaat het tfvars-bestand hieronder nog niet, dan maakt de eerste `kafka-spike-apply` het met de standaardwaarden: alles van fase 1 en fase 3 aan, dus Kafka, de gebruikers en topics, de managed Postgres en de managed Connect *(eigen keuze na spec-review, r3-f1)*.
De terugval-VM staat achter de variabele `fallback_vm`, standaard uit *(eigen keuze na spec-review, r1-f11)*.
Met `phase3=false` draait alleen fase 1, voor een run van fase 2 zonder managed Connect.
`kafka-spike-apply` bewaart de variabelen `kafka_version`, `kafka_flavor`, `phase3` en `fallback_vm` in `~/.config/srdp-hhs/kafka-spike.tfvars` (mode 600) *(eigen keuze na spec-review, r2-f1)*.
Een argument wijzigt alleen die ene variabele in het bestand, en elke apply leest het hele bestand.
Een upgrade met `kafka_version=4.3` laat de terugval-VM en fase 3 dus staan.
Een apply zonder argumenten past het bestand toe zoals het is.
`kafka-spike-destroy` verwijdert het bestand na de `GET`-controle, zodat een nieuwe run weer met de standaardwaarden begint.

De spike draait op de Beelink, in een eigen Compose-project `kafka-spike` *(eigen keuze na builder-check)*.
Dat project deelt geen netwerk, volume of poort met de stack van de Beelink, en gebruikt de `docker`-CLI zoals AGENTS.md voorschrijft.
`kafka-spike-run` ruimt de containers en volumes van dat project op met `down -v`.
De Beelink draait rootless Podman met SELinux enforcing (`deploy/docker/docker-compose.beelink.yml:9-13`, `:86-87`).
Daarom mount de spike-Compose `~/.config/srdp-hhs/kafka-spike/` met `:ro,z`, en draait elke client-container als `user: "0:0"`, zoals de Beelink-override *(eigen keuze na spec-review, r1-f2)*.

## Secrets

| Bestand | Inhoud |
|:---|:---|
| `~/.config/srdp-hhs/ovhcloud-kafka-spike.secrets` | `KAFKA_SPIKE_CLIENT_ID` en `KAFKA_SPIKE_CLIENT_SECRET`, `TF_VAR_service_name` van demo en `TF_VAR_client_cidr` |
| `~/.config/srdp-hhs/kafka-spike/` | `ca.pem`, en per gebruiker `<user>.cert` en `<user>.key`, plus het wachtwoord van de managed Postgres |
| `~/.config/srdp-hhs/ovhcloud-kafka-spike.tfstate` en `ovhcloud-kafka-spike-access.tfstate` | state met sleutels |

De map krijgt mode 700 en elk bestand krijgt mode 600.
Geen bestand heet `.env` of `credentials*`.

## Akkoord van de maintainer

Op 2026-12-23 heeft de maintainer akkoord gegeven op alle kosten van deze spike.
Er is geen harde kostengrens, er zijn alleen waarschuwingen (zie *Kosten bewaken*).
Dat akkoord geldt voor:

- alle resources van deze spec: Kafka, Kafka Connect, de managed Postgres en de terugval-VM;
- de tijdelijke client `srdp-hhs-kafka-spike` met rechten in alleen `srdp-hhs-demo`.

De bouwer zet de budgetalert zelf in fase 0.
Er is geen stap meer die op de maintainer wacht, dus `needs-action` is van #165 af.

## Aan de bouwer

- Lees in `availability` of `production` `b3-8` voor `kafka` in `RBX` te bestellen is, en kies het kleinste plan voor `kafkaConnect`.
- Kies de workerconfig van Connect voor `SSL`.
- Kies hoe Camel de SSL-instellingen krijgt zonder de code van de demo te wijzigen.
- Bepaal hoe de managed Connect de managed Postgres bereikt, en welke IP-restrictie daarvoor nodig is.
- Kies de lengte van de run van fase 4, en zorg dat die de hele upgrade beslaat.

## Open na review

Ronde 3 haalde de rondegrens met deze punten open. Ze zijn aanvaard als `accepted_open`;
de volgende fase of de PR-review weegt ze opnieuw.

- **r3-f1** (MAJOR, Onderdelen, the paragraph on `kafka-spike-apply` (spec lines 190-195) together with Fase 5 (`kafka-spike-destroy`)): The fix makes the four variables persist in `~/.config/srdp-hhs/kafka-spike.tfvars`, but the unchanged sentence two lines above still says that `kafka-spike-apply` without arguments turns everything of fase 1 and fase 3 on, and no step resets or removes the file. The spec now gives two rules for an apply without arguments (the defaults, or the stored file), and stale values survive `kafka-spike-destroy`.
