# Spike: Strimzi-profiel voor een eigen Kafka-cluster op OVHcloud (#394)

Gemeten op 2026-12-24 vanaf de Beelink, tegen het project `srdp-hhs-demo` bij OVHcloud.
De spike draait een eigen Kafka-cluster met Strimzi op Managed Kubernetes (MKS) en herhaalt de metingen van [spike #165](2026-12-23-managed-kafka-ovhcloud.md).
De kolom "Managed Kafka (#165)" in elke tabel komt uit die notitie, en de kolom "Strimzi (#394)" komt uit deze run.
Het profiel staat in `deploy/kubernetes/kafka-profile/` en de OpenTofu-code in `deploy/opentofu/ovhcloud/kafka-profile-spike/`.
De recepten staan in het blok "Kafka profile spike (#394)" van de `Justfile`.
De clients zijn de testclients van #165, met daarnaast de toegangscontrole in `docs/research/2026-12-24-strimzi-profiel-ovhcloud/`.
Alle tijden zijn UTC.
Alle uitvoer in deze notitie is geredigeerd, en een IP-adres heet `<ip>`.
Het advies staat aan het einde, in [Samenvatting en advies](#samenvatting-en-advies).

## Uitkomst in het kort

| Meting | Managed Kafka (#165) | Strimzi (#394) |
|:---|:---|:---|
| 1. Drie testclients met mTLS | Werken alle drie | Werken alle drie |
| 2. Toegangscontrole | Niet gemeten in #165 | Drie keer `PASS` |
| 3. Upgrade | 1440 s, niets verloren en niets dubbel | 154 s, niets verloren en niets dubbel, met een beperking bij de CDC-telling |
| 4. Uitval van een broker of een node | Niet gemeten in #165 | Niets verloren en niets dubbel, broker terug na 36 tot 80 s |
| 5. Aan en uit | 580 s aan, 104 s uit | 682 s aan, 160 s uit met exitcode 1, en een tweede run met exitcode 0 |
| 6. Verbruik | OVHcloud toont het niet | Gemeten per container |
| Prijs per maand, zonder btw | € 609,26 | € 138,19 tot € 203,89, berekend in #165 |

## Opzet

### Versies

Dit was een verse installatie, gevolgd door één upgrade van Kafka.

| Onderdeel | Managed Kafka (#165) | Strimzi (#394) |
|:---|:---|:---|
| Dienst | Managed Kafka, plan `production` | MKS, plan `free`, met de operator Strimzi 1.4.0 uit de Helm-chart |
| Regio | `RBX` | `GRA11` |
| Netwerk | Publiek, met IP-restricties | Publiek, met een restrictie op het eigen IP |
| Nodes | 3 nodes `b3-8` | 3 nodes `b3-8`, Ubuntu 26.04.1 LTS |
| Kubernetes | Niet van toepassing | v1.36.6 |
| Kafka bij de start | 4.2 | 4.3.2, met `metadataVersion` 4.3-IV0 |
| Kafka na de upgrade | 4.3 | 4.4.0, met `metadataVersion` 4.4-IV2 |
| Schijf | Onderdeel van de dienst | 10Gi per broker, StorageClass `csi-cinder-high-speed` |
| Installatie | Verse installatie, daarna upgrade | Verse installatie, daarna upgrade |

Elke node draait één pod die tegelijk broker en KRaft-controller is.
Daarnaast draaien de operator van Strimzi en de entity operator, met daarin de topic operator en de user operator.
De documentatie van Strimzi [raadt voor productie aparte brokers en controllers aan](https://strimzi.io/docs/operators/latest/deploying.html) en noemt de gecombineerde vorm voor ontwikkeling en test.

De standaard-StorageClass van MKS is `csi-cinder-high-speed-gen2`.
De overlay noemt `csi-cinder-high-speed` daarom bij naam.

### Het profiel

- De `base` bevat het cluster, de topics, de gebruikers met hun ACL's en Kafka Connect, zonder waarden van OVHcloud.
  De topics en ACL's zijn gelijk aan die van `deploy/docker/kafka-init.sh`, en een test bewaakt dat.
  De base zet ook de spreiding van de brokers over de nodes, hun requests en limieten, en hun heap.
- De overlay `ovhcloud` voegt de StorageClass, de grootte van de schijf, de versie van Kafka en de externe listener toe.
- De component `spike-probes` bevat de topics en gebruikers van de metingen.

Tijdens de live run stonden de spreiding, de resources en de heap nog in de overlay `ovhcloud`.
Ze zijn daarna naar de base verplaatst, en de gerenderde overlay is daarbij gelijk gebleven.

Het recept schrijft het eigen IP en de adressen van de nodes in een kustomization in `~/.config/platform/`, buiten de repository.

### De externe listener en de TLS-naam

De clients draaien op de Beelink en bereiken Kafka via het internet, zoals in #165.
De overlay zet daarvoor een listener `external` van het type `nodeport` op poort 9094, met mTLS en `externalTrafficPolicy: Local`.
`networkPolicyPeers` laat alleen het eigen IP toe.

Het certificaat van een broker noemt bij een listener van het type `nodeport` niet vanzelf het IP van de node.
De eerste controle van de naam faalde daarom, en het recept nam de volgende stap:

```text
step default
bootstrap fail
broker 2 fail
broker 1 fail
broker 0 fail
step advertised-host
bootstrap ok
broker 2 ok
broker 1 ok
broker 0 ok
result advertised-host
```

De uitkomst is dus `advertised-host`.
Het recept zet per broker `advertisedHost` op het IP van zijn node, en zet de drie IP's als `alternativeNames` bij de bootstrap.
De controle van de hostname bleef bij elke client aan.
De terugval zonder die controle zit in het recept, maar was niet nodig en is dus niet live getest.

### Een mislukte eerste start

De eerste `just kafka-profile-spike-up` vroeg het MKS-plan `standard` aan en faalde bij `tofu apply`:

```text
OVHcloud API error (status code 400): Client::BadRequest: "plan is not compatible with this region"
```

Er was toen nog niets aangemaakt.
OVHcloud levert `standard` alleen in de [regio's met drie zones, Mumbai en Roubaix](https://docs.ovhcloud.com/en/guides/public-cloud/containers-orchestration/managed-kubernetes/datacenters-nodes-storage-flavors).
De spike draait daarom op `free`.
Het integratiecluster van dev draait op `standard`, dus het control plane van deze meting verschilt van dat van dev.

## Meting 1: de clients met mTLS

De drie testclients van #165 werken met mTLS tegen het eigen cluster, met dezelfde versies als in #165.
De clients van de demo zelf loggen nog in met SASL, zoals [Grenzen van deze run](#de-clients-van-de-demo-loggen-nog-in-met-sasl) beschrijft.
Run `20261224135905` duurde ongeveer 140 seconden en eindigde met exitcode 0.
De run draaide op Kafka 4.3.2, vóór de upgrade van meting 3.

| Onderwerp | Managed Kafka (#165) | Strimzi (#394) |
|:---|:---|:---|
| Debezium 3.8.0.Final in een lokale Kafka Connect 4.4.0 | Werkt | Werkt |
| Python met `confluent-kafka` 2.16.2, zoals Dagster | Werkt | Werkt |
| Camel 4.22.3 met `camel-kafka` | Werkt | Werkt |
| Aantal runs | 3, alle met `OK` op elke stap | 1, met `OK` op elke stap |
| Login | mTLS met een certificaat per gebruiker | mTLS met een certificaat per gebruiker |
| Rechten op een consumer group | `readwrite` op het topic was genoeg | Elke `KafkaUser` heeft een eigen ACL voor zijn groepen nodig |

De run gaf deze stappen:

```text
OK cost
OK compose up
OK connector put
OK connector running
OK source update
OK cdc read
OK python event
event ok 20261224135905
OK camel roundtrip
[Camel (camel-1) thread #3 - KafkaConsumer[spike.camel]] INFO spike-receive - CAMEL-SPIKE received spike-20261224135905
```

De autorisatie `simple` van Strimzi weigert alles wat geen ACL toestaat.
De gebruikers in `components/spike-probes/users.yaml` hebben daarom ook `Read` op hun consumer groups, zoals `spike-dagster-` als prefix.
De gebruikers in de base hebben die rechten al, omdat `kafka-init.sh` ze ook noemt.

## Meting 2: de toegangscontrole

Het eigen cluster geeft dezelfde weigeringen als de Compose-stack.
`just kafka-profile-spike-access-check` draaide drie keer met exitcode 0, de laatste keer op Kafka 4.4.0.
Het recept draait `access_check_mtls.py`, met de drie controles van `etl.event_access_check` en mTLS in plaats van SASL.

| Controle | Managed Kafka (#165) | Strimzi (#394) | Compose, zelfde dag |
|:---|:---|:---|:---|
| `subscriber` mag niet publiceren | Niet gemeten in #165 | `PASS`, `TOPIC_AUTHORIZATION_FAILED` | `PASS` |
| Een vreemde consumer group wordt geweigerd | Niet gemeten in #165 | `PASS`, `GROUP_AUTHORIZATION_FAILED` | `PASS` |
| Een verkeerde login wordt geweigerd | Niet gemeten in #165 | `PASS`, certificaat van een onbekende CA | `PASS`, verkeerd wachtwoord met SASL |

```text
codes subscriber_cannot_publish: TOPIC_AUTHORIZATION_FAILED
PASS subscriber_cannot_publish
codes foreign_group_is_denied: GROUP_AUTHORIZATION_FAILED
PASS foreign_group_is_denied
codes foreign_certificate_is_denied: _TRANSPORT, _ALL_BROKERS_DOWN
PASS foreign_certificate_is_denied
```

De codes van de derde controle zijn op zichzelf geen bewijs, want een onbereikbaar cluster geeft dezelfde codes.
Het log van de broker geeft de doorslag.
Broker 0 meldde om 16:43:41, tijdens de controle, `Failed authentication with /<ip> ... (SSL handshake failed)`.

De controle op Compose draaide als `python -m etl.event_access_check` in de container `srdp-gold-event-listener`.
Het recept `just check-kafka-access` zelf draaide niet, omdat `deploy/docker/.env` in deze worktree ontbreekt.

## Meting 3: upgrade

De upgrade van Kafka 4.3.2 naar 4.4.0 duurde 154 seconden en verloor geen probebericht.
Strimzi herstartte de brokers één voor één.
Daarna stonden de herstarttellers van de containers op 0.

| Onderwerp | Managed Kafka (#165) | Strimzi (#394) |
|:---|:---|:---|
| Versies | 4.2 naar 4.3 | 4.3.2 naar 4.4.0 |
| Duur | 1440 s | 154 s |
| Werkwijze | OVHcloud zet nieuwe nodes naast de oude en verwijdert de oude | Rolling restart van de pods op dezelfde nodes |
| Probeberichten | 20.685 verstuurd en ontvangen, 0 dubbel, 0 verloren | 94.948 verstuurd en ontvangen, 0 dubbel, 0 verloren |
| CDC-wijzigingen | 2.068 verstuurd en ontvangen, 0 dubbel, 0 verloren | 8.066 ontvangen, 0 dubbel, geen gat, aantal verstuurd onbekend |
| Handeling van de beheerder | Eén regel in de tfvars en één `tofu apply` | Eén patch met `version` en `metadataVersion` |

De twee duren zijn niet één op één te vergelijken, omdat OVHcloud ook de nodes vervangt.
Een upgrade van de nodes van MKS of van de operator heeft de spike niet gemeten.

```text
2026-12-24T14:03:42Z patch Kafka srdp-kafka to version 4.4.0 with metadataVersion 4.4-IV2
2026-12-24T14:06:16Z Kafka srdp-kafka Ready
2026-12-24T14:06:16Z upgrade to 4.4.0 done after 154 s
```

De probe, run `20261224140318`, liep van 14:03 tot 16:42, omdat de sessie na de upgrade was gepauzeerd:

```text
probe: {"sent":94948,"received":94948,"unique":94948,"duplicates":0,"lost":0,"failed":0}
cdc: probe_seq of row 1 not readable
```

### Beperking van de CDC-telling

Het recept gaf voor de CDC-keten geen samenvatting.
De containers `source` en `connect` van het Compose-project verdwenen om 16:18:36, 2 uur en 12 minuten na de upgrade.
Iets buiten de run verwijderde ze, en de oorzaak is onbekend.
De telling in de tabel is de eigen uitkomst van de teller, teruggehaald uit het journal van de Beelink.
De teller ontving de nummers 1 tot en met 8066, elk één keer.
Het laatste nummer dat de bron verstuurde, is niet bekend.
Over de wijzigingen in de laatste seconden vóór 16:18:36 zegt deze meting dus niets.
De upgrade zelf valt helemaal binnen het gemeten bereik.

Het recept past `version` en `metadataVersion` tegelijk aan.
De overlay `ovhcloud` zet Kafka nog vast op 4.3.2.
Een nieuwe `just kafka-profile-spike-up` na de upgrade vraagt Strimzi dus om een oudere versie, en die terugkeer is niet getest.

## Meting 4: uitval van een broker en van een node

Het cluster verloor bij drie storingen geen bericht en leverde er geen dubbel.
Geen client is opnieuw gestart.
#165 mat geen uitval van een node, want OVHcloud biedt daar geen knop voor.

| Storing | Managed Kafka (#165) | Strimzi (#394): broker weer `Ready` | Probeberichten | CDC-wijzigingen |
|:---|:---|---:|:---|:---|
| Pod van broker 0 verwijderd, broker 0 was leider | Niet gemeten in #165 | 36 s | 494 van 494, 0 dubbel | 52 van 52, 0 dubbel |
| Harde reboot van de node, broker 0 was volger | Niet gemeten in #165 | 80 s | 1.184 van 1.184, 0 dubbel | 121 van 121, 0 dubbel |
| Harde reboot van de node, broker 0 was leider | Niet gemeten in #165 | 75 s | 1.204 van 1.204, 0 dubbel | 137 van 137, 0 dubbel |

De leider is hier de broker die de partities `spike.probe-0` en `spike.hr-cdc.public.employee-0` bediende.
De logs van de brokers of de admin-client toonden per run wie dat was.

De meting met de node is herhaald.
In de eerste run, `20261224164642`, was broker 0 alleen volger, en dat is het lichtere geval.
In de tweede run, `20261224165013`, was broker 0 leider van beide partities.
Het cluster zette hem 16 seconden na de reboot buiten spel en gaf het leiderschap aan broker 1:

```text
2026-12-24T16:51:26Z hard reboot of node <node> with broker pod srdp-kafka-brokers-0
2026-12-24T16:52:09Z pod srdp-kafka-brokers-0 not Ready
2026-12-24T16:52:41Z pod srdp-kafka-brokers-0 Ready after 75 s
2026-12-24T16:52:41Z Kafka srdp-kafka Ready
```

Bij het verwijderen van de pod, run `20261224164438`, ging het leiderschap om 16:44:52 naar broker 1, in dezelfde seconde als de opdracht.

In de laatste run gaf Kafka Connect 0 regels `ERROR` en 3 regels `WARN`.
Een verzoek liep na 30 seconden op `REQUEST_TIMED_OUT`, en daarna lukte de verbinding met node 0 niet.
De Python-clients meldden `Disconnected: connection reset by peer` en `Connection refused`.
Alle clients herstelden zichzelf.

Bij de herhaling voor video 6 op 2026-12-25 ([#539](https://github.com/ceferonl/polder/issues/539)) ging opnieuw geen bericht verloren en kwam geen bericht dubbel aan.
Broker 0 was 35 seconden na het verwijderen van zijn pod weer `Ready`, met 1.012 probeberichten en 104 CDC-wijzigingen.
Na de harde reboot van de node duurde dat 69 seconden, met 1.331 probeberichten en 134 CDC-wijzigingen.
Die run legde niet vast welke broker leider was.

Deze punten zijn niet gemeten:

- de vertraging per bericht, dus een korte stilstand is in deze tellingen niet zichtbaar;
- het blijvende verlies van een node of een schijf;
- de uitval van twee brokers tegelijk.

## Meting 5: aan en uit

De opzet gaat met één recept aan.
Uitzetten vroeg in deze run twee keer hetzelfde recept, en dat is daarna in het recept hersteld.

| Recept | Managed Kafka (#165) | Strimzi (#394) |
|:---|:---|:---|
| Aan | 580 s, exitcode 0 | 682 s, exitcode 0 |
| Inhoud van aan | Kafka, managed Kafka Connect en managed Postgres | MKS-cluster, operator, profiel, TLS-stap en bestanden voor de clients |
| Uit | 104 s, exitcode 0 | 160 s met exitcode 1, daarna 3 s met exitcode 0 |
| Resten na uit | Geen | Geen |

De eerste `just kafka-profile-spike-down` verwijderde alle resources en gaf `Destroy complete! Resources: 3 destroyed.`
De API van OVHcloud noemde het verwijderde cluster direct daarna nog in de lijst.
Het recept zag dat als een rest, hield de bestanden en stopte met exitcode 1.
De tweede run toonde een schone lijst:

```text
{"path":"kube","names":["srdp-hhs-dev-integration"]}
{"path":"instance","names":["default-<node>"]}
{"path":"volume","ids":[]}
no spike resource left
```

Het cluster en de instance in die lijst zijn van het integratiecluster van dev (#246) en horen niet bij de spike.
Het recept leest de lijsten nu opnieuw, tot ten hoogste 300 seconden.
Die wijziging kwam na de live run en is alleen met stubs getest.

Na de live run zijn ook deze punten in de recepten gewijzigd, en ook die zijn alleen met stubs getest:

- `kafka-profile-spike-down` houdt de bestanden en stopt met exitcode 1 als `docker compose down` faalt.
  Het recept breekt daarvoor nog wel alles in de cloud af.
- `kafka-profile-spike-down` verwijdert ook het Docker-volume `kafka-profile-spike-uv-cache` van de toegangscontrole.
- `kafka-profile-spike-up` stopt als het de state niet kan lezen.
  Staan er resources in de state en is het bestand met de regio weg, dan neemt het recept de regio uit de state.
- `kafka-profile-spike-fault node` stopt met exitcode 1 als de broker na de reboot 300 seconden `Ready` blijft.
- `kafka-spike-bg` geeft `DOCKER_HOST` door aan het recept dat het start.

De live run toonde ook een fout in de controle op achtergebleven schijven.
MKS noemt een Cinder-volume `ovh-managed-kubernetes-<id>-pvc-<uuid>`, en het recept zocht alleen namen die met `pvc-` beginnen.
Het recept herkent nu beide vormen, met een test.

`just kafka-spike-access-destroy` gaf exitcode 0 en verwijderde de twee resources van de tijdelijke client.
Daarna stond er geen sleutel van die client meer op de Beelink.

Bij de herhaling voor video 6 op 2026-12-25 ([#539](https://github.com/ceferonl/polder/issues/539)) stopte `kafka-profile-spike-up` eerst na 356 seconden met een fout.
OpenTofu zette de IP-restrictie terwijl de node pool nog installeerde, en de API weigerde dat met status 400.
De node pool wacht nu op de IP-restrictie.
Een tweede aanroep maakte het cluster daarna in 287 seconden af, en `kafka-profile-spike-down` ruimde alles in 192 seconden op met exitcode 0.
De nieuwe volgorde is niet getest met een verse installatie, want de node pool bestond toen al.

## Meting 6: verbruik

De brokers gebruiken vooral geheugen, en de operators samen ongeveer 700Mi.
`kubectl top` mat dit tijdens de probe van 10 berichten per seconde, en dat is een lichte belasting.

| Container | Managed Kafka (#165) | CPU, Strimzi (#394) | Geheugen, Strimzi (#394) | Request en limiet, Strimzi (#394) |
|:---|:---|---:|---:|:---|
| `strimzi-cluster-operator` | Niet van toepassing | 28m | 280Mi | Request 200m en 384Mi, limiet 1 CPU en 384Mi |
| `topic-operator` | Niet van toepassing | 4m | 206Mi | Geen |
| `user-operator` | Niet van toepassing | 4m | 219Mi | Geen |
| Broker 0 | Niet zichtbaar | 51m | 1244Mi | Request 500m en 2Gi, limiet 2Gi geheugen |
| Broker 1 | Niet zichtbaar | 57m | 850Mi | Gelijk aan broker 0 |
| Broker 2 | Niet zichtbaar | 26m | 1118Mi | Gelijk aan broker 0 |

De heap van elke broker is 1 GiB.
Elke broker gebruikte 39M van de 9,8G op zijn schijf.
Een node `b3-8` heeft op MKS 1840m CPU en 6044168Ki geheugen vrij voor pods.
De nodes gebruikten 72m tot 201m CPU (3 tot 10%) en 2425Mi tot 2631Mi geheugen (41 tot 44%), met de systeempods van MKS erbij.

Samen vragen de brokers 1500m CPU en 6Gi geheugen, en de operator 200m en 384Mi.
De entity operator heeft geen request.
Kafka Connect zit niet in deze optelling, want die draaide lokaal.
OVHcloud toont het verbruik van een node van de managed Kafka niet.

## Kosten

De prijzen komen uit de notitie van #165, gelezen op 2026-12-23, zonder btw en met 730 uur per maand.

| Onderwerp | Managed Kafka (#165) | Strimzi (#394) |
|:---|:---|:---|
| Per maand | € 609,26 voor `production` met 3 nodes `b3-8` | € 138,19 met MKS `free` en € 203,89 met MKS `standard` |
| Inhoud | 3 nodes, zonder extra opslag en verkeer | 3 nodes `b3-8` en 300 GB schijf als aanname, zonder verkeer |
| Kosten van de spike | € 2,22, geschat, met Connect en Postgres | Ongeveer € 0,48, geschat |

De 300 GB in de maandprijs van Strimzi is een aanname van #165, met 100 GB per broker.
De spike zelf gebruikte drie schijven van 10Gi.

Het cluster van deze spike bestond van ongeveer 13:47 tot 16:55, dus ruim drie uur.
De schatting rekent met € 0,0512 per node per uur en telt schijven en verkeer niet mee.
De factuur van OVHcloud geeft het echte bedrag.

## Grenzen van deze run

### De clients van de demo loggen nog in met SASL

Na deze run kregen de clients mTLS in #105, en [het draaiboek voor Azure](../demo/testrun-azure.md#koppelingen-per-omgeving) toont de login per koppeling.

De clients van de demo kunnen nog niet inloggen op dit profiel.
Elke `KafkaUser` van de base heeft `type: tls`, en de listener eist mTLS.
De clients van de demo zetten `SASL_PLAINTEXT` met `PLAIN` vast in de code of in hun configuratie:

- `projects/hr/src/etl/events.py`, en daarmee ook `event_sensor.py`, `event_listener.py` en `event_access_check.py`, die er hun instellingen uit halen;
- `projects/hr/src/etl/cdc.py`;
- `projects/hr/src/etl/uc3_delivery_sensor.py`;
- `integration/camel/src/main/resources/application.properties`;
- `integration/uc3/src/main/resources/application.properties`.

Gemeten zijn de testclients van #165, die van zichzelf mTLS gebruiken.
De clients van de demo moeten dus eerst van SASL naar mTLS.
De managed Kafka vraagt dezelfde wijziging, zoals de [notitie van #165](2026-12-23-managed-kafka-ovhcloud.md#verschillen-met-105) beschrijft.
Op Compose zet ook `deploy/docker/kafka-connect/start.sh` SASL, en de base slaat dat script over en geeft Connect een eigen config met mTLS.

### Kafka Connect uit de base is niet getest tegen Strimzi

De Deployment `srdp-kafka-connect` van de base stond in het MKS-cluster op `replicas: 0`.
De image van de demo staat niet in een registry die MKS kan lezen, want `.github/workflows/images.yml` publiceert hem niet.
De bron-Postgres staat bovendien lokaal.
De spike draaide Debezium daarom lokaal, zoals #165.

| Onderwerp | Lokaal gedraaid tegen Strimzi | In de base, nergens gedraaid tegen Strimzi |
|:---|:---|:---|
| Image | De image van de demo, uit `deploy/docker/kafka-connect` | Dezelfde image, onder de naam `srdp-kafka-connect` |
| Startcommando | `connect-distributed.sh` | `connect-distributed.sh` |
| Kafka-gebruiker | `spike-connect` | `cdc-connect` |
| Groep | `spike-connect` | `hr-cdc-connect` |
| Interne topics | `spike.connect-*` | `hr-cdc.connect-*` |
| Wachtwoord van de keystore | In de workerconfig | Uit de omgeving, via `config.providers=env` |
| Bootstrap | De externe listener | De interne listener op poort 9093 |

De run bewijst dus dat de image en het startcommando met mTLS tegen Strimzi werken.
De ConfigMap van de base is alleen met statische tests gecontroleerd.
De base slaat `start.sh` over, en dat script zet op Compose de connector.
Wie de base met Connect gebruikt, moet de connector dus zelf aanmaken.
De REST-API van Connect luistert in de base alleen op `127.0.0.1`, dus dat kan alleen vanuit de pod zelf of met `kubectl port-forward`.
De connector van de demo leest zijn wachtwoord uit `HR_SOURCE_CDC_PASSWORD`, en de Deployment van de base zet die variabele niet.

### Andere grenzen

- De clients draaiden buiten het cluster en gebruikten de externe listener.
  Geen client gebruikte de interne listener op poort 9093.
- De run gebruikte het publieke netwerk, en het privénetwerk van dev is niet getest.
- De externe listener liet volgens de configuratie alleen het eigen IP toe.
  Een geweigerde verbinding vanaf een ander adres is niet gemeten.
- De connector van run `20261224140318` bleef na het verdwijnen van de containers in het configuratietopic van Connect staan.
  De volgende start van de probe weigerde daarom, en de connector is met de REST-API van Connect verwijderd.
- De belasting was licht, met 10 berichten per seconde en één partitie per topic.
- Een back-up, een herstel, een upgrade van de operator en een vernieuwing van de certificaten zijn niet getest.

## Samenvatting en advies

Een eigen Kafka-cluster met Strimzi doorstaat dezelfde metingen als de managed Kafka van OVHcloud.
Geen van beide verloor of verdubbelde een bericht in deze metingen, met de beperking bij de CDC-telling van meting 3.
De spike bewijst daarnaast twee punten die #165 niet mat, namelijk de weigeringen van de ACL's en het herstel na een harde reboot van een node.

### Advies voor #105

Houd voor dev de managed Kafka van OVHcloud, zoals de maintainer al koos.
De betrouwbaarheid is in deze metingen gelijk en beslist dus niets.
Deze twee redenen geven de doorslag:

- Drie brokers op `b3-8` passen niet naast het integratiecluster van dev.
  Kafka op dev moet in de regio van dat cluster staan, `RBX-A`, omdat #105 Kafka op het privénetwerk van het integratiecluster zet.
  Een project heeft per regio plaats voor 3 VM's en 6 cores (#264), en het integratiecluster gebruikt tot 4 van die cores ([ADR 0023](../adr/0023-dev-integration-cluster-in-demo-project.md)).
  De spike draaide zelf in `GRA11` en op het publieke netwerk, en had dus geen last van die grens.
- Het team neemt met Strimzi het beheer van de operator, de brokers en de schijven over.

Voor Strimzi pleiten deze punten:

- Een eigen cluster is ongeveer € 405 tot € 471 per maand goedkoper.
- De upgrade duurde 154 seconden, tegen 1440 seconden bij de managed Kafka.
- De uitval van een node en de weigeringen van de ACL's zijn gemeten.

Weeg de keuze opnieuw als het quotum groeit (#264), of als de maandprijs de grens wordt.
De clients van de demo moeten voor beide varianten eerst van SASL naar mTLS.
De [Grenzen van deze run](#de-clients-van-de-demo-loggen-nog-in-met-sasl) noemen de plaatsen in de code, en de [notitie van #165](2026-12-23-managed-kafka-ovhcloud.md#verschillen-met-105) noemt dezelfde stap voor de managed Kafka.
Clients die al mTLS gebruiken, hebben op beide varianten dezelfde instellingen.
Voor die clients wijzigt een latere overstap het bootstrap-adres, de certificaten en de ACL's voor de consumer groups, en vraagt hij geen wijziging in de code.

### Advies voor #346 en #350

Gebruik de base ongewijzigd en geef elke cloud een eigen overlay.
De twee tabellen hieronder geven per onderwerp de waarde en de reden.
De waarden van Azure en Scaleway komen uit de documentatie en uit de OpenTofu-code van de testruns, en zijn op die clouds niet getest.

Deze punten gelden voor beide clouds:

- Zet de clients van de demo eerst om van SASL naar mTLS.
  De [Grenzen van deze run](#de-clients-van-de-demo-loggen-nog-in-met-sasl) noemen de plaatsen, en tot die tijd weigert het profiel deze clients.
- Regel de certificaten voor de namespace `srdp`.
  Strimzi zet het Secret van elke gebruiker en het CA-certificaat van het cluster in de namespace `kafka-profile`.
  Een pod in `srdp` kan een Secret uit een andere namespace niet mounten, dus daar is een kopie nodig.
- Laat de externe listener weg.
  Alle clients draaien in hetzelfde cluster, dus de interne listener `tls` op poort 9093 is genoeg.
  Zonder externe listener zijn er geen publieke nodes, geen load balancer en geen `advertisedHost` nodig.
- Kies het type `loadbalancer` als er toch een client buiten het cluster komt.
  Strimzi maakt dan [één load balancer per broker en één voor de bootstrap](https://strimzi.io/docs/operators/latest/configuring.html), dus vier in totaal.
  Beperk de toegang met `loadBalancerSourceRanges` en `networkPolicyPeers`.
- Laat de spreiding over nodes, de resources en de heap van de brokers uit de overlay.
  De base zet ze, en door de `podAntiAffinity` raakt de uitval van één node één broker.
- Zet Kafka op 4.4.0 met `metadataVersion` 4.4-IV2.
  Strimzi 1.4.0 ondersteunt die versie, en de metingen van uitval en verbruik draaiden erop.
  Debezium, de probeclient en de toegangscontrole draaiden op 4.4.0.
  De Python-client voor de events en Camel draaiden alleen op 4.3.2, dus test die twee opnieuw.
  Een verse installatie op 4.4.0 is niet getest, want de spike kwam er met een upgrade.
  De overlay `ovhcloud` zet Kafka nog vast op 4.3.2, dus neem de versie daar niet uit over.
- Publiceer de image `srdp-kafka-connect` in een registry die het cluster kan lezen, en maak de connector zelf aan.
  Test Connect als eerste, want de config van de base draaide nog nergens tegen Strimzi.
  De REST-API luistert alleen op `127.0.0.1`, dus maak de connector aan vanuit de pod of met `kubectl port-forward`.
  Geef de Deployment ook `HR_SOURCE_CDC_PASSWORD` mee, want de connector van de demo leest die variabele en de base zet hem niet.
- Laat het afbreekrecept eerst de namespace verwijderen en wachten tot elke PV weg is.
  De base zet `deleteClaim: false`, dus een schijf blijft anders staan.

#### Overlay voor Azure (#346)

De uitvoering staat in `deploy/kubernetes/kafka-profile/overlays/azure/` en in [het draaiboek voor Azure](../demo/testrun-azure.md), is offline getest en gebruikt nodes `Standard_D4s_v6`.

| Onderwerp | Waarde | Reden |
|:---|:---|:---|
| StorageClass | `managed-csi-premium` | AKS levert deze klasse mee, en Microsoft [raadt Premium SSD aan voor de meeste workloads](https://learn.microsoft.com/en-us/azure/aks/concepts-storage). De standaardklasse is gelijk aan `managed-csi` en gebruikt Standard SSD. `Standard_D4s_v5` [ondersteunt Premium Storage](https://learn.microsoft.com/en-us/azure/virtual-machines/sizes/general-purpose/dsv5-series) |
| Nodes | Drie nodes `Standard_D4s_v5`, met `node_count = 3` | `deploy/opentofu/azure/variables.tf` geeft standaard twee nodes, en met de `podAntiAffinity` blijft de derde broker dan op `Pending` staan. Een node heeft 4 vCPU en 16 GiB, dus meer dan de gemeten `b3-8` |
| Externe listener | Geen. Zo nodig `loadbalancer` | AKS-nodes [hebben geen eigen publiek IP nodig](https://learn.microsoft.com/en-us/azure/aks/use-node-public-ips), en `aks.tf` zet het niet aan. Het type `nodeport` van de spike werkt daar dus niet vanaf het internet |
| Resources van een broker | Niets in de overlay | De base zet een request van 500m en 2Gi, een limiet van 2Gi en een heap van 1 GiB. De spike mat met die waarden een verbruik tot 57m en 1244Mi |

#### Overlay voor Scaleway (#350)

De uitvoering staat in `deploy/kubernetes/kafka-profile/overlays/scaleway/` en in [het draaiboek voor Scaleway](../demo/testrun-scaleway.md).
Zij is alleen offline getest en gebruikt mTLS, `sbs-default` met 20Gi per broker en standaard vijf nodes `DEV1-L`.

| Onderwerp | Waarde | Reden |
|:---|:---|:---|
| StorageClass | `sbs-default` | De [CSI-driver van Scaleway](https://github.com/scaleway/scaleway-csi/blob/master/examples/kubernetes/README.md) noemt deze klasse als basis, en Kapsule [levert de driver mee](https://github.com/scaleway/docs-content/blob/main/pages/kubernetes/storage/managing-storage.mdx). Een volume krijgt [standaard 5000 IOPS](https://github.com/scaleway/scaleway-csi). `sbs-15k` bestaat voor een zwaardere belasting |
| Nodes | Drie nodes `PRO2-S`, met `size = 3` en `min_size = 3` | `deploy/opentofu/scaleway/cluster.tf` start met twee nodes en schaalt tussen één en drie. Een vast aantal van drie voorkomt dat een broker op een nieuwe node wacht. Een `PRO2-S` heeft [8 vCPU en 32 GiB](https://github.com/scaleway/docs-content/blob/main/pages/instances/reference-content/instances-datasheet.mdx) |
| Externe listener | Geen. Zo nodig `loadbalancer` | `cluster.tf` zet `public_ip_disabled = true`, dus de nodes [hebben alleen een privé-IP](https://github.com/scaleway/docs-content/blob/main/pages/kubernetes/networking/secure-cluster-with-private-network.mdx). Het type `nodeport` van de spike werkt daar dus niet vanaf het internet |
| Resources van een broker | Niets in de overlay | De base zet een request van 500m en 2Gi, een limiet van 2Gi en een heap van 1 GiB. De spike mat met die waarden een verbruik tot 57m en 1244Mi |
| Login | mTLS per gebruiker | De [verkenning](2026-12-24-scaleway-verkenning.md) stelde SCRAM per gebruiker voor. Het profiel gebruikt mTLS, en dat is hier gemeten met de drie testclients van #165. De clients van de demo loggen nog in met SASL en gaan eerst over op mTLS |

#### Overige resources op beide clouds

De entity operator heeft in de base geen request, en de scheduler houdt daar dus geen ruimte voor vrij.
Geef de topic operator en de user operator in de overlay elk een request van 50m CPU en 256Mi geheugen.
Dat ligt net boven het gemeten verbruik van 4m en 206Mi tot 219Mi, en deze waarden zijn een voorstel dat niet is getest.
Houd voor de operator van Strimzi de waarden van de Helm-chart aan, want het gemeten verbruik van 280Mi past daarin.
Het verbruik van Kafka Connect is niet gemeten, dus #346 en #350 bepalen die waarde zelf.
De schijf van 20Gi uit de base is ruim voor een testrun, want de spike gebruikte 39M per broker.
Of het lakehouse en de rest van de integratielaag naast de brokers op drie nodes passen, is niet gemeten.
