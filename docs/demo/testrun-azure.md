# Testrun op Azure met de integratielaag

## Doel

Dit draaiboek beschrijft de testrun van het platform op Azure, met het lakehouse en de integratielaag.
De integratielaag bestaat uit Kafka met Strimzi, Kafka Connect met Debezium, UC3, de SOAP-koppeling en Gravitee.
Alles draait in één AKS-cluster.

Het lakehouse draaide op 24 december 2026 live op Azure ([notitie](../research/2026-12-24-testrun-azure-lakehouse.md)).
De integratielaag op Azure is alleen offline getest, met renders en stubs (#346).
De live run staat in issue #523.
Lees de stappen voor de integratielaag dus als nog niet bewezen op een echte omgeving.

De omgeving kost geld zolang zij bestaat.
Breek de omgeving daarom dezelfde dag af.

## Voorbereiding

### Hulpmiddelen

Zorg dat deze programma's op de machine staan.

- `az`, `tofu`, `helm`, `kubectl`, `just`, `uv`, `jq` en `curl`
- `ssh-keygen`
- OpenSSL 3.2 of nieuwer, voor de sleutels van de SOAP-koppeling

### Platformversie voor het profiel integratie

Het profiel `integratie` vraagt in `azure_platform_version` een release met #516.
De toegangscontrole van Kafka draait met het image van `hr` uit die release.
De huidige waarde `0.1.0-rc.9` heeft de controle met mTLS nog niet.
Met `0.1.0-rc.9` wordt de testset rood bij `test_kafka_access_rules` en stopt ze daar.
De controles daarna draaien dan niet, en het SOAP-bericht gaat niet uit.

### Instellingen

De recepten lezen twee bestanden in `~/.config/platform/`.
Geef beide bestanden mode 600.
Een recept stopt met code 2 als een bestand of een verplichte sleutel ontbreekt.

Zet deze sleutels in `azure.secrets`.

| Sleutel | Inhoud |
|---|---|
| `ARM_SUBSCRIPTION_ID` | ID van het abonnement. |
| `TF_VAR_resource_group_name` | Naam van een bestaande, lege resourcegroep. |
| `TF_VAR_budget_amount` | Maandbudget van de resourcegroep, in de valuta van de factuur. |
| `TF_VAR_budget_contact_email` | Adres dat de waarschuwingen van het budget krijgt. |
| `TF_VAR_api_authorized_cidrs` | Lijst van IP-reeksen die de Kubernetes-API mogen bereiken, in de vorm `'["<reeks>"]'`. |
| `TF_VAR_dns_zone` | DNS-zone bij OVHcloud. |
| `TF_VAR_dns_subdomain` | Subdomein in die zone. |
| `TF_VAR_kube_version` | Kubernetes-versie van het cluster. |

Zet deze sleutels in `azure-dns.secrets`.

| Sleutel | Inhoud |
|---|---|
| `OVH_ENDPOINT` | Endpoint van de API van OVHcloud. |
| `OVH_CLIENT_ID` | Client-ID met rechten op de DNS-zone. |
| `OVH_CLIENT_SECRET` | Secret van die client. |

Zet nooit een waarde uit deze bestanden in de chat, een commit of een issue.

De variabelen `TF_VAR_location`, `TF_VAR_node_vm_size`, `TF_VAR_node_count` en `TF_VAR_postgres_sku_name` zijn optioneel.
De standaardwaarden staan in `deploy/opentofu/azure/variables.tf`.
Zet `TF_VAR_integration_enabled` niet, want het recept bepaalt die waarde zelf.

### Budget en quota

De integratielaag voegt drie nodes en drie Premium-schijven toe aan de twee nodes van het lakehouse.

1. Verhoog `TF_VAR_budget_amount` ten opzichte van een run met alleen het lakehouse.
2. Controleer de vCPU-quota van de regio voor de familie van `Standard_D4s_v6`.
3. Zorg dat de quota ruimte heeft voor vijf nodes van 4 vCPU, dus voor 20 vCPU.
4. Vraag een hogere quota aan als die ruimte ontbreekt.

```bash
az vm list-usage --location swedencentral --output table
```

Het budget stuurt alleen een waarschuwing.
Het stopt de omgeving niet.

## Lakehouse starten

1. Meld je aan met `az login`.
2. Start het lakehouse.

```bash
just azure-up
```

Het recept maakt eerst het budget en daarna de rest van de omgeving.
Het schrijft de kubeconfig naar `~/.config/platform/kubeconfig-azure.yaml`.
De clients van de serviceaccounts staan daarna in `~/.config/platform/azure/zitadel-service-accounts-kind.secrets`.
De login met Entra staat in [Inloggen via Entra ID aanzetten](../research/2026-12-24-testrun-azure-lakehouse.md#inloggen-via-entra-id-aanzetten).

## Integratielaag toevoegen

De integratielaag vraagt platformversie `0.1.0-rc.9` of nieuwer.
Het testprofiel `integratie` vraagt een [release met #516](#platformversie-voor-het-profiel-integratie).
Is de omgeving gebouwd met platformversie `0.1.0-rc.7`, draai dan eerst `just azure-up` opnieuw.
In `0.1.0-rc.7` ontbreken de images van de integratielaag en het seed-commando `cdc-publication`.

```bash
just azure-integration-up
```

Het recept doet deze stappen.

1. Het controleert het lakehouse in de state van OpenTofu, de client van UC3 in het bestand met serviceaccounts, `ssh-keygen` en de versie van OpenSSL.
2. Het maakt het bestand `~/.config/platform/azure-integration.on`.
3. Het maakt een node pool van drie nodes met het label `workload=kafka` en zet `wal_level` op `logical`.
4. Het maakt de databaserol `hr_cdc` met de Job `hr-cdc-role`.
5. Het installeert Strimzi en Kafka in de namespace `kafka-profile`.
6. Het kopieert de certificaten en wachtwoorden met External Secrets naar de clients.
7. Het maakt de Secrets van UC3 en SOAP in de namespace `integration`.
8. Het installeert Gravitee.
9. Het publiceert de brontabellen voor Debezium met `seed cdc-publication`.
10. Het installeert de `integration-chart`.
11. Het wacht tot de connector van Debezium draait.
12. Het wist de oude CDC-tabellen in het lakehouse en herstart `hr`.

Faalt een controle in stap 1, dan stopt het recept voordat er iets verandert.
De wijziging van `wal_level` herstart de Postgres-server.
Het lakehouse heeft in die tijd geen database.
Het bestand `azure-integration.on` zorgt dat een latere `just azure-up` de node pool en `wal_level` laat staan.

Stopt het recept na stap 2, dan waarschuwt het dat de node pool aan kan staan en geld kost.
Herstel de fout en draai het recept opnieuw, of breek de omgeving af met `just azure-down`.
Een tweede run is veilig.
Na een testset die tussen `seed reset` en `seed init` stopte, faalt het recept bij `seed cdc-publication`.
Volg dan eerst [Na een afgebroken testset](#na-een-afgebroken-testset).

## Testset draaien

De testset wist de demodata, zoals [Wat de set wist](testset-cloudrun.md#wat-de-set-wist) beschrijft.

```bash
just azure-testset integratie
```

Zonder argument draait het recept het profiel `lakehouse`.
Het profiel `integratie` draait ook alle controles van `lakehouse`.
De gateway heeft op Azure geen publieke route (#444).
Het recept opent daarom een port-forward op poort 18082 van de eigen machine.
Zorg dat die poort vrij is.
Na een groene set stuurt het recept één SOAP-bericht en controleert het of dat bericht op Kafka staat.

Twee controles slaan zich over op Azure.
[Profiel integratie](testset-cloudrun.md#profiel-integratie) noemt per controle de reden.

### Na een afgebroken testset

Stopt de testset tussen `seed reset` en `seed init`, dan zijn de tabellen van de HR-bron weg.
Een nieuwe run loopt daarop vast, omdat een `reset` op een lege bron geen CDC-events geeft.
Herstel eerst de bron en de publicatie, in deze volgorde.

```bash
kubectl --kubeconfig ~/.config/platform/kubeconfig-azure.yaml -n srdp \
  exec deploy/srdp-dagster-user-deployments-hr -c dagster-user-deployments -- python -m seed init
kubectl --kubeconfig ~/.config/platform/kubeconfig-azure.yaml -n srdp \
  exec deploy/srdp-dagster-user-deployments-hr -c dagster-user-deployments -- python -m seed cdc-publication
```

Draai daarna `just azure-testset integratie` opnieuw.

## Demo-video maken

Maak de video na de testset en vóór de afbraak.
Volg [Demo-video van de run](testset-cloudrun.md#demo-video-van-de-run).
Zonder video is de testrun niet af.

## Omgeving afbreken

1. Meld je opnieuw aan met `az login`, want verwijderen in Azure vraagt een aanmelding met MFA.
2. Breek de omgeving af.

```bash
just azure-down
```

Het recept verwijdert eerst de integratielaag en wacht tot de schijven van Kafka weg zijn.
Daarna verwijdert het de Helm-release en draait het `tofu destroy`.
Het verwijdert ook `azure-integration.on`.
Een mislukte stap in het cluster houdt `tofu destroy` niet tegen.
Vlak voor `tofu destroy` haalt het recept `wal_level` uit de state.
Anders zet OpenTofu die waarde terug, en dan start Postgres niet meer door het replicatieslot van Debezium.
Het verwijderen van de server ruimt beide op.

Code 0 betekent dat de resourcegroep, de state en de resourcegroep van de nodes leeg of weg zijn.
Bij een restant eindigt het recept met code 1 en toont het wat er staat.
Draai het recept dan opnieuw.
Verwijder een restant dat blijft in de portal van Azure.

De Key Vault blijft als verwijderd item staan tot zijn einddatum.
Dat is de verwachte eindstand.

## Koppelingen per omgeving

De tabel vergelijkt Compose, dev bij OVHcloud en Azure.
Elke cel noemt het adres, de login en de bron van het certificaat.
De kolom Azure beschrijft de code en is alleen offline getest.

Deze afkortingen staan in de tabel.

- **OKMS** is de secret manager van OVHcloud, die External Secrets uitleest.
- **Bootstrap Azure** is `srdp-kafka-kafka-bootstrap.kafka-profile.svc:9093`.
- **Bootstrap OVHcloud** is het adres van de managed Kafka uit het veld `bootstrap` in OKMS.
- **Cluster-CA** is de CA van Strimzi uit het Secret `srdp-kafka-cluster-ca-cert`, die de brokers ondertekent.
- **Postgres-host** is de beheerde Postgres uit het Secret `srdp-chart-values` of `integration-db`.

| Koppeling | Compose | OVHcloud | Azure |
|---|---|---|---|
| Debezium naar de HR-bron | `hr-source:5432`. Rol `hr_cdc` met wachtwoord, gemaakt door `hr-source-cdc-init`. `wal_level=logical` staat in het startcommando. Geen certificaat. | Postgres-host. Rol `hr_cdc` uit OpenTofu, met het wachtwoord uit OKMS. `wal_level` was `logical` bij de meting op dev. `verify-full` met de CA uit OKMS. | Postgres-host. Rol `hr_cdc` uit de Job `hr-cdc-role`, met het wachtwoord uit Key Vault. `wal_level` komt uit OpenTofu. `verify-full` met de CA `postgres-ca` uit Key Vault. |
| Kafka Connect naar Kafka | `kafka:9092`. SASL PLAIN als `cdc-connect`. Geen certificaat. | Bootstrap OVHcloud. mTLS met Secret `kafka-cdc-connect`. CA en clientcertificaat uit OKMS. | Bootstrap Azure. mTLS met Secret `kafka-cdc-connect`. Cluster-CA, en een clientcertificaat van Strimzi. |
| Dagster naar Kafka, CDC lezen | `kafka:9092`. SASL PLAIN als `cdc-reader`. Geen certificaat. | Bootstrap OVHcloud. mTLS met Secret `kafka-cdc-reader`. CA en clientcertificaat uit OKMS. | Bootstrap Azure. mTLS met Secret `kafka-cdc-reader`. Cluster-CA, en een clientcertificaat van Strimzi. |
| Dagster naar Kafka, gold-events schrijven | `kafka:9092`. SASL PLAIN als `publisher`. Geen certificaat. | Bootstrap OVHcloud. mTLS met Secret `kafka-publisher`. CA en clientcertificaat uit OKMS. | Bootstrap Azure. mTLS met Secret `kafka-publisher`. Cluster-CA, en een clientcertificaat van Strimzi. |
| Dagster naar Kafka, leveringen van UC3 lezen | `kafka:9092`. SASL PLAIN als `lineage`. Geen certificaat. | Bootstrap OVHcloud. mTLS met Secret `kafka-lineage`. CA en clientcertificaat uit OKMS. | Bootstrap Azure. mTLS met Secret `kafka-lineage`. Cluster-CA, en een clientcertificaat van Strimzi. |
| Camel SOAP naar Kafka | `kafka:9092`. SASL PLAIN als `camel-soap`. Geen certificaat. | Bootstrap OVHcloud. mTLS met Secret `kafka-camel-soap`. CA en clientcertificaat uit OKMS. | Bootstrap Azure. mTLS met Secret `kafka-camel-soap`. Cluster-CA, en een clientcertificaat van Strimzi. |
| UC3 naar Kafka | `kafka:9092`. SASL PLAIN als `uc3`. Geen certificaat. | Bootstrap OVHcloud. mTLS met Secret `kafka-uc3`. CA en clientcertificaat uit OKMS. | Bootstrap Azure. mTLS met Secret `kafka-uc3`. Cluster-CA, en een clientcertificaat van Strimzi. |
| Controle van het SOAP-bericht naar Kafka | `kafka:9092`. SASL PLAIN als `admin`, met `just hr-contract-events`. Geen certificaat. | Bootstrap OVHcloud. mTLS met Secret `kafka-verify`. CA en clientcertificaat uit OKMS. | Bootstrap Azure. mTLS met Secret `kafka-verify`. Cluster-CA, en een clientcertificaat van Strimzi. |
| Toegangscontrole van Kafka | `kafka:9092`. SASL PLAIN als `subscriber`. Geen certificaat. | Bootstrap OVHcloud. mTLS met Secret `kafka-subscriber`. CA en clientcertificaat uit OKMS. Alleen in de Job van de testset. Gemeten op dev op 25 december 2026: de groepscontrole is rood, de andere twee controles zijn groen (#552). | Bootstrap Azure. mTLS met Secret `kafka-subscriber`. Cluster-CA, en een clientcertificaat van Strimzi. Alleen in de Job van de testset. |
| UC3 naar de gateway | `http://gravitee-gateway:8082/v2/oeapi`. Token van Zitadel met de client van UC3. De gateway gebruikt HTTP, en UC3 controleert het token-endpoint met de CA van mkcert. | `http://gravitee-apim-gateway:82/v2/oeapi`. Token van Zitadel met de client uit OKMS. De gateway gebruikt HTTP, en UC3 controleert het token-endpoint met ISRG Root X1 uit de chart. | `http://gravitee-apim-gateway:82/v2/oeapi`. Token van Zitadel met de client uit het bestand met serviceaccounts. De gateway gebruikt HTTP, en UC3 controleert het token-endpoint met ISRG Root X1 uit de chart. |
| UC3 naar Postgres | `postgres:5432`, database `uc3`. Rol `uc3` met wachtwoord. Geen certificaat. | Postgres-host, database `uc3`. Rol `uc3` met het wachtwoord uit OKMS. `verify-full` met de CA uit OKMS. | Postgres-host, database `uc3`. Rol `uc3` met het wachtwoord uit Key Vault. `verify-full` met de CA `postgres-ca` uit Key Vault. |
| Gold naar de ODS | `postgres:5432`, database `ods`. Rol `ods_writer` met wachtwoord. Geen certificaat. | Postgres-host, database `ods`. Rol `ods_writer` met het wachtwoord uit OKMS. `verify-full` met de CA uit OKMS. | Postgres-host, database `ods`. Rol `ods_writer` met het wachtwoord uit Key Vault. `verify-full` met de CA `postgres-ca` uit Key Vault. |
| Gateway naar de OEAPI | `http://api:8000`. De gateway stuurt het token van de aanroeper door. Geen certificaat. | `https://api.<domein>`. De gateway stuurt het token van de aanroeper door. Let's Encrypt via Traefik. | `https://api.<domein>`. De gateway stuurt het token van de aanroeper door. Let's Encrypt via Traefik. |
| Gravitee naar Postgres | `gravitee-db:5432`, een eigen container. Rol `gravitee` met wachtwoord. Geen certificaat. | Postgres-host, database `gravitee`. Rol `gravitee` met het wachtwoord uit OKMS. `verify-full` met de CA uit OKMS. | Postgres-host, database `gravitee`. Rol `gravitee` met het wachtwoord uit Key Vault. `verify-full` met de CA `postgres-ca` uit Key Vault. |
| Monitoring | Prometheus leest `gravitee-gateway:18082` met een wachtwoord en `uc3-camel:9876` zonder login. Geen certificaat. | Een agent schrijft de metrieken van nodes en containers naar `metrics.ops.<domein>`. Login met gebruiker `integration` en een wachtwoord uit OKMS. Een publiek certificaat op de privé-Traefik. | Geen koppeling. De monitoring staat uit op Azure. |

De waarden komen uit deze bestanden.

- **Compose:** `deploy/docker/docker-compose.hr.yml`, `docker-compose.integration.yml` en `docker-compose.hr-integration.yml`, en `config/prometheus/scrape.d/integration.yml`.
- **OVHcloud:** `deploy/gitops/clusters/ovhcloud/integration-dev/`, `deploy/gitops/srdp/ovhcloud/externalsecrets.yaml`, `deploy/opentofu/ovhcloud/integration/envs/dev-kafka/` en `deploy/opentofu/ovhcloud/lakehouse/envs/dev/main.tf`.
- **Azure:** `deploy/kubernetes/integration-in-cluster/` met de Job `hr-cdc-role-job.yaml`, `deploy/kubernetes/kafka-profile/overlays/azure/`, `deploy/kubernetes/azure/` en `deploy/opentofu/azure/`.
- **OVHcloud en Azure samen:** `deploy/kubernetes/srdp-chart/values-padc.yaml`, `deploy/kubernetes/integration-chart/` en `deploy/gitops/integration/base/helmrelease-gravitee.yaml`.

De meting van `wal_level` op dev staat in [Cloud Deployment](../06-deployment.md#measured-results).
De live run van de integratielaag op dev staat in [de testresultaten](../reference/integratielaag-op-dev.md#test-van-de-keten-op-25-december-2026).
