# Testrun op Scaleway met de integratielaag

## Doel

Dit draaiboek beschrijft de testrun van het platform op Scaleway, met het lakehouse en de integratielaag.
De run bouwt het lakehouse als verse installatie in `nl-ams`.
Daarna voegt hij de integratielaag toe aan hetzelfde Kapsule-cluster.
De integratielaag bestaat uit Kafka met Strimzi, Kafka Connect met Debezium, UC3, de SOAP-koppeling en Gravitee.
Voor een run met alleen het lakehouse sla je [Integratielaag toevoegen](#integratielaag-toevoegen) over.

Het lakehouse draaide op 24 december 2026 live op Scaleway ([notitie](../research/2026-12-24-testrun-scaleway-lakehouse.md)).
De integratielaag op Scaleway is alleen offline getest, met renders en stubs (#350).
De live run staat in issue #541.
Lees de stappen voor de integratielaag dus als nog niet bewezen op een echte omgeving.

De run kost geld zolang hij draait.
Breek de omgeving daarom dezelfde dag af.

## Wat de run bouwt

- Een state-bucket van OpenTofu, gemaakt door de bootstrap en als laatste verwijderd.
- Een VPC met een Private Network en een Public Gateway.
- Een Kapsule-cluster zonder publiek IP op de nodes.
- Een load balancer voor Traefik, gemaakt door de cloud controller.
- Een Managed Database for PostgreSQL zonder publiek endpoint (`public_exposition = false`).
- Een bucket voor DuckLake.
- Vijf secrets in Secret Manager.
- Drie IAM-applicaties voor de schrijver, de lezer en External Secrets.

De integratielaag voegt deze onderdelen toe.

- Extra nodes in de bestaande node pool, standaard tot vijf nodes.
- Logische replicatie op de Managed Database.
- Drie schijven van 20 GiB met StorageClass `sbs-default` voor de Kafka-brokers.
- De namespaces `kafka-profile` en `integration` in het cluster.

Het domein is `<ip>.sslip.io`, met het IP van de load balancer.
Traefik haalt zijn certificaat op met TLS-ALPN-01.
Issue #349 noemt HTTP-01.
OVHcloud gebruikt ook TLS-ALPN-01.
Flux leest de branch van de issue op GitHub.

## Voorbereiding

### Hulpmiddelen

Zorg dat deze programma's op de machine staan.

- `git`, `tofu`, `helm`, `kubectl`, `just`, `uv`, `jq` en `curl`
- `ssh-keygen`
- OpenSSL 3.2 of nieuwer, voor de sleutels van de SOAP-koppeling

### Project en rechten

Doe deze stappen eenmalig in de console van Scaleway.

1. Maak een Project voor de testrun, bijvoorbeeld `polder`.
2. Zet een billing alert van 200 euro op de Organization.
3. Maak een IAM-applicatie met de naam `platform-tofu`.
4. Maak een IAM-policy voor de applicatie.
5. Voeg de permission sets uit de volgende tabel toe als regels met het testproject als scope.
6. Voeg `IAMManager` toe als aparte regel met de Organization als scope.
7. Maak een API-sleutel voor de applicatie.
8. Kies het testproject als preferred Project van de sleutel.

| Dienst | Permission set |
|---|---|
| Kapsule | `KubernetesFullAccess` |
| VPC en Public Gateway | `VPCFullAccess`, `VPCGatewayFullAccess` |
| Private Network, dat niet in `VPCFullAccess` zit | `PrivateNetworksFullAccess` |
| Load Balancer | `LoadBalancersFullAccess` |
| Managed Databases | `RelationalDatabasesFullAccess` |
| Object Storage | `ObjectStorageFullAccess` |
| Secret Manager | `SecretManagerFullAccess` |
| IAM voor de drie applicaties van de stack | `IAMManager` |
| Block Storage lezen | `BlockStorageReadOnly` |
| IPAM lezen voor de database en de Public Gateway in het Private Network | `IPAMReadOnly` |

De maintainer controleert de namen van de sets met de lijst in de console van Scaleway.
De eerste `just scaleway-up` faalt op een ontbrekende set.
`IAMManager` werkt op het niveau van de Organization.
Met die set kan de sleutel zichzelf elk recht geven.
Verwijder de regel `IAMManager` na de run.

Zonder `BlockStorageReadOnly` eindigt de controle op restanten van `just scaleway-down` altijd met code 1.
Zonder het preferred Project leest de telling van buckets het verkeerde Project.

### Secretbestand

Maak het secretbestand.

```bash
mkdir -p ~/.config/platform
cp deploy/opentofu/scaleway/scaleway.secrets.example ~/.config/platform/scaleway.secrets
chmod 600 ~/.config/platform/scaleway.secrets
```

Vul in het bestand deze vijf sleutels.

| Sleutel | Inhoud |
|---|---|
| `SCW_ACCESS_KEY` | Access key van `platform-tofu`. |
| `SCW_SECRET_KEY` | Secret key van `platform-tofu`. |
| `SCW_DEFAULT_ORGANIZATION_ID` | ID van de Organization. |
| `SCW_DEFAULT_PROJECT_ID` | ID van het testproject. |
| `SRDP_BILLING_ALERT` | `set`, nadat de billing alert van 200 euro bestaat. |

Zet `SRDP_BILLING_ALERT=set` pas na de billing alert.
`just scaleway-up` en `just scaleway-integration-up` weigeren te starten zonder die regel.
Zet nooit een secret in de chat, een commit of een issue.

### Nodes en quotum

Een nieuwe Organization heeft een quotum per type node.
Zonder geverifieerde identiteit is het quotum 0 voor `PRO2-S` en 5 voor `DEV1-L`.
De stack start daarom met drie nodes `DEV1-L` en schaalt tot vijf.
Met de integratielaag vraagt de stack standaard vijf nodes.
Vijf nodes `DEV1-L` gebruiken het hele quotum.
De live run van #541 moet uitwijzen of alles op vijf nodes `DEV1-L` past.

Voor grotere nodes doe je deze stappen vóór `just scaleway-up`.

1. Verifieer de identiteit in de console.
2. Controleer of het quotum voor `PRO2-S` minstens 3 is.
3. Zet deze regels in `~/.config/platform/scaleway.secrets`.

```bash
TF_VAR_node_type=PRO2-S
TF_VAR_integration_node_count=3
```

`TF_VAR_integration_node_count` accepteert 3 tot en met 5.
Elke Kafka-broker vraagt een eigen node, en de pool schaalt tot vijf nodes.
Kies een type met x86_64, want de image van Marquez heeft geen arm64-versie.
Zet `TF_VAR_integration_enabled` niet, want die regel heeft geen effect.
Alleen het bestand `~/.config/platform/scaleway-integration.on` zet de integratielaag aan.
`just scaleway-integration-up` maakt dat bestand.

## Omgeving starten

Push eerst de branch.
Flux leest de branch op GitHub.
`just scaleway-up` stopt als `HEAD` afwijkt van de branch op origin.

```bash
git push -u origin HEAD
just scaleway-up
```

Het recept doet deze stappen.

1. Het maakt de state-bucket met de bootstrap.
2. Het maakt de stack met OpenTofu.
3. Het wacht op zeven ExternalSecrets in de namespace `srdp`.
4. Het maakt de gegenereerde secrets met `local_secrets.py`.
5. Het start de HelmRelease `srdp` opnieuw en wacht tot hij `Ready` is.
6. Het wacht op een geldig certificaat voor `auth.<domein>`.
7. Het maakt de OIDC-instellingen en de serviceaccounts.
8. Het toont het domein, de versies en de revisie van `flux2-sync`.

Het recept schrijft deze bestanden in `~/.config/platform/`.

| Bestand | Inhoud |
|---|---|
| `scaleway-bootstrap.tfstate` | State van de bootstrap. |
| `scaleway-backend.hcl` | Backend van de stack. |
| `kubeconfig-scaleway.yaml` | Kubeconfig van het cluster. |
| `scaleway/zitadel-service-accounts-kind.secrets` | Client-ID en secret van de serviceaccounts. |

De ACL van de Kubernetes-API laat het IP van de operator en het IP van de Public Gateway toe.
Bij een tweede run staat de ACL al in de state.
Het recept zet de ACL dan eerst op het huidige publieke IP, met `tofu apply -target=scaleway_k8s_acl.srdp`.
Die stap roept de Kubernetes-API niet aan.
De variabele `operator_cidr` is optioneel.
Draai `tofu apply` nooit met de hand zonder `TF_VAR_operator_cidr`.
De regel van de operator verdwijnt dan uit de ACL.

## Integratielaag toevoegen

Push eerst de branch, want het recept stopt als `HEAD` afwijkt van de branch op origin.

```bash
just scaleway-integration-up
```

Het recept doet deze stappen.

1. Het controleert de billing alert, de kubeconfig, de branch op origin en het domein in de state.
2. Het controleert de client van UC3 in het bestand met serviceaccounts, `ssh-keygen` en de versie van OpenSSL.
3. Het maakt het bestand `~/.config/platform/scaleway-integration.on`.
4. Het verhoogt het minimum van de node pool en zet logische replicatie aan op de Managed Database.
5. Het vult de Secrets `srdp-hr-source`, `srdp-gravitee` en `srdp-uc3` aan met `local_secrets.py`.
6. Het maakt de databaserol `hr_cdc` met de Job `hr-cdc-role`.
7. Het installeert Strimzi en Kafka in de namespace `kafka-profile`.
8. Het kopieert de certificaten en wachtwoorden met External Secrets naar de clients.
9. Het maakt de Secrets van UC3 en SOAP in de namespace `integration`.
10. Het installeert Gravitee.
11. Het publiceert de brontabellen voor Debezium met `seed cdc-publication`.
12. Het installeert de `integration-chart` met platformversie `0.1.0-rc.14`.
13. Het wacht tot de connector van Debezium draait.
14. Het wist de oude CDC-tabellen in het lakehouse en herstart `hr`.

Faalt een controle in stap 1 of 2, dan stopt het recept voordat er iets verandert in de omgeving.
Het bestand `scaleway-integration.on` zorgt dat een latere `just scaleway-up` de integratielaag aan laat staan.

Controleer daarna het aantal nodes.

```bash
kubectl --kubeconfig ~/.config/platform/kubeconfig-scaleway.yaml get nodes
```

De lijst moet vijf nodes tonen, of het aantal uit `TF_VAR_integration_node_count`.
De provider van Scaleway negeert een nieuwe `size` op een bestaande pool met autoscaling.
Alleen `min_size` verandert dus.
De live run van #541 moet uitwijzen of Kapsule de pool dan meteen vergroot.
Controleer de pool in de console van Scaleway als er nodes ontbreken.

Stopt het recept na stap 3, dan waarschuwt het dat de extra nodes aan kunnen staan en geld kosten.
Herstel de fout en draai het recept opnieuw, of breek de omgeving af met `just scaleway-down`.
Een tweede run is veilig.
Na een testset die tussen `seed reset` en `seed init` stopte, faalt het recept bij `seed cdc-publication`.
Volg dan eerst [Na een afgebroken testset](#na-een-afgebroken-testset).

## Testset draaien

De testset wist de demodata, zoals [Wat de set wist](testset-cloudrun.md#wat-de-set-wist) beschrijft.
Draai haar alleen tegen deze testomgeving.

Draai dit commando voor een omgeving met alleen het lakehouse.

```bash
just scaleway-testset
```

Draai dit commando voor een omgeving met de integratielaag.

```bash
just scaleway-testset integratie
```

Het profiel `integratie` draait ook alle controles van `lakehouse`.
Het recept leest het domein uit de state en het project-ID uit de ConfigMap `srdp-oeapi`.
Het zet de ACL van de Kubernetes-API eerst op het huidige publieke IP.
Tot aan de volgende kop geldt alles alleen voor het profiel `integratie`.
Dit profiel vraagt in `scaleway_platform_version` een release met #516, want de toegangscontrole van Kafka draait met het image van `hr` uit die release.
De huidige waarde `0.1.0-rc.14` heeft de controle met mTLS.
Met een oudere release wordt de testset rood bij `test_kafka_access_rules` en stopt ze daar.
De gateway heeft op Scaleway geen publieke route (#444).
Het recept opent daarom een port-forward op poort 18082 van de eigen machine.
Zorg dat die poort vrij is.
Na een groene set stuurt het recept één SOAP-bericht en controleert het of dat bericht op Kafka staat.

Twee controles slaan zich over op Scaleway.
Een daarvan is de controle van de monitoring, want die staat uit op Scaleway.
[Profiel integratie](testset-cloudrun.md#profiel-integratie) noemt per controle de reden.

### Na een afgebroken testset

Stopt de testset tussen `seed reset` en `seed init`, dan zijn de tabellen van de HR-bron weg.

1. Neem de twee herstelcommando's over uit [het draaiboek voor Azure](testrun-azure.md#na-een-afgebroken-testset).
2. Vervang de kubeconfig in beide commando's door `~/.config/platform/kubeconfig-scaleway.yaml`.
3. Draai beide commando's in dezelfde volgorde.
4. Draai `just scaleway-testset integratie` opnieuw.

## Omgeving afbreken

Maak eerst de demo-video, zoals de sectie "Demo-video van de run" in `docs/demo/testset-cloudrun.md` beschrijft.

`just scaleway-down` zet de ACL van de Kubernetes-API eerst op het huidige publieke IP.
Het recept werkt dus ook vanaf een ander IP dan `just scaleway-up`.
Zonder antwoord van `api.ipify.org` blijft de ACL zoals hij is.
Draai het recept dan vanaf hetzelfde publieke IP als `just scaleway-up`.

```bash
just scaleway-down
```

Het recept doet deze stappen.

1. Het zet de ACL op het huidige publieke IP.
2. Het pauzeert de Kustomization `apps`, zodat Flux niets terugbrengt.
3. Het verwijdert de integratielaag en wacht tot de schijven van Kafka weg zijn.
4. Het verwijdert de Service `srdp-traefik`, zodat de load balancer verdwijnt.
5. Het verwijdert de HelmRelease, de jobs, de ExternalSecrets en de PVC's.
6. Het draait `tofu destroy` voor de stack en daarna voor de bootstrap.
7. Het telt wat er nog in de regio en de zone van de stack staat.

Stap 3 kijkt niet naar het bestand `scaleway-integration.on`.
Mislukt stap 3, dan geeft het recept een waarschuwing en gaat het door.
De telling in stap 7 laat zien of er dan een schijf achterblijft.
`tofu destroy` verwijdert de databaseserver, en daarmee ook het replicatieslot van Debezium.
Na een geslaagde destroy van de stack verwijdert het recept `scaleway-integration.on` en `scaleway/zitadel-service-accounts-kind.secrets`.

De uitvoer eindigt met een regel per soort object.
Code 0 betekent dat het Project leeg is.
Na een schone destroy verwijdert het recept ook `scaleway-backend.hcl`, `kubeconfig-scaleway.yaml` en de state van de bootstrap.
Code 1 betekent een restant of een mislukte destroy.
Een vraag aan de API zonder antwoord telt ook als restant.
Een antwoord met een andere code dan HTTP 200 toont die code.
Draai het recept dan opnieuw.
Zoek een restant dat blijft in de console van Scaleway.
Verwijder het daar.

## Na de run

1. Verwijder de regel `IAMManager` uit de policy.
2. Laat de applicatie `platform-tofu`, haar API-sleutel en `~/.config/platform/scaleway.secrets` staan voor de volgende run.
3. Noteer het domein, de versie van Kubernetes, de versie van PostgreSQL en de revisie van `flux2-sync` in het issue.

Zet `IAMManager` vóór de volgende run terug op de policy.

## Verschillen met OVHcloud

| Onderwerp | OVHcloud (pad C) | Scaleway (deze run) |
|---|---|---|
| Ingang | NodePort met Floating IP | LoadBalancer van de cloud controller |
| Domein | Gedelegeerde zone | `sslip.io` |
| DNS | external-dns | Geen external-dns |
| Traefik | Operator-Traefik | Geen operator-Traefik |
| Secrets | Alle secrets via ExternalSecrets, OKMS-token | Zeven ExternalSecrets, waarvan `srdp-ducklake-s3-cbs-example` en `srdp-ducklake-s3-hr` de schrijfsleutel lezen, en Secret Manager met een IAM-applicatie |
| ClusterSecretStore | Voor alle namespaces | Alleen voor de namespace `srdp` |
| Beheerrol van PostgreSQL | `avnadmin` | `srdp_admin` zonder superuser, met `createrole_self_grant` voor de setup-job |
| API-sleutels | Geen IAM-sleutels | Einddatum van een jaar, die de stack negeert |

## Koppelingen van de integratielaag

De tabel noemt per koppeling het adres, de login en de bron van het certificaat op Scaleway.
De laatste kolom noemt het verschil met dev bij OVHcloud.
De tabel beschrijft de code en is alleen offline getest.
De kolommen voor Compose en OVHcloud staan in [het draaiboek voor Azure](testrun-azure.md#koppelingen-per-omgeving).

Deze afkortingen staan in de tabel.

- **OKMS** is de secret manager van OVHcloud, die External Secrets uitleest.
- **Bootstrap Scaleway** is `srdp-kafka-kafka-bootstrap.kafka-profile.svc:9093`.
- **Cluster-CA** is de CA van Strimzi uit het Secret `srdp-kafka-cluster-ca-cert`, die de brokers ondertekent.
- **Postgres-host** is de Managed Database op het Private Network, uit het Secret `srdp-chart-values` of `integration-db`.
- **Database-CA** is de CA `postgres-ca` uit Secret Manager.

| Koppeling | Scaleway | Anders dan op OVHcloud |
|---|---|---|
| Debezium naar de HR-bron | Postgres-host. Rol `hr_cdc` uit de Job `hr-cdc-role`, met het wachtwoord uit het Secret `srdp-hr-source`. Logische replicatie komt uit `settings` in OpenTofu. `verify-full` met de Database-CA. | De rol komt uit een Job in plaats van OpenTofu. Het wachtwoord ontstaat in het cluster in plaats van in OKMS. |
| Kafka Connect naar Kafka | Bootstrap Scaleway. mTLS met Secret `kafka-cdc-connect`. Cluster-CA, en een clientcertificaat van Strimzi. | Kafka draait met Strimzi in het cluster in plaats van als managed dienst. Het certificaat komt van Strimzi in plaats van OKMS. |
| Dagster naar Kafka, CDC lezen | Bootstrap Scaleway. mTLS met Secret `kafka-cdc-reader`. Cluster-CA, en een clientcertificaat van Strimzi. | Zelfde verschil als bij Kafka Connect. |
| Dagster naar Kafka, gold-events schrijven | Bootstrap Scaleway. mTLS met Secret `kafka-publisher`. Cluster-CA, en een clientcertificaat van Strimzi. | Zelfde verschil als bij Kafka Connect. |
| Dagster naar Kafka, leveringen van UC3 lezen | Bootstrap Scaleway. mTLS met Secret `kafka-lineage`. Cluster-CA, en een clientcertificaat van Strimzi. | Zelfde verschil als bij Kafka Connect. |
| Camel SOAP naar Kafka | Bootstrap Scaleway. mTLS met Secret `kafka-camel-soap`. Cluster-CA, en een clientcertificaat van Strimzi. | Zelfde verschil als bij Kafka Connect. |
| UC3 naar Kafka | Bootstrap Scaleway. mTLS met Secret `kafka-uc3`. Cluster-CA, en een clientcertificaat van Strimzi. | Zelfde verschil als bij Kafka Connect. |
| Controle van het SOAP-bericht naar Kafka | Bootstrap Scaleway. mTLS met Secret `kafka-verify`. Cluster-CA, en een clientcertificaat van Strimzi. | Zelfde verschil als bij Kafka Connect. |
| Toegangscontrole van Kafka | Bootstrap Scaleway. mTLS met Secret `kafka-subscriber`. Cluster-CA, en een clientcertificaat van Strimzi. Alleen in de Job van de testset. | Zelfde verschil als bij Kafka Connect. Op OVHcloud is de groepscontrole rood en zijn de andere twee controles groen, gemeten op dev op 25 december 2026 (#552). |
| UC3 naar de gateway | `http://gravitee-apim-gateway:82/v2/oeapi`. Token van Zitadel met de client uit het bestand met serviceaccounts. De gateway gebruikt HTTP, en UC3 controleert het token-endpoint met ISRG Root X1 uit de chart. | De client komt uit het bestand met serviceaccounts in plaats van OKMS. |
| UC3 naar Postgres | Postgres-host, database `uc3`. Rol `uc3` met het wachtwoord uit het Secret `srdp-uc3`. `verify-full` met de Database-CA. | Het wachtwoord ontstaat in het cluster, en de CA komt uit Secret Manager in plaats van OKMS. |
| Gold naar de ODS | Postgres-host, database `ods`. Rol `ods_writer` met het wachtwoord uit het Secret `srdp-ods-pg-writer`. `verify-full` met de Database-CA. | Het wachtwoord ontstaat in het cluster, en de CA komt uit Secret Manager in plaats van OKMS. |
| Gateway naar de OEAPI | `https://api.<domein>`. De gateway stuurt het token van de aanroeper door. Let's Encrypt via Traefik. | Het domein is een adres van `sslip.io`. |
| Gravitee naar Postgres | Postgres-host, database `gravitee`. Rol `gravitee` met het wachtwoord uit het Secret `srdp-gravitee`. `verify-full` met de Database-CA. | Het wachtwoord ontstaat in het cluster, en de CA komt uit Secret Manager in plaats van OKMS. |
| Monitoring | Geen koppeling. De monitoring van de integratielaag staat uit op Scaleway. | Op OVHcloud schrijft een agent metrieken naar `metrics.ops.<domein>`. Dit is een bewuste afwijking, gelijk aan Azure. |

De beheerde Kafka van Scaleway kent [één set inloggegevens per cluster](https://www.scaleway.com/en/docs/clusters-for-kafka/faq/).
De demo geeft elke client een eigen login met eigen rechten, en daarom draait Kafka hier met Strimzi in het cluster.
De [verkenning](../research/2026-12-24-scaleway-verkenning.md#advies-over-kafka) onderbouwt die keuze.

De waarden komen uit deze bestanden.

- **Scaleway:** `deploy/opentofu/scaleway/`, `deploy/gitops/srdp/scaleway/` en `deploy/kubernetes/kafka-profile/overlays/scaleway/`.
- **Scaleway en Azure samen:** `deploy/kubernetes/integration-in-cluster/` en `deploy/kubernetes/kafka-profile/components/integration-layer/`.
- **Alle clouds samen:** `deploy/kubernetes/srdp-chart/values-padc.yaml`, `deploy/kubernetes/integration-chart/` en `deploy/gitops/integration/base/helmrelease-gravitee.yaml`.
