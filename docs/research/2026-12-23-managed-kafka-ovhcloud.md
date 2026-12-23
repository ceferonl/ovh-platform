# Spike: managed Kafka bij OVHcloud (#165)

Gemeten op 2026-12-23 vanaf de Beelink, tegen het project `srdp-hhs-demo` bij OVHcloud.
Het ontwerp staat in [de spec](../specs/2026-12-23-issue-165-managed-kafka-spike-design.md).
De recepten staan in het blok "Kafka spike (#165)" van de `Justfile`, de OpenTofu-code in `deploy/opentofu/ovhcloud/kafka-spike/` en de clients in `docs/research/2026-12-23-managed-kafka-ovhcloud/`.
Alle uitvoer in deze notitie is geredigeerd: het project-ID heet `srdp-hhs-demo`, het eigen IP heet `<client-ip>` en een databasehost heet `<host>.database.cloud.ovh.net`.

## Opzet

De spike draait met een tijdelijke OAuth2-client `srdp-hhs-kafka-spike`, die `just kafka-spike-access` met het admin-account maakt.
Die client krijgt één policy, `srdp-hhs-kafka-spike-demo`, met `publicCloudProject:apiovh:*` op alleen het project `srdp-hhs-demo`.

De standaardwaarden van `kafka-spike-apply` zetten fase 1 en fase 3 aan, en de terugval-VM blijft uit.
De API toonde na de apply deze drie diensten, alle drie met status `READY` en netwerk `public`:

| Dienst | Engine en versie | Plan | Flavor | Nodes | Regio |
|:---|:---|:---|:---|---:|:---|
| Kafka | `kafka` 4.2 | `production` | `b3-8` | 3 | `RBX` |
| Kafka Connect | `kafkaConnect` 4.3 | `discovery` | `b3-8` | 1 | `RBX` |
| Postgres | `postgresql` 18 | `essential` | `db1-4` | 1 | `GRA` |

Op Kafka staan vijf topics, elk met replicatie 3, `min_insync_replicas` 2 en één partitie.
Dat zijn `spike.gold.events`, `spike.camel`, `spike.probe`, `spike.hr-cdc.public.employee` en `spike.hr-cdc-managed.public.employee`.
Er zijn vier gebruikers met een eigen certificaat: `spike-connect`, `spike-dagster`, `spike-camel` en `spike-probe`.
De API nam alle zes ACL's aan, ook `admin` voor `spike-connect` op het patroon `spike.connect-*`.
De terugval uit de spec voor die ACL was dus niet nodig, en de worker maakt zijn interne topics zelf.
Een integratie van het type `kafkaConnect` koppelt de managed Connect aan de managed Kafka.

### Beschikbaarheid

`just kafka-spike-availability` gaf deze regels, hier geteld met `sort | uniq -c`:

```text
      4 kafkaConnect advanced b3-16 RBX STABLE
      4 kafkaConnect advanced b3-32 RBX STABLE
      4 kafkaConnect advanced b3-8 RBX STABLE
      4 kafkaConnect discovery b3-16 RBX STABLE
      4 kafkaConnect discovery b3-32 RBX STABLE
      4 kafkaConnect discovery b3-8 RBX STABLE
      4 kafkaConnect production b3-16 RBX STABLE
      4 kafkaConnect production b3-32 RBX STABLE
      4 kafkaConnect production b3-8 RBX STABLE
      2 kafka production b3-8 RBX END_OF_SALE
      6 kafka production b3-8 RBX STABLE
      1 postgresql 18 essential db1-4 BHS STABLE
      1 postgresql 18 essential db1-4 DE STABLE
      1 postgresql 18 essential db1-4 GRA STABLE
      1 postgresql 18 essential db1-4 SBG STABLE
      1 postgresql 18 essential db1-4 SGP STABLE
      1 postgresql 18 essential db1-4 UK STABLE
      1 postgresql 18 essential db1-4 WAW STABLE
```

De regels verschillen per versie en per netwerk (`public` of `private`), en het recept toont die twee velden voor Kafka en Kafka Connect niet.
De ruwe lijst geeft Kafka `production` `b3-8` in RBX voor de versies 3.9, 4.2 en 4.3 met `STABLE`, en voor 4.1 met `END_OF_SALE`.
Kafka Connect is in RBX te bestellen in de versies 3.9 en 4.3.

De beschikbaarheid week op twee punten af van de spec.
Kafka Connect heeft in RBX geen flavor `b3-4`, en het kleinste plan is `discovery` `b3-8`.
De spike gebruikt dat plan, zoals de spec voor fase 3 voorschrijft ("het kleinste plan dat `availability` toont").
Postgres 18 `essential` `db1-4` is niet te bestellen in RBX.
In RBX kent Postgres alleen `discovery`, `production` en `advanced`.
De spike houdt plan en flavor van de spec aan en zet Postgres in GRA, de dichtstbijzijnde regio met `essential` `db1-4`.
De spec noemt geen regio voor Postgres, en GRA ligt vlak bij RBX.
Commit `1a6298a` legt beide keuzes vast, met een tofu-test en een prijs voor `discovery` `b3-8` in `PRICES`.
Sinds die commit toont `kafka-spike-availability` ook de regio's van Postgres `essential` `db1-4`.

### Kosten

`PRICES` in `cost.py` komt uit `GET /order/catalog/public/cloud?ovhSubsidiary=NL`, gelezen op 2026-12-23, zonder btw.
De schatting per maand rekent met 730 uur:

| Dienst | Prijs per node per uur | Nodes | Per uur | Per 730 uur |
|:---|---:|---:|---:|---:|
| Kafka `production` `b3-8` | € 0,2782 | 3 | € 0,8346 | € 609,26 |
| Kafka Connect `discovery` `b3-8` | € 0,2009 | 1 | € 0,2009 | € 146,66 |
| Postgres `essential` `db1-4` | € 0,0746 | 1 | € 0,0746 | € 54,46 |
| Totaal fase 1 en 3 | | | € 1,1101 | € 810,37 |
| Terugval-VM `d2-2`, standaard uit | € 0,0104 | 1 | € 0,0104 | € 7,59 |

De spec rekende voor Kafka Connect met `discovery` `b3-4` à € 77 per maand.
Het kleinste plan dat nu te bestellen is, kost dus ongeveer het dubbele.
Opslag en verkeer komen er nog bij.

Direct na de apply gaf `kafka-spike-cost` deze schatting:

```text
kafka production b3-8 nodes=3 hours=1 EUR 0.83
kafkaConnect discovery b3-8 nodes=1 hours=1 EUR 0.20
postgresql essential db1-4 nodes=1 hours=1 EUR 0.07
total: EUR 1.10
```

Op het project stond al een budgetalert van € 175 per maand, met een vertraging van 3600 seconden, aangemaakt op 2026-12-22.
`kafka-spike-access` maakt alleen een alert als het project er geen heeft, en meldde daarom `budget alert exists`.

### Netwerk

De spike draait op het publieke netwerk van OVHcloud, met IP-restricties.
Kafka en Postgres laten het publieke adres van de Beelink toe, plus de adressen uit DNS van het endpoint van de managed Connect.
De managed Connect laat alleen de Beelink toe.
#105 zet Kafka op het privénetwerk van het integratiecluster in `srdp-hhs-demo`, dus deze opzet test het privénetwerk niet.

## Aan en uit

| Recept | Exitcode | Duur |
|:---|---:|---:|
| `just kafka-spike-access` | 0 | 3,5 s |
| `just kafka-spike-apply`, standaardwaarden, verse installatie | 0 | 580 s |

`kafka-spike-access` maakte de client en de policy elk in minder dan één seconde.
`kafka-spike-apply` draaide in een eigen user-unit via `just kafka-spike-bg`, en `just kafka-spike-bg-wait` gaf eerst 75 en daarna 0.
De apply maakte 21 resources.
De managed Connect kwam eerst, na 3 min 7 s, omdat de IP-restricties van Kafka en Postgres zijn adres uit DNS nodig hebben.
Daarna was Kafka klaar na 4 min 51 s en Postgres na 6 min 15 s.
Gebruikers, topics, ACL's, de database en de integratie duurden elk 10 tot 13 seconden.
