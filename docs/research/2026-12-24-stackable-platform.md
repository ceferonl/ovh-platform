# Spike: Stackable als basis voor een volledig Europees platform (#176)

De praktische delen van deze spike draaiden niet, omdat kind op de Beelink geen rootless cluster wil maken.
Vraag 1 tot en met 3 staan daarom als "faalt op deze host", met de foutmelding van kind en de cgroup-controllers van de user-manager als oorzaak.
Spike #602 weerlegde die oorzaak op 26 december 2026: kind start op deze host ook zonder `cpuset`, sudo of herstart, met [een omweg voor `docker info`](../reference/openlakeforge.md#vooraf-toegepast).
De bestanden van de spike staan klaar, en `just spike-stackable-run` herhaalt de praktische delen op een host met volledige cgroup-delegatie.
Vraag 4 tot en met 7 zijn op papier beantwoord, met de documentatie van Stackable (opgehaald op 24 december 2026) en de notities van #163, #165, #166 en #226.
Op papier neemt Stackable Kafka en Trino over.
Dagster, DuckDB met DuckLake, Kafka Connect met Debezium, Lakekeeper, Zitadel, de opslag, PostgreSQL en Apicurio blijven ernaast draaien.
Het advies staat aan het einde, in [Samenvatting en advies](#samenvatting-en-advies).
Stackable wordt niet de basis voor de richting "volledig Europees", en een live run staat niet gepland.

Deze notitie hoort bij #176 en milestone 7 (Verkenning: keuzes naar een platform in productie).
De code staat in `spikes/stackable/`, de tests in `tests/spikes/test_stackable.py`, en de recepten heten `spike-stackable-run` en `spike-stackable-down` in de `Justfile`.
De eerste proef van `just spike-stackable-run up` faalde op 24 december 2026.
Op het issue is daarna optie c gekozen.
Die optie legt vraag 1 tot en met 3 vast als "faalt op deze host", beantwoordt vraag 4 tot en met 7 op papier en laat de statische bestanden van de spike staan.
De host is niet aangepast, omdat de nodige herstart van de user-manager de demo-stack en alle lopende runs stopt.

## Versies en omgeving

| Onderdeel | Versie | Pin of bron |
|:---|:---|:---|
| Stackable Data Platform | 26.11.0, uitgebracht op 2026-11-20 | `spike_stackable_release` in de `Justfile`, charts uit `oci://oci.stackable.tech/sdp-charts/<operator>-operator` |
| Operators | commons, secret, listener, kafka en trino | `spikes/stackable/manifests/operators.txt` |
| Kubernetes | 1.36.4 in kind, en release 26.11 ondersteunt 1.33 tot en met 1.37 | `kindest/node:v1.36.4@sha256:099e049362a1526b2db71494e1947aae99bd16290d7c895f2b7ea312e3cbfaed` |
| kind | v0.33.0 | op de host |
| Kafka | 4.3.1 met KRaft, 3 brokers en 3 controllers | `productVersion` in `spikes/stackable/manifests/kafka.yaml` |
| Kafka Connect | Kafka 4.4.0 | `dhi.io/kafka:4.4.0@sha256:2d5d8599f091fb056fb890d3fec0c006c3b181e48a2d550c1adcbe67518c5a57` |
| Debezium PostgreSQL-connector | 3.8.0.Final, gelijk aan de demo | `--checksum=sha256:2c06bbc7e25dda9c7abcd260fff326896a8b6f54b7e7a77beb1867cd27649346`, uitgepakt in `dhi.io/python:3.13-dev@sha256:5e3256de9b2752db25f3432b7be761cef508fe97e70fed6184bc528100ace7ea` |
| Trino | `productVersion` 483 | `spikes/stackable/manifests/trino.yaml`, zie vraag 3 |
| Lakekeeper | v0.15.3, gelijk aan #94 en #226 | `quay.io/lakekeeper/catalog:v0.15.3@sha256:44c71546537d905e6b0a4c4e0b754998e0f8c65b6eab0b7b3c40849082dfb628` |
| PostgreSQL voor de bron en voor Lakekeeper | 18 | `dhi.io/postgres:18-alpine@sha256:8bffc47fc01fbad9a7346bb6ec483363bbf1731bf21e2981e4f18630a10bac75` |
| Opruimer van de prefix | Python 3.13 met `boto3==1.44.21`, via `uv run --no-project` | `spike-stackable-down` in de `Justfile` |

De host is de Beelink met Linux (kernel 7.3.9, Fedora 44) en rootless Podman 5.8.4.
De recepten gebruiken de `docker`-CLI 29.10.2, die Podman via `DOCKER_HOST` bereikt.
De versies in de tabel komen uit de pins, want het cluster startte niet.
De regels `RESULT stackable-release` en `RESULT kubernetes-version` heeft geen run geprint.

Lakekeeper draait in het spike-cluster, met zijn opslag in de bucket op OVHcloud van #94, zoals in #94.
De warehouse `stackable-spike` gebruikt de key-prefix `stackable-spike/` in die bucket.
De S3-sleutels komen uit `~/.config/srdp-hhs/iceberg-spike.secrets` of uit de OpenTofu-state van #94, met dezelfde prelude als de Trino-spike van #226.

Kafka Connect draait met de client van Kafka 4.4.0 tegen brokers van 4.3.1.
Kafka-clients onderhandelen de versie van het protocol met de broker, en een live run moet bevestigen dat deze combinatie werkt.

## Opzet en herhalen

De spike draait op een eigen kind-cluster `srdp-stackable-spike` met één control plane en drie workers, in de namespace `stackable-spike`.
Het cluster heeft geen poorten op de host, dus de demo houdt 80 en 443.
De kubeconfig staat in `~/.config/srdp-hhs/stackable-spike.kubeconfig` met mode 600.
De recepten roepen geen `kind-up`, geen `deploy/`-bestand en geen cluster met de naam `srdp` aan, dus ze raken de demo-stack niet.
De bron, Kafka Connect en Lakekeeper draaien op de control plane, zodat uitval van een worker alleen een broker raakt.

`just spike-stackable-run` draait standaard de stappen `up chain failover trino memory` na elkaar.
Elke stap print regels die met `RESULT` of `MEMORY` beginnen.

| Stap | Wat hij doet | Regels |
|:---|:---|:---|
| `up` | Leest de cgroup-controllers, verwijdert een eerder spike-cluster, maakt het cluster en installeert de operators met Helm | `RESULT cgroup-controllers`, `RESULT stackable-release`, `RESULT kubernetes-version` |
| `chain` | Bouwt de Connect-image met de klassieke builder, laadt de images in de nodes, zet Kafka, de bron-Postgres en Kafka Connect met de connector `hr-cdc-stackable` op | `RESULT chain-messages` |
| `failover` | Stopt de kind-node van de leider van partitie 0 met `docker stop`, schrijft drie rijen in de bron, start de node weer en wacht op een ISR van drie | `RESULT leader-before`, `messages-before`, `isr-before`, `pods-on-stopped-node`, `stopped-node`, `messages-during-outage`, `isr-during-outage`, `messages-after-restart`, `isr-after-restart`, en bij een fout `failover-error` of `wait-timeout` |
| `trino` | Zet Lakekeeper met zijn Postgres op, maakt de warehouse, zet de catalogus van Trino en maakt en telt een tabel | `RESULT trino-rows` of `RESULT trino-error`, en `RESULT trino-catalog-kind` |
| `memory` | Leest het geheugen van elke kind-node met `docker stats --no-stream` en toont de pods per node | `MEMORY <node> <gebruik>` |

De topics hebben replicatiefactor 3 en `min.insync.replicas=2`.
De stap `failover` weigert een node te stoppen waarvan de naam niet met `srdp-stackable-spike-worker` begint.
Na `docker stop` komt elk pad van het script bij `docker start`.

Het recept maakt `~/.config/srdp-hhs/stackable-spike.secrets` met mode 600 als het bestand ontbreekt.
Het bestand heeft de sleutels `STACKABLE_SPIKE_PG_PASSWORD`, `STACKABLE_SPIKE_LAKEKEEPER_PG_PASSWORD` en `STACKABLE_SPIKE_LAKEKEEPER_ENCRYPTION_KEY`.
Het script print geen wachtwoord en geen sleutel, en het geeft secrets via `env | grep` aan `kubectl create secret`.

### Hostinstelling voor een herhaling

kind weigert onder rootless Podman een cluster als de provider geen CPU-shares ondersteunt.
Volgens [de documentatie van kind](https://kind.sigs.k8s.io/docs/user/rootless/) (opgehaald op 24 december 2026) zet een beheerder daarvoor `Delegate=yes` voor `user@.service`, met deze drop-in.

```bash
sudo mkdir -p /etc/systemd/system/user@.service.d
printf '[Service]\nDelegate=yes\n' | sudo tee /etc/systemd/system/user@.service.d/delegate.conf
sudo systemctl daemon-reload
```

Daarna is een herstart van de user-manager of een reboot nodig.
Op de Beelink staat Linger aan, dus opnieuw inloggen volstaat niet.
De herstart van `user@1000.service` stopt alles onder die user-manager.
Dat zijn de rootless Podman-containers met de demo-stack, `kenn-forge.service` en elke lopende controller-run, ook een run die de herstart zelf start.
Kies daarom een moment zonder lopende runs, en start de demo daarna weer met `just beelink-up 9`.
De documentatie van kind noemt ook de kernelmodules `ip6_tables`, `ip6table_nat`, `ip_tables` en `iptable_nat`, en die zijn op de Beelink niet gecontroleerd.

Controleer na de herstart eerst de host, en draai dan de spike.

```bash
cat /sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/cgroup.controllers
docker info --format '{{.CPUShares}} {{.CPUSet}}'
just spike-stackable-run
just spike-stackable-down
```

De eerste regel moet ook `cpuset` tonen, en `docker info` moet `true true` geven.
Eén stap of een deel van de stappen draait met bijvoorbeeld `just spike-stackable-run up chain`.

## Vraag 1: Kafka met drie nodes en uitval van één node

Deze vraag faalt op deze host, omdat het kind-cluster niet startte.
De log `.data/stackable-spike/up.log` van `just spike-stackable-run up` eindigt zo.

```text
RESULT cgroup-controllers cpu io memory pids
Deleting cluster "srdp-stackable-spike" ...
ERROR: failed to create cluster: running kind with rootless provider requires setting systemd property "Delegate=yes", see https://kind.sigs.k8s.io/docs/user/rootless/
error: recipe `spike-stackable-run` failed with exit code 1
```

De user-manager delegeert de controllers `cpu`, `io`, `memory` en `pids`, zonder `cpuset`.
Gemeten op 24 december 2026 op de host (niet in het opgeslagen log) toont `systemctl show user@1000.service` `Delegate=yes` met `DelegateControllers=cpu io memory pids`.
Ook gemeten op 24 december 2026 meldt `docker info` via Podman `CPUShares=false`, `CPUSet=false`, `MemoryLimit=true` en `PidsLimit=true`.
kind ziet dan geen ondersteuning voor CPU-shares en stopt met de melding hierboven.
De controller `cpu` staat wel in de lijst, terwijl Podman geen CPU-shares meldt.
Of de drop-in uit [Hostinstelling voor een herhaling](#hostinstelling-voor-een-herhaling) alleen genoeg is, toont pas de controle van `cgroup.controllers` en `docker info` na de herstart.

Een geslaagde run van de stap `failover` geeft deze uitkomst.
`RESULT messages-during-outage` is dan `messages-before` plus 3, terwijl één broker stilstaat.
`RESULT messages-after-restart` is gelijk aan `messages-during-outage`, en `RESULT isr-after-restart` heeft weer drie brokers.
Een fout geeft `RESULT failover-error <stap> <laatste regel van stderr>`, en die regel is dan de foutmelding voor het issue.

Deze delen zijn nog niet live bewezen.

- De naam en poort van de bootstrap-Service `spike-kafka-broker-default-bootstrap:9092`, afgeleid van het TLS-voorbeeld in de documentatie.
- De conditie `Available` op `kafkacluster/spike-kafka`.
- Het pad `/stackable/kafka/bin/` en de container `kafka` in de broker-pods.
- Het opzoeken van de broker bij een `node.id` via `/stackable/config/*.properties`.
- De uitvoer van `kafka-topics.sh --describe` die het script leest, en het label `app.kubernetes.io/instance=spike-kafka` op de pods.
- Of de ISR binnen 300 seconden na `docker start` weer drie brokers heeft.

Op papier past de opzet bij release 26.11.
Volgens [de release notes](https://docs.stackable.tech/home/stable/release-notes/) (opgehaald op 24 december 2026) is KRaft niet langer experimenteel.
Kafka 4.3.1 is nieuw in 26.11, en 4.2.1 is verouderd.
Release 26.11 voegt ook de resource `KafkaTopic` toe, zodat topics als resource in git kunnen staan.
De controllers van KRaft draaien in 26.11 de OPA-autorisatie, en een upgrade van de operator vraagt eerst uitgebreide Rego-regels.
Na die upgrade moet een beheerder de StatefulSets van de controllers één keer verwijderen.

## Vraag 2: Debezium naast Kafka van Stackable

Deze vraag faalt op deze host, om dezelfde reden als vraag 1, want de stap `chain` draait pas na `up`.

De opzet volgt de keuze op het issue, met Debezium in Kafka Connect in een eigen image.
Stackable heeft geen operator voor Kafka Connect, dus Connect is een gewone Deployment naast de `KafkaCluster`.
De image staat in `spikes/stackable/connect/Dockerfile`.
Hij gebruikt `dhi.io/kafka:4.4.0` en dezelfde Debezium-versie en checksum als `deploy/docker/hhs-kafka-connect/Dockerfile` van de demo.
`spikes/stackable/connect/connect.sh` maakt de topics, start de worker en zet de connector met `rest.sh` van de demo.

De keten loopt van een bron-Postgres 18 met `wal_level=logical` via Debezium in Kafka Connect naar het topic `stackable.public.employee` op Kafka van Stackable.
De bron laadt `spikes/schema-registry/sql/source.sql` met `psql`, dezelfde data als #166.
Een geslaagde run geeft `RESULT chain-messages 3` of meer, voor de drie rijen in `employee`.
Debezium Server is niet geprobeerd, want het issue koos Kafka Connect.

Deze delen zijn nog niet live bewezen.

- `psql` in de image `dhi.io/postgres` over de lokale socket.
- Het laden van de tags `localhost/stackable-spike/*` in de kind-nodes via `kind load image-archive`.
- De readiness-probe van Connect via `rest.sh`, en `publication.autocreate.mode=filtered`.
- De client van Kafka 4.4.0 tegen brokers van 4.3.1.

De spike draait Kafka zonder TLS en zonder authenticatie.
Volgens [de pagina over beveiliging van Kafka](https://docs.stackable.tech/home/stable/kafka/usage-guide/security/) (opgehaald op 24 december 2026) kent de operator voor clients alleen TLS-certificaten en Kerberos.
De clients van de demo gebruiken nu SASL `PLAIN`, dus bij Stackable wijzigen ze naar mTLS.
Die wijziging is dezelfde als bij de managed Kafka van OVHcloud, en #165 toonde dat Debezium, Python met `confluent-kafka` en Camel met mTLS werken.

## Vraag 3: Trino op Iceberg via Lakekeeper op OVHcloud

Deze vraag faalt op deze host, om dezelfde reden als vraag 1.

De opzet heeft een `TrinoCluster` met één coordinator en één worker, zonder TLS.
De `TrinoCatalog` `iceberg` gebruikt het veld `catalog.rest`, dat nieuw is in 26.11, met Lakekeeper op `lakekeeper.stackable-spike.svc:8181/catalog`.
De S3-sleutels komen via de SecretClass `spike-s3` met de backend `k8sSearch`.
Faalt die catalogus, dan probeert de stap de generieke connector met `connectorName: iceberg` en `iceberg.catalog.type=rest`.
De stap maakt een schema en een tabel met drie rijen, en telt de rijen.
Een geslaagde run geeft `RESULT trino-rows 3`, en anders `RESULT trino-error` met de laatste regel van stderr.
`RESULT trino-catalog-kind` zegt welke catalogus werkte, `iceberg` of `generic`.

Eén omweg is nu al bekend.
De [pagina van de Trino-operator](https://docs.stackable.tech/home/stable/trino/) (opgehaald op 24 december 2026) noemt voor 26.11 de versies 483, 481 als verouderd en 477 als LTS.
De eerste opzet gebruikte versie 479, en die staat daar niet bij.
`trino.yaml` pint daarom nu `productVersion` 483, en 477 is de LTS-versie.

Deze delen zijn nog niet live bewezen.

- De warehouse via `configOverrides` met de sleutel `iceberg.rest-catalog.warehouse`, want het veld `rest.warehouse` bestaat niet in de CRD van 26.11, en het veld `region` van de S3-verbinding.
- Het blok `tls` met `webPki` voor de S3-verbinding, zodat Trino geen gewone HTTP naar OVHcloud praat.
- De vervanging van de pods van Trino bij de omschakeling naar de generieke catalogus.
- `tls.serverSecretClass: null` en `tls.internalSecretClass: null` voor Trino zonder TLS op poort 8080.
- Het pad van de CLI `/stackable/trino-cli/trino-cli-executable.jar` in de coordinator.
- De SecretClass `spike-s3` met de Secret `spike-s3-class` en de sleutels `accessKey` en `secretKey`.
- De generieke catalogus zet `s3.path-style-access=true`, terwijl de warehouse `path-style-access: false` heeft.

Op papier werkt de combinatie, want #226 las met Trino 479 en 484 Iceberg-tabellen via Lakekeeper v0.15.3 in dezelfde bucket op OVHcloud.
Trino gebruikte daar een eigen S3-sleutel met `iceberg.rest-catalog.vended-credentials-enabled=false`.
Stackable voegt daaraan de resources `TrinoCluster` en `TrinoCatalog` toe, in plaats van de configuratiebestanden uit `spikes/trino-cube/`.
Stackable noemt geen DuckLake-catalogus voor Trino, dus Trino leest bij Stackable alleen tabellen in Iceberg.
De DuckLake-tabellen van de demo blijven daarmee bij DuckDB, en de route met Trino vraagt dat de HR-keten op Iceberg draait, zoals #226 al vond.

## Vraag 4: Dagster naast Stackable, of Airflow als terugval

Deze vraag is op papier beantwoord.

Stackable heeft geen operator voor Dagster.
Dagster draait dan naast de operators met zijn eigen Helm-chart, zoals nu in de chart van SRDP, met de webserver, de daemon, de user-code-server en Postgres.
De operators van Stackable beheren hun eigen resources, en Dagster deelt met hen alleen het cluster.
Dagster bereikt Kafka en Trino van Stackable via hun Services, en DuckLake en de opslag blijven zoals nu.

De [pagina van de Airflow-operator](https://docs.stackable.tech/home/stable/airflow/) (opgehaald op 24 december 2026) noemt Airflow 3.3.2, 3.2.2 als verouderd en 3.0.6 als LTS.
De operator kent de Celery-executor en de Kubernetes-executor, en Airflow vraagt een SQL-database voor zijn metadata.
Volgens [de pagina over beveiliging van Airflow](https://docs.stackable.tech/home/stable/airflow/usage-guide/security/) ondersteunt Airflow op Stackable voor OIDC alleen Keycloak.
Bij LDAP en OIDC krijgen alle gebruikers dezelfde rol uit `userRegistrationRole`, en rollen per groep kan alleen via OPA.

Airflow is een reële terugval als Dagster van licentie verandert, met een Europese partij achter de operator.
De omweg is groot.
De pijplijnen van de demo zijn assets van Dagster met de IO-manager voor DuckLake, en die moeten om naar DAG's van Airflow.
Dat geldt ook voor Kestra in [de keuzelijst](../reference/keuzes-nu-en-later.md).
De spike toetste niet hoeveel van de code van de assets mee kan.
Een login via Zitadel kan bij Airflow alleen met Keycloak ertussen of met LDAP, en dat is niet getest.
De keuzelijst noemt als eerste terugval een fork van Dagster, als die er komt.

## Vraag 5: Zitadel en de secret-operator tegenover External Secrets

Deze vraag is op papier beantwoord.

Stackable regelt de login met de resource `AuthenticationClass`.
Volgens [de pagina over authenticatie](https://docs.stackable.tech/home/stable/concepts/authentication/) (opgehaald op 24 december 2026) zijn er providers voor LDAP, OIDC, TLS, Kerberos en statische gebruikers.
De OIDC-provider heeft de velden `hostname`, `port`, `rootPath`, `scopes`, `principalClaim`, `providerHint` en `tls`.
De documentatie toont Keycloak als voorbeeld, en noemt het "an OIDC provider like Keycloak".

Per product verschilt wat werkt.

- Trino accepteert een OIDC-provider en vraagt TLS op Trino en een Secret met `clientId` en `clientSecret`, volgens [de pagina over beveiliging van Trino](https://docs.stackable.tech/home/stable/trino/usage-guide/security/).
  Zitadel past daar op papier, en dat is niet getest.
- Airflow en Superset ondersteunen voor OIDC alleen Keycloak, volgens hun pagina's over beveiliging.
  Zitadel kan daar alleen met Keycloak ertussen, en dan komt er een product bij.
- Kafka kent voor clients alleen TLS en Kerberos, dus Zitadel speelt bij Kafka geen rol.

De secret-operator maakt en koppelt geheimen voor de pods van Stackable.
Volgens [de pagina over SecretClass](https://docs.stackable.tech/home/stable/secret-operator/secretclass/) (opgehaald op 24 december 2026) heeft hij vier backends.

- `autoTls` maakt TLS-certificaten met een eigen of een gegeven CA.
- `certManager` haalt TLS-certificaten bij een cert-manager die al draait.
- `k8sSearch` koppelt bestaande Kubernetes-Secrets met het label `secrets.stackable.tech/class`.
- `kerberosKeytab` maakt keytabs voor een Kerberos-realm.

De secret-operator heeft geen backend voor een externe kluis, zoals OpenBao of Secret Manager van OVHcloud.
External Secrets uit pad C leest Secret Manager van OVHcloud en schrijft gewone Kubernetes-Secrets (`docs/06-deployment.md`, ADR 0021).
De twee vullen elkaar dus aan.
External Secrets brengt het geheim in het cluster, en een ExternalSecret kan het label van de SecretClass op de Secret zetten, zodat `k8sSearch` hem koppelt.
De spike gebruikt dat patroon met de Secret `spike-s3-class`, die `kubectl` maakt en labelt in plaats van External Secrets.
Resources die direct een Secret noemen, zoals `clientCredentialsSecret` van Trino, vult External Secrets zoals nu.
De combinatie met External Secrets is niet getest.

## Vraag 6: herkomst en spiegelen van de images

Deze vraag is op papier beantwoord.

De operators en de productimages komen van `oci.stackable.tech`, in het project `sdp`, en de Helm-charts van `oci://oci.stackable.tech/sdp-charts/`.
Volgens de release notes (opgehaald op 24 december 2026) publiceert Stackable sinds 26.7 ook alle artefacten op `quay.io/stackable`.
Spiegelen kan.
[De handleiding voor een omgeving zonder internet](https://docs.stackable.tech/home/stable/guides/running-stackable-in-an-airgapped-environment/) noemt drie manieren.

- Spiegel de nodige images naar een eigen registry, met de lijst uit `oci.stackable.tech/api/v2.0/projects/sdp`.
- Zet een pull-through cache, met de registry `distribution` als voorbeeld.
- Breng de images offline over met `docker save` en `ctr images import`, en de charts met `helm template`.

Een product wijst naar de spiegel met `spec.image.repo`, als de spiegel dezelfde namen en tags heeft, volgens [de pagina over de keuze van images](https://docs.stackable.tech/home/stable/concepts/product-image-selection/).
`spec.image.custom` noemt een volledige eigen image.
Sinds 26.7 kiest een operator de registry van de productimages op basis van waar hij vandaan is geïnstalleerd, via `--image-repository`.
De Helm-waarde `image.repository` bevat sinds 26.7 de naam van de operator niet meer, bijvoorbeeld `oci.stackable.tech/sdp`.
De documentatie heeft handleidingen voor het controleren van SBOM's en handtekeningen van images, en die zijn in deze spike niet gelezen.

De images van Stackable botsen met een regel van dit platform.
Elke runtime-image moet op een geharde basis van `dhi.io` staan, gepind op digest.
De productimages van Stackable zijn eigen builds van Stackable, en `dhi.io` heeft ze niet.
Een platform op Stackable vraagt dus een uitzondering op die regel of eigen builds, en geen van beide is onderzocht.
De spike pint de charts op de release 26.11.0, en de eigen images voor Connect en Postgres op digest van `dhi.io`.

## Vraag 7: geheugen, beheer en ondersteuning

Deze vraag is op papier beantwoord, want de stap `memory` draaide niet en er zijn geen `MEMORY`-regels.
Een run print per kind-node één regel `MEMORY <node> <gebruik>` uit `docker stats --no-stream`, en de pods per node.

Uit andere spikes zijn deze getallen bekend.

- Trino met één coordinator en één worker gebruikte 1,3 tot 1,4 GiB in rust en 4,5 tot 5,4 GiB na belasting, met `-Xmx2G` per node (#226).
- Lakekeeper gebruikte ongeveer 40 MiB en zijn Postgres ongeveer 150 MiB (#226).
- Apicurio gebruikte 527 tot 546 MiB met opslag in Postgres (#166).

Het geheugen van Kafka met drie brokers en drie controllers is nergens in deze repository gemeten, want #165 mat de managed Kafka.

De prijzen komen uit [de notitie van #165](2026-12-23-managed-kafka-ovhcloud.md), zonder btw en met 730 uur per maand.

| Opzet | Per maand | Bron |
|:---|---:|:---|
| Managed Kafka van OVHcloud, `production` met 3 nodes `b3-8` in RBX | € 609,26 | gemeten in #165 |
| Dezelfde managed Kafka met de kleinste managed Connect | € 755,92 | #165 |
| Eigen cluster met 3 nodes `b3-8` en 300 GB schijf op MKS `free` | € 138,19 | op papier in #165, met Strimzi |
| Hetzelfde op MKS `standard` | € 203,89 | op papier in #165, met Strimzi |

De operators van Stackable kosten geen licentie.
Volgens [de pagina met plannen](https://stackable.tech/en/plans/) (opgehaald op 24 december 2026) vallen de operators onder OSL-3.0 en de meegeleverde producten onder Apache 2.0.
Een eigen cluster met Stackable kost op papier dus dezelfde nodes als het cluster met Strimzi uit #165, plus de pods van de operators.
De ondersteuning kent vier plannen.

- Community is gratis, met hulp van de gemeenschap en zonder SLA.
- Basic geeft een eigen ticketsysteem in Jira.
- Business geeft een servicedesk van maandag tot en met vrijdag van 9 tot 18 uur, met een reactie binnen 2 uur.
- Business+ geeft een servicedesk die 24 uur per dag en 7 dagen per week bereikbaar is, met een reactie binnen 2 uur.

De pagina noemt voor de betaalde plannen geen prijs, alleen "Contact Us".
Dezelfde pagina noemt een Managed Data Lakehouse vanaf € 449 per maand, en dat aanbod is niet onderzocht.

Bij een eigen cluster neemt het team het beheer over dat OVHcloud bij de managed Kafka doet.
Volgens de release notes brengt Stackable elke vier maanden een release uit, van 25.3 tot en met 26.11.
Elke release ondersteunt een eigen reeks Kubernetes-versies, bij 26.11 van 1.33 tot en met 1.37.
Elke release laat ook oude productversies vallen, zoals Trino 479 in vraag 3.
Een upgrade kan handwerk vragen, zoals de Rego-regels en de StatefulSets van de controllers in vraag 1.

## Wat werkt, wat een omweg vraagt en wat faalt

| Vraag | Uitkomst | Toelichting |
|:---|:---|:---|
| 1. Kafka en uitval van een node | faalt op deze host | kind maakt geen rootless cluster zonder CPU-shares, en de user-manager delegeert geen `cpuset` |
| 2. Debezium ernaast | faalt op deze host | Dezelfde oorzaak. De keten met Kafka Connect in een eigen image staat klaar. Clients moeten van SASL `PLAIN` naar mTLS |
| 3. Trino op Iceberg | faalt op deze host, met een omweg | Dezelfde oorzaak. `productVersion` 479 stond niet in de lijst en is nu 483 |
| 4. Dagster of Airflow | werkt op papier, met een omweg voor Airflow | Dagster draait ernaast. Airflow vraagt herschreven pijplijnen en voor OIDC Keycloak |
| 5. Zitadel en secrets | omweg | Zitadel past op papier alleen bij Trino. De secret-operator haalt geen geheim uit een kluis en vraagt External Secrets ervoor |
| 6. Images | werkt op papier, met een omweg | Spiegelen kan met `spec.image.repo`. De images staan niet op `dhi.io` |
| 7. Kosten | open | Geen meting van het geheugen. De ondersteuning heeft geen openbare prijs |

## Per onderdeel van onze stack

| Onderdeel | Bij Stackable | Toelichting |
|:---|:---|:---|
| Kafka | neemt over | De `KafkaCluster` met KRaft vervangt de Kafka-container van de demo. Onbewezen in deze spike, zie vraag 1 |
| Kafka Connect met Debezium | blijft ernaast | Stackable heeft geen operator voor Connect. De eigen image draait als Deployment |
| Trino | neemt over | De demo heeft geen Trino. Komt Trino er, zoals #226 voor later noemt, dan levert Stackable de operator |
| Lakekeeper | blijft ernaast | Stackable heeft geen operator voor Lakekeeper. Trino van Stackable leest hem via `catalog.rest` |
| Dagster | blijft ernaast | Draait met zijn eigen Helm-chart. Airflow van Stackable is een terugval met een grote omweg |
| DuckDB en DuckLake | blijft ernaast | Stackable kent geen DuckLake, en DuckDB draait in de code van Dagster en de API |
| Superset of Streamlit | blijft ernaast | De demo gebruikt Streamlit. Stackable heeft een operator voor Superset, en die ondersteunt voor OIDC alleen Keycloak |
| Zitadel | blijft ernaast | Stackable heeft geen inlogdienst. Een `AuthenticationClass` wijst naar Zitadel |
| Garage of OVHcloud-opslag | blijft ernaast | Stackable heeft geen opslag. De producten lezen de bucket met een SecretClass |
| PostgreSQL | blijft ernaast | Stackable heeft geen operator voor PostgreSQL, en Airflow en Lakekeeper hebben er een nodig |
| Apicurio | blijft ernaast | Stackable heeft geen schema registry. #166 adviseert Apicurio op het integratiecluster |
| Strimzi uit vraag 5 van #165 | vervalt | Met de operator voor Kafka van Stackable is een tweede operator voor Kafka niet nodig |

## Opruimen

`just spike-stackable-down` verwijdert het spike-cluster, de lokale tags van de images voor Connect en Postgres en de archieven in `.data/stackable-spike/`.
Daarna leegt `spikes/stackable/clean.py` de prefix `stackable-spike/` in de bucket, en het weigert elke andere prefix.
Tot slot verwijdert het recept het secret-bestand en de kubeconfig, ook als het legen faalt, en geeft het de exitcode van het legen terug.

Het recept draaide op 24 december 2026 zonder cluster, met exitcode 0.

```text
Deleting cluster "srdp-stackable-spike" ...
Error response from daemon: failed to find image localhost/stackable-spike/connect:dev: ... image not known
Error response from daemon: failed to find image localhost/stackable-spike/postgres:18-alpine: ... image not known
deleted 0 objects under stackable-spike/
```

Daarna stond er geen bestand `stackable-spike.*` meer in `~/.config/srdp-hhs/`.
De bucket van #94 zelf blijft staan, en de prefix `stackable-spike/` is leeg.
De mislukte `up` maakte geen cluster.
De log `.data/stackable-spike/up.log` blijft staan als bewijs, buiten git.

## Samenvatting en advies

1. Kafka van Stackable met drie nodes en de uitval van één node zijn niet getest.
   kind faalt op de Beelink met `requires setting systemd property "Delegate=yes"`, omdat de user-manager geen `cpuset` delegeert en Podman geen CPU-shares meldt (vraag 1).
2. Debezium in Kafka Connect met een eigen image staat klaar naast Kafka van Stackable, en is om dezelfde reden niet getest.
   De clients moeten bij Stackable van SASL `PLAIN` naar mTLS (vraag 2).
3. Trino van Stackable op Iceberg via Lakekeeper is niet getest.
   Op papier werkt het via `catalog.rest` uit 26.11, en #226 toonde dezelfde combinatie zonder Stackable.
   `productVersion` 479 stond niet in de lijst van 26.11 en is nu 483 (vraag 3).
4. Dagster draait naast Stackable met zijn eigen chart.
   Airflow van Stackable is een reële terugval, met herschreven pijplijnen en voor OIDC alleen Keycloak (vraag 4).
5. Zitadel past op papier als OIDC-provider voor Trino, en Airflow en Superset ondersteunen alleen Keycloak.
   De secret-operator koppelt geheimen in het cluster, en External Secrets blijft nodig om ze uit Secret Manager te halen (vraag 5).
6. De images komen van `oci.stackable.tech` en `quay.io/stackable`, en spiegelen kan met `spec.image.repo`.
   Ze staan niet op `dhi.io`, dus de regel voor geharde images vraagt een uitzondering of eigen builds (vraag 6).
7. Het geheugen van de spike is niet gemeten.
   Een eigen cluster kost op papier € 138 tot € 204 per maand aan nodes, tegen € 609 voor de managed Kafka, plus een ondersteuning van Stackable zonder openbare prijs (vraag 7).

### Advies

Maak Stackable niet de basis voor de richting "volledig Europees".
De maintainer besloot dat op 24 december 2026 na deze spike, zonder live run, en sloot daarom #390.
Een live run zou alleen beslissen tussen Stackable en Strimzi voor een eigen Kafka-cluster, en de redenen hieronder laten Stackable al eerder afvallen.

Stackable levert van onze stack alleen de operators voor Kafka en Trino, met daarnaast de secret-, listener- en commons-operator.
Dagster, DuckDB met DuckLake, Kafka Connect met Debezium, Lakekeeper, PostgreSQL, de opslag, Zitadel en Apicurio blijven eigen beheer.

Het bredere aanbod van Stackable, met Trino, Superset, OpenSearch en Airflow, voegt weinig toe.
Die onderdelen gaan wij deels zelf inbouwen en testen, en dan bouwen wij de kennis ervan zelf op.

De ondersteuning maakt het verdienmodel ingewikkelder.
Alles wat wij anders willen dan Stackable biedt, blijft onze ondersteuning, zoals Zitadel in plaats van Keycloak, geharde images op `dhi.io`, DuckLake en Dagster.
Een instelling krijgt dan twee loketten, en bij een storing moet eerst iemand uitzoeken of de fout in een operator of in onze integratie zit.
De CRD's en de configuratie van Stackable komen daarbij in onze chart, terwijl het contract maar een deel van de stack dekt.

Wat overblijft is het dagelijkse beheer van Kafka en Trino door een operator.
Voor Kafka doen de managed Kafka van OVHcloud of Strimzi dat ook.

Houd voor #105 het advies van #165 aan, de managed Kafka van OVHcloud met Debezium in een eigen Kafka Connect.
Die opzet is gemeten.
De keuze tussen de managed Kafka en een eigen cluster hangt aan de grens voor de maandprijs die de maintainer nog kiest.
Kiest de maintainer voor een eigen cluster, vergelijk dan Strimzi met de managed Kafka.
De mTLS-clients van #165 passen bij beide.

### Herhaling

Een live run staat niet gepland.
De bestanden in `spikes/stackable/` en de recepten blijven staan, zodat een herhaling mogelijk blijft.
Deze punten zijn niet live gemeten.

- De failover met de regels `messages-during-outage`, `messages-after-restart` en `isr-after-restart`.
- De keten met `chain-messages`.
- Trino op Iceberg met `trino-rows` en `trino-catalog-kind`.
- Het geheugen met de `MEMORY`-regels.
- Alle punten onder "nog niet live bewezen" bij vraag 1, 2 en 3.

Zet voor een herhaling `Delegate=yes` voor `user@.service`, zoals [Hostinstelling voor een herhaling](#hostinstelling-voor-een-herhaling) beschrijft, op een moment dat de demo-stack en de lopende runs mogen stoppen.
Zet `productVersion` van Trino op 483 of 477.
Draai dan `just spike-stackable-run` en `just spike-stackable-down`, en werk deze notitie en de rijen in de keuzelijst bij met de `RESULT`-regels.
