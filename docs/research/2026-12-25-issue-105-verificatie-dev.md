# De integratielaag draait op dev, uitgerold door Flux, en levert na een wijziging in de HR-bron een CSV-bestand af

Op 25 december 2026 is de integratielaag van pad D voor het eerst op dev geïnstalleerd, met chart `integration-chart` `0.1.0-rc.9`.
Flux installeerde alles uit git, en niemand draaide een handmatige `helm install`.
Een nieuwe achternaam in de HR-bron liep via Debezium, Kafka, Dagster en Camel naar een CSV-bestand op de SFTP-ontvanger.
Daarna is Kafka weer uitgezet, want de dienst kost € 609,26 per maand zolang hij bestaat.
Hij bestond ongeveer 31 minuten, wat neerkomt op ongeveer € 0,43.

Deze notitie hoort bij [#105](https://github.com/ceferonl/polder/issues/105).
Het ontwerp staat in [de spec](../specs/2026-12-23-issue-105-integratielaag-dev-design.md), en de bediening in [het runbook](../06-deployment.md#kafka-on-dev).
Alle tijden zijn UTC en alle bedragen zijn zonder btw.
De data is synthetisch.

## Versies

Doel: het integratiecluster van dev bij OVHcloud, in regio RBX.
De integratielaag was een verse installatie.
Het dataplatform op dev kreeg eerder die ochtend een upgrade van `srdp-chart` `0.1.0-rc.7` naar `0.1.0-rc.9`.

| Onderdeel | Versie |
|---|---|
| Kubernetes, beide clusters | v1.35.11, op Managed Kubernetes Service (MKS) met het plan `standard` |
| Node van het integratiecluster | 1 × `b3-8` |
| Flux op het integratiecluster | 2.10.0, met de `flux` CLI 2.10.2 op de host |
| External Secrets | chart 2.15.0 |
| `integration-chart` en `srdp-chart` | `0.1.0-rc.9` |
| Managed Kafka | 4.3, plan `production`, 3 nodes `b3-8` |
| Kafka Connect | 4.4.0, uit `dhi.io/kafka` |
| Debezium | 3.8.0.Final |
| Camel | 4.22.3 |
| Gravitee APIM CE | 4.14.17, met chart `apim` 4.14.17 |

De pods draaiden precies de images die de job `verify` van [de release-run](https://github.com/ceferonl/polder/actions/runs/51746892751) controleerde.

| Image, versie `0.1.0-rc.9` | Digest |
|---|---|
| `kafka-connect` | `sha256:2d137ce847e942911f0eae7c7cf1e5feeeed7b01fd647c267ce89d4549bcf36f` |
| `uc3` | `sha256:4e24a7287cae08c3763d7ff75f4f79acbedb364c02f6fcea4b4201f7faa7c441` |
| `camel` | `sha256:e5a181989a0f4872cf987f2a783eadac348447febab12dda352938bfb3c5249d` |
| `soap-stub` | `sha256:854cb8dce83a338fc7ad99e0fa72fa7820bd6c52083abdd7cccf51a4778eba82` |
| `uc3-sftp-receiver` | `sha256:e7b94a92d471eb86becf09b93ba3ded07c7e91e457532b96ffbb297da43f7bf9` |
| `gravitee-setup` | `sha256:96e5f92222ae64d04a5cedd5f77f53ab6fb81d1e912ec632f07cf4a754bcaa74` |

Debezium draait in een eigen Kafka Connect op het integratiecluster, en niet in de managed Kafka Connect van OVHcloud.
De reden staat als keuze D9-1 in [de spec](../specs/2026-12-23-issue-105-integratielaag-dev-design.md).

## Verloop

| Tijd | Stap | Uitkomst |
|---|---|---|
| 08:24 | Plannen van pad C en pad D | Geen wijziging |
| 08:24 | Geforceerde reconcile van `gravitee` | `Ready` |
| 08:25 | Geforceerde reconcile van `integration` | Eerste installatie geslaagd in 32 s, `gravitee-setup` klaar |
| 08:25 | `just padd-kafka-up dev --yes --issue 105` | Klaar in 9 min 22 s, met 36 resources. De Kafka-dienst zelf vroeg 6 min 39 s |
| 08:35 | `just padd-netcheck dev` | Elke controle `OK`, ook `kafka mTLS` en `kafka zonder certificaat` |
| 08:35 | `just padd-soap-send dev` | Nieuw bericht op `srdp.hr.contract.changed` |
| 08:35 | `just padd-uc3-check dev` | Na 8 min 22 s stond er een nieuw CSV-bestand met 200 medewerkers en een regel met kolomnamen |
| 08:44 | `just padd-uc3-replay dev` | Job klaar na 31 s, zonder mislukte levering om te herstellen |
| 08:37 tot 08:54 | Opname van [video 7](../demo/videos.md#video-7-de-integratielaag-op-dev), met een tweede controle van UC3 en SOAP | Klaar, 61,7 s. UC3 leverde om 08:53 een bestand met alleen de gewijzigde medewerker, en er kwam weer een bericht op Kafka |
| 08:55 | `just padd-kafka-down dev` | Klaar in 2 min 21 s met exitcode 0. De 36 resources zijn weg, de state is leeg en het slot `hr_cdc` bestaat niet meer |
| 09:00 | Eerste run van `chain_job` zonder Kafka | Geslaagd in 2 min 11 s, met de stap `hr_bronze` van pad A |

Flux had de HelmRelease `gravitee` die nacht al vier keer geprobeerd en daarna opgegeven.
De Secrets voor Gravitee kwamen pas om 06:42 op het cluster, en daarna startten de pods direct.
Daarom was één geforceerde reconcile nodig, en die leest dezelfde commit uit git.

De controle van UC3 gaf medewerker `100050` in de bron de achternaam Hofstra.
Het CSV-bestand is daarna met de hand gelezen, en die medewerker staat er met de nieuwe achternaam in.
Run `06a233d7` van `chain_job` las de wijziging via CDC en duurde 3 min 1 s.

## Metingen

| Vraag | Uitkomst |
|---|---|
| Eerste start van de management-API van Gravitee | 83 s van de start van de container tot `Ready`, met 0 herstarts. De startup probe staat 300 s toe, en de log noemt geen `DATABASECHANGELOGLOCK` |
| Verbindingen op de gedeelde Postgres | 62 van de 100 met Gravitee en zonder Kafka, waarvan 20 van Gravitee. Met Debezium en UC3 erbij 67. Na `padd-kafka-down` 71, waarvan 10 op de database `ods` |
| Geheugen van de node, met Kafka aan | 4006 Mi, dat is 67 %. De grens voor een tweede node is 85 % |
| Standaardlogin van Gravitee | De management-API geeft 401 op `admin`/`admin` en op de drie andere standaardaccounts, vanuit een pod in `integration` |
| Eerste run van `chain_job` na de upgrade van `srdp-chart` | Geslaagd in 2 min 17 s, zonder `OOMKilled` |

## Wat er blijft draaien

Kafka is weg, en Kafka Connect, UC3 en Camel hebben weer 0 replica's.
`hr` leest de bron weer zonder Kafka.
Op het integratiecluster draaien Gravitee en de SFTP-ontvanger door.
De prijzen komen uit de publieke catalogus van OVHcloud, gelezen op 25 december 2026, met 730 uur per maand.

| Onderdeel | Per maand |
|---|---|
| MKS, plan `standard` | € 65,70 |
| 1 node `b3-8` | € 37,38 |
| Gateway, model S | € 2,00 |
| Schijf van 1 GB voor de SFTP-ontvanger | € 0,09 |
| **Totaal** | **€ 105,17** |

Het totaal telt het publieke IP-adres van de gateway niet mee.
De catalogus noemt voor een publiek IP-adres € 0,0027 per uur, dus € 1,97 per maand.
Niet gemeten is of OVHcloud dat voor deze gateway rekent.

## Bevindingen

- Gravitee gebruikt nog de standaardsleutel voor versleutelde API-eigenschappen.
  Er is nu geen versleutelde eigenschap, en [#508](https://github.com/ceferonl/polder/issues/508) zet een eigen sleutel.
- De webserver van Dagster toonde na de herstart van `hr` nog de oude lijst met sensoren.
  De daemon draaide de nieuwe sensoren wel, en na een reload van de code location stonden ze ook in de UI.
  Het runbook noemt dit nu.

## Wat niet getest is

- Het herstel van een mislukte levering met `just padd-uc3-replay dev`.
  De Job eindigde zonder fout, maar er stond geen mislukte levering klaar.
- "Remove Kafka by hand" uit het runbook.
- De inhoud van het bericht op `srdp.hr.contract.changed`.
  `padd-soap-send` leest alleen het tijdstip.
- De gateway van buiten het cluster, want hij heeft alleen een `ClusterIP`.
  [#444](https://github.com/ceferonl/polder/issues/444) gaat over een publieke ingang.
- Stage en prod, want die staan in [#280](https://github.com/ceferonl/polder/issues/280).
