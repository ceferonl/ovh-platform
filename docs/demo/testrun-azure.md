# Testrun op Azure met de integratielaag

## Doel

Dit draaiboek beschrijft de testrun van het platform op Azure, met het lakehouse en de integratielaag.
De integratielaag bestaat uit Kafka met Strimzi, Kafka Connect met Debezium, UC3, de SOAP-koppeling en Gravitee.
Alles draait in één AKS-cluster.

Het lakehouse draaide op 24 december 2026 live op Azure, zie [Uitkomst van de testrun](#uitkomst-van-de-testrun-van-24-december-2026).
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
De login met Entra staat in [Inloggen via Entra ID aanzetten](#inloggen-via-entra-id-aanzetten).

## Inloggen via Entra ID aanzetten

Deze stappen gelden voor een volgende testrun op Azure.
De login via Entra ID is nog niet live op Azure getest.

Na deze stappen kan elk account van de Entra-tenant alle apps achter de login openen, zoals Dagster en de SQL-console.
De rol `hr-reader` beschermt alleen de OEAPI-routes.
Zonder `entra.secrets` in `~/.config/platform/` voegt `azure-up` de IdP niet toe.
[Who Can Sign In](../security.md#who-can-sign-in) beschrijft wie er kan inloggen.

1. Zet `entra.secrets` in `~/.config/platform/`, met mode 600.
   Gebruik de keys uit [Gegevens van de app-registratie](../reference/zitadel-entra.md#gegevens-van-de-app-registratie).
2. Bepaal het domein.
   Het domein is `<TF_VAR_dns_subdomain>.<TF_VAR_dns_zone>`, met de waarden uit `azure.secrets`.
3. Open als beheerder *App registrations*, `platform-zitadel` en dan *Authentication*.
   Voeg onder het platform *Web* deze twee redirect-URI's toe:
    - `https://auth.<domein>/idps/callback` (Login V2)
    - `https://auth.<domein>/ui/login/login/externalidp/callback` (Login V1)
4. Draai `just azure-up`.
   Zonder `entra.secrets` meldt de uitvoer `No entra.secrets in <map>, so Zitadel gets no Entra IdP.`
   Ontbreekt in `entra.secrets` een key, dan stopt `azure-up` met een fout die de key noemt.
   Vul dan het bestand aan.
   Draai daarna `just azure-up` opnieuw.
5. Open `https://auth.<domein>/ui/v2/login/loginname` in een privévenster.
6. Log daar in met Microsoft als de Entra-gebruiker.
7. Accepteer bij de eerste login de gevraagde rechten.
8. Vul *Complete your data* in.
   [Inloggen met Entra](../reference/zitadel-entra.md#inloggen-met-entra) beschrijft deze schermen, met de URL van de lokale stack.
9. Houd het wachtwoord van de volgende stap uit logs en chats.
10. Lees het wachtwoord van de Zitadel-beheerder uit:

    ```bash
    kubectl --kubeconfig ~/.config/platform/kubeconfig-azure.yaml get secret srdp-zitadel --namespace srdp --output jsonpath='{.data.admin-password}' | base64 -d; echo
    ```

11. Open `https://auth.<domein>/ui/console` in een gewoon venster.
12. Log in als `zitadel-admin`, met `@zitadel.auth.<domein>` erachter.
    Deze loginnaam volgt het patroon van de lokale stack.
    Zie [Sign in](../03-configuration.md#sign-in).
    De loginnaam is nog niet op Azure getest.
13. Kies een nieuw wachtwoord, want Zitadel vraagt dat bij de eerste aanmelding.
14. Geef de Entra-gebruiker met de hand `hr-reader`, volgens [De rol toekennen](../reference/zitadel-entra.md#de-rol-toekennen).
15. Open in het privévenster `https://api.<domein>/oauth2/sign_out`, zodat een nieuwe login volgt.
16. Open daarna in hetzelfde venster `https://api.<domein>/token`.
17. Controleer dat het token de rol `hr-reader` heeft.
    [Het token van de Entra-gebruiker controleren](../reference/zitadel-entra.md#het-token-van-de-entra-gebruiker-controleren) beschrijft hoe, met de URL's van de lokale stack.
    Het project-id staat in de console bij het project `srdp` als *Resource Id*.
18. Verwijder na `just azure-down` de twee redirect-URI's in Entra.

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

## Uitkomst van de testrun van 24 december 2026

Op 24 december 2026 draaide het lakehouse voor het eerst op Azure (#401).
De run was een verse installatie op AKS met Kubernetes 1.35.10, in de regio `swedencentral`.
De chart kwam uit de branch van #401 en de projectimages kwamen uit platformversie `0.1.0-rc.7`.
De chart van die platformversie zelf werkte niet op Azure, want de instellingen voor Postgres ontbraken erin.

Het profiel `lakehouse` van de testset was groen, met 14 van de 14 controles.
De set dekt de keten van bron tot en met de API, de toegang, de certificaten en de lineage.
Een tweede `azure-up` op dezelfde omgeving liet de infrastructuur ongewijzigd en werkte de chart bij als upgrade.
Inloggen via Entra ID is niet getest.
Na de demo-video is de omgeving afgebroken.
Alle 53 onderdelen van OpenTofu zijn weg en de resourcegroep is leeg.
De Key Vault blijft als verwijderd item bewaard tot zijn einddatum.
De demo-video staat buiten git.

![Beelden uit het begin, het midden en het einde van de demo-video](images/testrun-azure.jpg)

### Afwijkingen per onderdeel

De vergelijking gaat over de testrun op OVHcloud van #66 en over pad C.

| Onderdeel | Op OVHcloud | In deze testrun op Azure | Gevolg |
|:---|:---|:---|:---|
| Kubernetes | Managed Kubernetes Service | AKS met Azure CNI Powered by Cilium, twee nodes | De NetworkPolicies van de chart werken ongewijzigd. |
| Toegang tot de Kubernetes-API | Publiek in #66, een mesh in pad C | Publiek, met een lijst van toegestane IP-reeksen | Het adres van de beheerder staat in een variabele van OpenTofu. |
| Postgres | Managed PostgreSQL | Flexible Server 18 met alleen privétoegang | De beheerder is geen superuser. Dat vraagt twee instellingen in de chart, zie de tabel hieronder. |
| Objectopslag | Object Storage met de S3-API | Garage in het cluster | Azure biedt geen S3-API. De data staat op een schijf van het cluster en heeft daardoor geen eigen levensduur. |
| Secrets | OKMS Secret Manager met een token | Key Vault met workload identity | External Secrets heeft geen wachtwoord of token nodig om de kluis te lezen. |
| Secret van oauth2-proxy | In de Secret Manager | Alleen in het cluster | `azure-up` maakt het aan en vult daarna de client van Zitadel in. |
| Publiek IP-adres | Van de load balancer | Vast adres in de eigen resourcegroep, via twee annotaties op Traefik | Het adres blijft gelijk als het cluster opnieuw wordt gemaakt. |
| Uitrol | Flux in pad C | Helm vanaf de machine van de beheerder | Er is geen GitOps-leaf voor Azure. |
| State van OpenTofu | Bucket op OVHcloud | Lokaal bestand op de machine van de beheerder | Eén beheerder tegelijk, wat voor een testrun genoeg is. |
| Budgetbewaking | Handmatig | Budget met alert, dat `azure-up` als eerste aanmaakt | Het alert stopt niets. Afbreken blijft handwerk. |

### Afwijkingen per koppeling van het lakehouse

| Koppeling | In deze testrun | Afwijking van OVHcloud |
|:---|:---|:---|
| Dagster en de apps naar Postgres | `sslmode: verify-full` met de CA-bundel van Azure | Alleen de CA-bundel verschilt. |
| DuckLake naar de opslag | `s3://` naar Garage in het cluster, zonder TLS op het interne netwerk | Op OVHcloud gaat het verkeer met TLS naar de beheerde opslag. |
| dlt naar DuckLake | Dezelfde catalogus en dezelfde bucket | Geen. |
| Runs van Dagster | Een eigen pod per run | Geen. |
| Marquez en de lineage | Dezelfde events | Geen. |
| Browser naar Traefik | Let's Encrypt met de TLS-ALPN-challenge, door de Azure Load Balancer heen | Geen voor de publieke Traefik. De privé-Traefik van pad C, met de DNS-01-challenge, zat niet in deze testrun. |
| DNS | Records in een zone bij OVHcloud, met een sleutel die alleen die zone mag wijzigen | Geen. De testrun gebruikt geen Azure DNS. |
| oauth2-proxy naar Zitadel | OIDC op het eigen domein | Geen. |
| External Secrets naar de kluis | Federated credential voor de ServiceAccount | Op OVHcloud gebruikt de koppeling een token. |
| Zitadel naar Entra ID | Niet ingericht | Het recept voor Entra las zijn gegevens toen alleen uit de Secret Manager van OVHcloud. Sinds #445 zet `azure-up` de IdP uit een lokale `entra.secrets`, zie [Inloggen via Entra ID aanzetten](#inloggen-via-entra-id-aanzetten). |

### Wat alleen de live run liet zien

| Bevinding | Oplossing |
|:---|:---|
| De regio `westeurope` nam geen nieuwe klanten aan. | De standaardregio is nu `swedencentral`. |
| De burstable Postgres-server `B_Standard_B2s` had geen capaciteit in die regio. | De variabele `postgres_sku_name` kiest een andere server, en de standaardwaarde is nu de server die wel werkte. |
| De chart in de map vraagt images met tags die niet zijn gepubliceerd. | `azure-up` verpakt de chart zoals de release-workflow, met een vaste platformversie. |
| De beheerder van een Flexible Server krijgt geen rechten op rollen die hij zelf maakt, en die serverinstelling staat op slot. | `setup.pgOptions` zet `createrole_self_grant` per sessie. |
| Het schema `public` is van `azure_pg_admin`, dus de eigenaar van een nieuwe database mag er geen tabellen maken. | `setup.templateSql` zet het recht in `template1`, en elke nieuwe database neemt dat over. |
| Een tweede `azure-up` wilde de zone van Postgres wijzigen en liep daarop vast. Ook wilde OpenTofu waarden terugdraaien die Azure zelf invult. | De zone wordt genegeerd. De andere twee waarden, `max_surge` van AKS en het service endpoint van het Postgres-subnet, staan nu in de code. |
| Een Helm-hook die faalt, houdt de hooks erna tegen. Daardoor leek Zitadel stuk, terwijl de oorzaak de seed van de HR-bron was. | Lees bij een mislukte uitrol eerst het log van de eerste mislukte hook. |
| Verwijderen in Azure vraagt om een aanmelding met MFA. | Meld je aan met `az login` voordat je `azure-down` draait. |

### Wat dit zegt over andere clouds

De twee instellingen voor Postgres zijn niet specifiek voor Azure.
Elke beheerde Postgres zonder superuser kan dezelfde fouten geven, en dan zijn `setup.pgOptions` en `setup.templateSql` de plek om ze op te lossen.
Buiten Postgres en de verpakking van de chart was voor Azure geen wijziging aan het platform nodig.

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
