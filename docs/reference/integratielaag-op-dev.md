# De integratielaag op dev: ontwerp en testresultaten

Deze pagina is de naslag voor de integratielaag op het integratiecluster van dev bij OVHcloud.
Zij beschrijft waarom de onderdelen zo zijn gekozen, wat op 25 december 2026 is gemeten en wat niet getest is.
De plaats van de integratielaag in het platform staat in [Integratie](../architecture/integration.md).
De keuzes rond Kafka staan in [Keuzes rond Kafka, schema registry en Flink](kafka-keuzes.md).
De bediening staat in [Kafka op dev](../06-deployment.md#kafka-on-dev) en [de publieke ingang van de gateway](../06-deployment.md#public-entry-of-the-gateway-on-dev).

Het doel op dev is dezelfde keten als op Compose.
Een wijziging in de HR-bron gaat via Debezium en Kafka naar Bronze, Dagster maakt Gold, en UC3 levert een CSV-bestand op een SFTP-ontvanger.
Het integratiecluster koppelt aan het dataplatform via Kafka, de publieke API en de managed Postgres.
De monitoring-agent van het integratiecluster schrijft zijn metrics ook naar de ops-load-balancer van het dataplatform, zie [monitoring op dev](../06-deployment.md#pad-c-monitoring-on-dev).
Als ontwerpgrens krijgt dit cluster geen account voor de database `ducklake` met de DuckLake-catalogus, en geen login voor Dagster.
Op de managed Postgres krijgt het wel de leesrol `ods_reader` voor de database `ods`.

## Ontwerpkeuzes

| Keuze | Reden |
|---|---|
| Debezium draait in een eigen Kafka Connect met onze image, op het integratiecluster, met mTLS. | De managed Connect schrijft JSON zonder schema, en zijn connector kan Flux niet uit git uitrollen. Zie [Debezium in een eigen Kafka Connect](kafka-keuzes.md#debezium-in-een-eigen-kafka-connect). |
| Kafka is de managed Kafka van OVHcloud, met plan `production` en 3 nodes `b3-8` in RBX. | Op 2026-12-23 was dit het kleinste plan in RBX, zie [Plannen en prijzen](kafka-keuzes.md#plannen-en-prijzen). Zie voor managed Kafka [De keuze voor dev](kafka-keuzes.md#de-keuze-voor-dev). |
| Kafka staat alleen aan tijdens verificaties en demo's. Hij heeft een eigen OpenTofu-root `integration/envs/dev-kafka` met een eigen state. | Kafka kost € 609,26 per maand zolang hij bestaat (prijs van 2026-12-23). Met een eigen root raakt aan- en uitzetten het cluster niet. |
| De workloads komen uit een eigen chart `integration-chart`, die Flux als HelmRelease uitrolt. | Een omgeving krijgt dan één chartversie met eigen waarden (#280). |
| De gateway is Gravitee APIM CE, uit de upstream-chart `apim`, met een eigen HelmRelease. | Gravitee was bij de keuze (#97) de enige kandidaat met een open-source developer portal. |
| De images van Gravitee komen niet van `dhi.io` en zijn op digest gepind. | Dit is dezelfde uitzondering als op Compose. |
| Elke omgeving krijgt één eigen integratiecluster. | Zie [ADR 0022](../adr/0022-integratiecluster-per-omgeving.md). Dev draait het tijdelijk in een tweede project, zie [ADR 0023](../adr/0023-dev-integration-cluster-in-demo-project.md). |
| De chart zet de SFTP-ontvanger en de SOAP-stub uit. Alleen de waarden van `integration-dev` zetten ze aan. | Dit zijn demo-onderdelen, en alleen dev heeft ze nodig. |
| De SOAP-stub is een stilgezette CronJob, die alleen `just padd-soap-send dev` start. | Ook op Compose is hij een eenmalige afzender. De SOAP-koppeling draait zo in dev. |
| Met Kafka aan leest `hr` de CDC-topics, en met Kafka uit de bron. De schakelaar is de aanwezigheid van de Kafka-Secrets. | Dev blijft zo bruikbaar als Kafka uit staat. |
| De ExternalSecrets voor Kafka houden de standaard `deletionPolicy: Retain`, en `padd-kafka-down` verwijdert de Secrets zelf. | Een oud Secret blijft met `Retain` staan na de destroy. Een ExternalSecret zonder bron maakt het Secret niet opnieuw, dus het verwijderen zet de Kafka-modus echt uit. Niet bewezen is of de OVH-provider van External Secrets 2.15.0 `Delete` ondersteunt. |
| Na een nieuwe Kafka herstart het recept de clients. Er is geen Reloader. | Een nieuwe Kafka-gebruiker krijgt een nieuw certificaat. De certificaten veranderen alleen bij `padd-kafka-up`, dus het recept weet wanneer een herstart nodig is. |
| Elke `padd-kafka-up` begint een nieuwe CDC-generatie. Hij wist de tabellen `hr_cdc_*` in Bronze en de dlt-state, vóór de herstart van `hr`. | Een nieuwe Kafka begint op offset 0, en de lezer begint op het hoogste van zijn bewaarde offset en het begin van het topic. Zonder reset slaat hij de snapshot van Debezium over. Mislukt de reset, dan herstart het recept `hr` niet. |
| `padd-kafka-down` verwijdert het replicatieslot van Debezium vóór de destroy. | Een slot zonder lezer houdt WAL vast op de managed Postgres, en de schijf loopt dan vol. |
| De aantallen replica's van de Kafka-workloads staan in de ConfigMap `integration-kafka-replicas`, die niet in git staat. | De chart begint op 0 replica's, zodat een verse installatie met Kafka uit slaagt. Zie [Kafka is off by default](https://github.com/ceferonl/polder/blob/main/deploy/gitops/README.md#kafka-is-off-by-default). |
| De HelmRelease `integration` wacht op Gravitee, en wacht niet op gereede pods. | De setup van Gravitee wacht maar 300 s op de management-API. De pod van `kafka-connect` is pas gereed als de connector draait, en een kapotte connector mag de setup niet tegenhouden. |
| Gravitee bewaart zijn configuratie in een database `gravitee` met een eigen rol, op de gedeelde managed Postgres. | UC3 volgt hetzelfde patroon. Een eigen Postgres in het cluster vraagt een volume en een back-up. |
| Kafka staat in het project `platform-demo`, op het privénetwerk van het integratiecluster. De IP-restrictie is de CIDR van het gedeelde subnet. | Dev en het integratiecluster delen dat subnet op één VLAN (ADR 0023). Dagster en de clients bereiken Kafka zonder extra route, en de kosten horen bij het integratiecluster. |
| De gebruiker `hr_cdc` met de rol `replication` hoort bij de root `lakehouse/envs/dev`, en blijft bestaan als Kafka uit staat. | Een gebruiker kost niets, en geen recept hoeft voor CDC een admin-wachtwoord te resetten. |
| De seed van de HR-bron maakt de publicatie met `FOR TABLE`, als eigenaar van de tabellen. | `srdp-setup` kan dat niet, want hij draait vóór de seed en is geen superuser. `FOR ALL TABLES` vraagt een superuser. |
| OpenTofu maakt alleen de datatopics. Kafka Connect maakt zijn interne topics zelf en heeft daarvoor admin-rechten op `hr-cdc.connect-*`. | De topic-resource van de provider kent geen `cleanup.policy`, en Connect weigert interne topics die niet compact zijn. |
| De Kafka-certificaten van Dagster en van het integratiecluster staan in twee aparte domeinen van Secret Manager. | Het token van het integratiecluster leest zo geen secret van Dagster, en andersom. |
| De namespace `integration` laat verkeer naar pods in dezelfde namespace toe. | `default-deny-egress` blokkeert anders UC3 naar de gateway en de SFTP-ontvanger, en de setup naar de management-API. |
| De NetworkPolicy `allow-kafka` blijft staan als Kafka uit staat. | Zij opent alleen de Kafka-poort naar het subnet. |
| Het image van `gravitee-setup` bevat het OpenAPI-document van de API uit dezelfde build. | Op pad C staat `/openapi.json` achter de login, en een openbaar document toont ook de paden van het platform. |
| `padc-secrets` maakt de demo-secrets, en `padd-secrets` kopieert ze naar het domein van de integratielaag. De keystores van WS-Security maakt `padd-secrets` één keer en vervangt hij nooit. | Demo-secrets staan zo buiten git. Na een nieuw wachtwoord moet je de keystores zelf verwijderen, zie [het runbook](../06-deployment.md#after-a-change-of-the-soap-password). |

### De eerste start van Gravitee

De management-API van Gravitee maakt bij de eerste start het databaseschema met Liquibase.
Stopt Kubernetes de pod in die tijd, dan kan de lock van Liquibase in de database achterblijven, en wacht een volgende start op `DATABASECHANGELOGLOCK`.
Dit risico komt uit het ontwerp en is niet gemeten.
Meld een wachtende lock eerst in een issue, en haal hem daarna pas weg.

## Publieke ingang van de gateway

Dev heeft een publiek adres voor de gateway en de developer portal (#444).
De publieke Traefik van het datacluster ontvangt `gateway.<domein>` en `portal.<domein>` met een certificaat van Let's Encrypt.
Hij stuurt beide over mutual TLS (mTLS) naar NodePort 30445 op de nodes van het integratiecluster.
Daar stuurt een kleine Traefik, `gateway-edge`, de aanroep door naar Gravitee.
Het verkeer van de edge naar Gravitee blijft binnen het integratiecluster en gebruikt HTTP.

| Keuze | Reden |
|---|---|
| De publieke Traefik van dev stuurt door naar het integratiecluster. | Er is geen tweede load balancer nodig. |
| Een Traefik op het integratiecluster ontvangt het verkeer, en Gravitee krijgt zelf geen NodePort. | `/portal` en `/management` delen de Service `gravitee-apim-api` op poort 83. Een NodePort op die Service zet `/management` op het netwerk. |
| De clusters gebruiken mTLS met een eigen CA uit OpenTofu. | Een NetworkPolicy werkt per adresbereik, en node-adressen wisselen. Het clientcertificaat beperkt de toegang tot de publieke Traefik. |
| De NetworkPolicy van de edge laat het databereik zonder het integratiebereik toe, alleen op poort 8443. De Service heeft `externalTrafficPolicy: Local`, en de edge draait als DaemonSet. | Het integratiebereik is een deel van het gedeelde subnet, dus de regel is smaller dan het hele subnet. Ook de Postgres en de publieke load balancer van dev staan in dit subnet, en mTLS vangt dat op. `Local` houdt het bronadres, dat de NetworkPolicy nodig heeft. Met `Local` heeft elke node een eigen edge-pod nodig, want de EndpointSlice noemt alle node-adressen. |
| De edge haalt `Cookie` weg op beide hosts, en `Authorization` op de portalhost. | Niemand op internet mag het wachtwoord van `admin` kunnen raden. Gravitee mag ook de SSO-cookie van het domein niet krijgen. |
| De publieke Traefik begrenst per client-IP. De gateway krijgt gemiddeld 120 aanroepen per minuut met burst 60, en de portal 20 per seconde met burst 100. | Deze limiet geldt ook zonder token, en komt boven op de 60 per minuut per abonnement. Traefik ziet het client-IP door de PROXY-header van de load balancer. |
| De node-adressen gaan van OpenTofu via Secret Manager naar een EndpointSlice op het datacluster. | De publieke load balancer van dev leest node-adressen op dezelfde manier. Na een nodewissel is `just padd-apply dev` nodig. |

Door het weghalen van de headers kan niemand van buiten inloggen op de portal.
De catalogus blijft leesbaar zonder login, omdat beide API's de zichtbaarheid `PUBLIC` hebben.

De publieke ingang hangt van het datacluster af.
Ligt de publieke Traefik van dev stil, dan is de gateway van buiten niet bereikbaar.
UC3 merkt daar niets van, want het gebruikt de interne Service van de gateway.

De route geeft het integratiecluster geen nieuw pad naar het datacluster.
Het integratiecluster krijgt alleen de serverkant van de certificaten, in zijn eigen domein van Secret Manager.
Het clientcertificaat staat in het domein van het dataplatform.
Rechten in het tweede project gelden als rechten op het netwerk van dev (ADR 0023), en mTLS schermt de NodePort ook tegen die accounts af.
De nieuwe namespace `gateway-edge` heeft default-deny voor uitgaand verkeer, met alleen DNS en de drie Services van Gravitee als uitzondering.

Verhuist het integratiecluster naar het project van dev (#277), dan wisselt het adresbereik en blijft de opzet gelijk.
Op 2026-12-25 bereikte een tijdelijke pod in het datacluster de kubelet-poort 10250 op de node van het integratiecluster, zonder wijziging aan het netwerk.
Die netwerkproef moet dan opnieuw, want [ADR 0022](../adr/0022-integratiecluster-per-omgeving.md#confirmation) laat open welke route twee subnetten in één project verbindt.

Het alternatief was een eigen load balancer in het tweede project.
Die kost € 8,03 per maand, berekend als € 6,06 voor flavor SMALL en € 1,97 voor het publieke IP-adres.
De prijzen zijn van 2026-12-25, zonder btw en met 730 uur per maand.
Het project had er ook geen plek voor, want zijn ene load balancer is voor de tweede Traefik (ADR 0023).
Zo'n eigen load balancer wacht op #278 en op support van OVHcloud.
De gekozen route kost € 0 aan load balancer en nodes, en € 0,06 per maand voor twee extra secrets.

## Test van de keten op 25 december 2026

Het doel was de hele keten op dev, uitgerold door Flux uit git, zonder handmatige `helm install`.
De test liep op het integratiecluster en het datacluster van dev, in regio RBX, met synthetische data.
De integratielaag was een verse installatie.
Het dataplatform kreeg die ochtend een upgrade van `srdp-chart` `0.1.0-rc.7` naar `0.1.0-rc.9`.

| Onderdeel | Versie |
|---|---|
| Kubernetes, beide clusters | v1.35.11, Managed Kubernetes Service (MKS) met plan `standard` |
| Node van het integratiecluster | 1 × `b3-8` |
| Flux op het integratiecluster | 2.10.0, met `flux` CLI 2.10.2 |
| External Secrets | chart 2.15.0 |
| `integration-chart` en `srdp-chart` | `0.1.0-rc.9` |
| Managed Kafka | 4.3, plan `production`, 3 nodes `b3-8` |
| Kafka Connect | 4.4.0, uit `dhi.io/kafka` |
| Debezium | 3.8.0.Final |
| Camel | 4.22.3 |
| Gravitee APIM CE | 4.14.17, met chart `apim` 4.14.17 |

### Uitkomsten

- De eerste installatie van de HelmRelease `integration` slaagde in 32 s, en `gravitee-setup` was klaar.
- `just padd-netcheck dev` gaf bij elke controle `OK`, ook voor Kafka met en zonder clientcertificaat.
- `just padd-soap-send dev` gaf een nieuw bericht op `srdp.hr.contract.changed`.
- `just padd-uc3-check dev` gaf een nieuw CSV-bestand met 200 medewerkers en een regel met kolomnamen.
- Een nieuwe achternaam in de bron stond daarna in het CSV-bestand, met de hand gelezen.
- Een tweede controle leverde een bestand met alleen de gewijzigde medewerker.
- `just padd-kafka-down dev` verwijderde alle 36 resources en het slot `hr_cdc`.
- `chain_job` slaagde daarna zonder Kafka, met de bron als invoer.

[Video 7](../demo/videos.md#video-7-de-integratielaag-op-dev) toont deze test.
De duur van de Kafka-recepten, het geheugen en het verbruik van Postgres-verbindingen staan in [de gemeten resultaten](../06-deployment.md#measured-results).

### Verdere metingen

| Vraag | Uitkomst |
|---|---|
| Eerste start van de management-API van Gravitee | 83 s van containerstart tot `Ready`, zonder herstart. De startup probe staat 300 s toe, en de log noemt geen `DATABASECHANGELOGLOCK`. |
| Verbindingen op Postgres | Gravitee gebruikte 20 verbindingen, gemeten zonder Kafka. Na `padd-kafka-down` waren er 71, waarvan 10 op de database `ods`. |
| Standaardlogin van Gravitee | De management-API gaf 401 op `admin`/`admin` en op de drie andere standaardaccounts, vanuit een pod in `integration`. |
| Eerste run van `chain_job` na de upgrade | Geslaagd in 2 min 17 s, zonder `OOMKilled`. |
| Run van `chain_job` die de wijziging via CDC las | 3 min 1 s. |
| Run van `chain_job` na het uitzetten van Kafka | 2 min 11 s. |
| Grens voor een tweede node | 85 % van het geheugen van de node. De meting met Kafka aan staat in [de gemeten resultaten](../06-deployment.md#measured-results). |

### Kosten

Kafka bestond ongeveer 31 minuten, wat berekend neerkomt op ongeveer € 0,43.
Na de test bleven Gravitee en de SFTP-ontvanger draaien.
De prijzen zijn van 2026-12-25, zonder btw en met 730 uur per maand.

| Onderdeel | Per maand |
|---|---|
| MKS, plan `standard` | € 65,70 |
| 1 node `b3-8` | € 37,38 |
| Gateway, model S | € 2,00 |
| Schijf van 1 GB voor de SFTP-ontvanger | € 0,09 |
| Totaal | € 105,17 |

Een publiek IP-adres kost volgens de catalogus € 1,97 per maand.
Niet gemeten is of OVHcloud dat voor deze gateway rekent, en het totaal telt het niet mee.
Een tweede node kost € 37,38 per maand.

### Valkuilen uit deze test

- Flux probeerde de HelmRelease `gravitee` vier keer en gaf op, omdat zijn Secrets nog niet op het cluster stonden.
  Eén geforceerde reconcile was daarna genoeg.
- De webserver van Dagster toonde na de herstart van `hr` nog de oude lijst met sensoren.
  [Het runbook](../06-deployment.md#turn-on-kafka) beschrijft de reload.

## Test van de publieke ingang op 25 december 2026

Het doel was toegang van buiten tot de gateway en de portal, zonder toegang tot het beheer van Gravitee.
De test liep op beide clusters van dev, in regio RBX.
Het was een upgrade van een bestaande installatie, vanaf de branch van #444 op commit `cc0d8012`.
Een verse installatie met de publieke ingang is niet getest.
Na de test ging dev terug naar `main`, en was de ingang weer weg.

| Onderdeel | Versie |
|---|---|
| Kubernetes, beide clusters | v1.35.11, MKS |
| `srdp-chart` | `0.1.0-rc.11` |
| `integration-chart` | `0.1.0-rc.9` |
| Publieke Traefik en `gateway-edge` | v3.6.2, met chart `traefik` 37.4.0 |
| Gravitee APIM CE | 4.14.17, met chart `apim` 4.14.17 |

De code pint inmiddels een nieuwere Traefik, en beide proxies weigeren nu ook gecodeerde tekens in een pad.
De antwoorden op gecodeerde paden hieronder zijn van vóór die wijziging.

### Token en paden

| Aanroep via het publieke adres | Gemeten |
|---|---|
| `/oeapi/persons` en `/v2/oeapi/persons` op de gateway, zonder token | 401 |
| Dezelfde adressen met een token van `uc3-camel` | 200, met 10 personen op de eerste pagina |
| `/` en de lijst met API's op de portal | 200, met `OEAPI` en `OEAPI v2` en hun publieke adressen |
| `/management` en `/_node` op beide hosts | 404 |
| Paden met `..`, ook gecodeerd, naar `/management` | 400 of 404, nooit toegang |
| Login op de portal met en zonder het echte wachtwoord van `admin` | Beide keren 401 |
| Beide hosts met een lege EndpointSlice | 503, terwijl `api.<domein>` 401 bleef geven |
| Certificaat op beide hosts | Van Let's Encrypt, geldig tot 25 maart 2027 |

De paden met `..` zijn herhaald met controle van het certificaat, over 10 paden per host.
De portal gaf 7 keer 400 en 3 keer 404, en de gateway 10 keer 404.
De anonieme aanroepen, de limieten en de lege EndpointSlice liepen vóór het geldige certificaat, met `curl -k`.

De registratie op de portal gaf 400 op een leeg of ongeldig bericht.
Dat bewijst niet dat registratie uit staat, want de invoercontrole komt eerst.
De configuratie van de portal meldde wel `userCreation.enabled: false`.

### Limieten

- 100 aanroepen op de gateway in 3,1 seconden gaven 66 keer 404 en 34 keer 429.
- 400 aanroepen op de portal in 20 seconden gaven 351 keer 200 en 49 keer 429.
- De limiet geldt per client-adres.
  Terwijl de testmachine 43 van 46 keer 429 kreeg, kreeg een pod in het datacluster 40 van 40 keer het normale antwoord.

### mTLS op de NodePort

| Aanroep van een proefpod op NodePort 30445 | Gemeten |
|---|---|
| Vanaf het datacluster over HTTPS, zonder clientcertificaat | De verbinding faalt met `certificate required`. |
| Vanaf het datacluster over HTTP zonder TLS | 404 op elk getest pad |
| Vanaf het integratiecluster over HTTPS | Time-out na 10 seconden |
| Met een vreemd certificaat met dezelfde naam | `unknown ca` |

De controle van de servernaam `gateway-edge.internal` met de eigen CA slaagde.
Het echte wachtwoord van `admin` gaf rechtstreeks op de Service van Gravitee 200, en via de edge 401.
De edge haalt de header `Authorization` op de portalhost dus weg.

### Portal, geheugen en certificaat

De portal toont bij beide API's het publieke adres van de gateway.
In de beelden staat `<domein>` in plaats van het echte domein.

![OEAPI versie 1 in de portal, met `<domein>` in het adres van de gateway](../images/ovhcloud-portal-oeapi-v1.png)

![OEAPI versie 2 in de portal, met `<domein>` in het adres van de gateway](../images/ovhcloud-portal-oeapi-v2.png)

Het geheugen van de node ging van 3225 Mi (54 %) naar 3280 Mi (55 %), met Kafka uit.
De edge gebruikte 13 Mi bij de start en 21 Mi na alle aanroepen.

Bij de eerste uitrol vroeg Traefik de certificaten aan voordat de DNS-namen bestonden.
Let's Encrypt weigerde daarna nieuwe aanvragen, en na het verlopen van die limiet was één herstart genoeg.
[Het runbook](../06-deployment.md#if-the-certificate-is-traefik-default-cert) beschrijft de stappen.

## Niet getest

Uit de test van de keten:

- Het herstel van een mislukte levering met `just padd-uc3-replay dev`.
  De Job eindigde zonder fout, maar er stond geen mislukte levering klaar.
- De stappen van "Remove Kafka by hand" uit het runbook.
- De inhoud van het bericht op `srdp.hr.contract.changed`.
  `padd-soap-send` leest alleen het tijdstip.
- Stage en prod (#280).

Uit de test van de publieke ingang:

- Een verse installatie met de publieke ingang.
- Een registratie met geldige gegevens op de portal.
- Een nodewissel op het integratiecluster, en een tweede node.
- Het vernieuwen van het certificaat van Let's Encrypt en van de eigen certificaten tussen de clusters.
- Het hergebruik van de bewaarde certificaten van Let's Encrypt na de merge.
- Het bronadres dat de node van het integratiecluster ziet.
- De edge samen met Kafka op dezelfde node.
- Stage en prod (#280).
