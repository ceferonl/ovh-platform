# OpenLakeForge: wat past bij dit platform

Deze pagina legt vast wat spike [#602](https://github.com/ceferonl/polder/issues/602) mat aan OpenLakeForge, een open source lakehouse op Kubernetes met Dagster, dbt, Iceberg en een keuze uit meer engines.
De spike zoekt uit welke onderdelen wij kunnen overnemen, en niet of OpenLakeForge ons platform vervangt.
Alle data is synthetisch.
Een bewering met "gelezen, niet gedraaid" komt uit broncode of documentatie en is niet gemeten.
De ruwe logs blijven op `demo-host`, in `.data/openlakeforge-spike-logs/`, en staan niet in git.
Cijfers die naar zo'n log verwijzen, zijn vanuit deze repository dus niet na te rekenen.
De bestandsnamen staan erbij voor wie de spike herhaalt.

## Korte uitkomst

1. **Wisselen van engine werkt op de voorbeelddata.**
   Hetzelfde dbt-project gaf op Trino, DuckDB en Polars dezelfde 24 Gold-tabellen.
   Op 14 miljoen gemaakte orderregels bleven Trino en DuckDB gelijk, en week Polars per bedragkolom bij ongeveer 1 procent van de regels een cent af.
2. **Een Gold-build met DuckDB en PyIceberg is één atomaire commit, ook op Lakekeeper.**
   Een afgebroken build laat de tabel heel, en laat wel losse bestanden achter.
   Onze eigen vervanging met `DELETE` en `INSERT` is net zo atomair.
3. **DuckDB gebruikt minder geheugen dan Polars, zoals de maker meldt.**
   Hoe groot het verschil is, staat niet vast.
   Polars raakte bij 14 miljoen regels de limiet van 6 GiB, en DuckDB bleef op 3,1 GiB.
4. **De promotie van een vaste revisie werkt, het onderhoud draaide zonder fouten, en de CLI geeft meer overzicht dan onze recepten.**
   Het onderhoud verwijderde in het cluster niets, en echte verwijdering is alleen gezien met Floe rechtstreeks op Lakekeeper, zonder de ondergrens.
   De promotie vroeg op deze host drie omwegen, en `olf jobs usage` gaf geen uitkomst.
5. **Een verse installatie duurde 14 minuten en 26 seconden.**
   Na alle builds gebruikte het platform in rust 6,6 GiB geheugen en 42 GiB schijf.
   Vlak na de installatie is dat niet gemeten.

Van de acht beoordeelde onderdelen nemen wij er één over, en dat is de omweg waarmee kind op `demo-host` start.
Het [advies per onderdeel](#advies-per-onderdeel) geeft de redenen.

## Versies en host

De broncode staat vast op commit `6f96d68a3e0afe935805f47f24fb13b6bc18748f` van 24 december 2026.
Release `v0.8.0` van 17 december mist de plugin `duckdb_iceberg` en de profielen voor DuckDB en Polars, en kan vraag 1 en 2 dus niet beantwoorden.

Alle metingen zijn van 26 december 2026, op `demo-host`.
Die host heeft 32 CPU's en Fedora 44 met rootless Podman 5.8.4, en `docker` praat via `DOCKER_HOST` met Podman.
Er liep ook ander werk op.

De spike heeft twee opstellingen:

- Een Compose-project met Lakekeeper, PostgreSQL en een lokale S3-server, voor [vraag 2](#vraag-2-duckdb-met-pyiceberg-op-lakekeeper).
- Een eigen kind-cluster met drie nodes en OpenLakeForge met preset `slim`, voor de andere vragen.
  Dat cluster gebruikt Polaris als catalogus.
  `olf`, de CLI van OpenLakeForge, koos zelf kind v0.32.0, Kubernetes v1.36.1, Terraform 1.16.4, Helm 3.18.6 en kubectl 1.31.4.

De versies van de engines staan bij [vraag 1](#opstelling-van-de-vergelijking), en die van de proef met Lakekeeper bij [vraag 2](#opstelling).

## Omwegen op deze host

OpenLakeForge draaide twee keer vanaf nul, met alleen de stage `dev`.
Beide pogingen waren een verse installatie, en in beide slaagde `order_revenue_pipeline`.
In poging 1 waren twee ingrepen met de hand nodig, die daarna in de spikecode zijn gezet.
Poging 2 liep zonder ingreep.

### Tijd per fase

De tijden zijn seconden, gemeten terwijl andere sessies de host ook belastten.

| Fase | Poging 1 | Poging 2 |
|---|---|---|
| `up-toolchain` | 41 | 14 |
| `up-cluster` | 77 | 31 |
| `up-foundation` | 134 | 121 |
| `up-prefetch` | 303 | 281 |
| `up-platform` | 563, afgebroken op de limiet, daarna 93 | 230 |
| `up-artifacts` | 135, mislukt, daarna 52 | 189 |
| `sales_core_pipeline` | 86 | 85 |
| `order_revenue_pipeline` | 59 | 47 |
| Van start tot groen, met wachttijd | 29 minuten en 7 seconden | 16 minuten en 47 seconden |

De 93 en 52 seconden van poging 1 zijn geen zuivere fasetijden.
De 93 seconden kwamen na een reparatie met de hand in de nodes, en een deel van het platform stond er toen al.
De 52 seconden kwamen nadat de image al met de hand was gebouwd.
Gebruik voor de tijd per fase daarom poging 2.

`sales_core_pipeline` gaat voor, omdat `order_revenue_pipeline` de tabellen van dat product leest.

### Vooraf toegepast

Deze twee omwegen zaten vanaf de eerste poging in de spike.
De fouten zijn in deze runs dus niet opgetreden en ook niet nagebootst.

- **Fase `up-cluster`: kind op rootless Podman.**
  De [Stackable-spike](../research/2026-12-24-stackable-platform.md) kreeg op deze host `running kind with rootless provider requires setting systemd property "Delegate=yes"`.
  `docker info` meldt via Podman `CPUShares=false`, terwijl de controller `cpu` wel gedelegeerd is.
  Een klein script `docker` vooraan op `PATH` zet dat veld op `true`.
- **Fase `up-foundation`: poort 80 en 443 zijn bezet door de demo.**
  Volgens `tools/olf/olf/infra/deployment/local/foundation.py` stopt `olf` dan met `already in use; the local ingress publishes host ports 80 and 443 through kind` (gelezen, niet gedraaid).
  Die controle geldt niet als het cluster al bestaat.
  De spike maakt het cluster daarom zelf met `127.0.0.1:18480` en `127.0.0.1:18481`, en Terraform neemt het over.
  `OLF_PORT_FORWARD=1` laat `olf` om de ingress heen werken.

### Wat er misging en wat hielp

Alle tijden in deze lijst zijn lokale tijd.

- **Fase `up-platform`, poging 1: de sleutelringen van de kernel raakten op.**
  Pods startten niet, met de fout `unable to join session keyring: unable to create session key: disk quota exceeded`.
  Elke container maakt een sleutelring, en `kernel.keys.maxkeys` staat op 200 per gebruiker voor alle rootless containers samen.
  Andere containers op de host stonden al op ongeveer 170, een stand die in de sessie is genoteerd en niet in de logs staat.
  Bijna de helft daarvan kwam van achtergebleven testcontainers: het opruimen van 78 stuks bracht de stand later die dag van 175 naar 91, en [#603](https://github.com/ceferonl/polder/issues/603) heeft die oorzaak verholpen.
  De fout stond in de events van het cluster, in de status van de pods en in de journals van de node en de host, maar de regels van de pods zijn achteraf overgenomen uit de uitvoer van de sessie.
  Ook andere containers op de host startten niet, met de fout ``crun: join keyctl `<container-id>`: Disk quota exceeded``.
  Dat trof vanaf 12:36:59, nog in de fase `up-prefetch`, 41 testcontainers van andere sessies.
  Van 12:41:37 tot 12:45:18 mislukten ook 22 startpogingen van een container van een andere toepassing, en een tweede container van die toepassing startte niet omdat hij op de eerste wacht.
  Beide draaiden bij een controle om 13:31 weer.
  De instelling `NoNewKeyring = true` voor containerd in `kind-config.yaml` laat de pods geen eigen sleutelring meer maken.
  In poging 1 is die instelling met de hand in de draaiende nodes gezet, en daarna slaagde `up-platform` om 12:50.
  Poging 2 bewijst minder, want een andere sessie ruimde van 12:52 tot 12:54 de 78 testcontainers op, en poging 2 begon pas om 13:02.
  De hoogste stand was toen 112 van de 200, bij losse metingen die in de sessie zijn genoteerd.
- **Fase `up-artifacts`, poging 1: de image van de projectcode ontbrak na een geslaagde build.**
  De fout was `failed to find image ghcr.io/openlakeforge/openlakeforge/project-code:local`.
  `olf` zet zelf `DOCKER_BUILDKIT=1`, en op deze host bouwt BuildKit in een aparte buildx-container die de image niet teruggeeft.
  Het script `docker` zet `DOCKER_BUILDKIT=0`, zodat Podman bouwt.
  Vóór die aanpassing kwamen twee builds per ongeluk in de gedeelde buildx-container terecht.
  Hun cache is daar blijven staan, omdat die container niet van de spike is.
- **Fase `down`, na poging 1: `olf` legt niet al zijn images vast.**
  Er was geen foutmelding, maar een image met de naam `olf.local/project-code` bleef achter.
  Die naam staat niet in de lijst van `olf` met images op de host.
  `spike.sh down` verwijdert die naam nu zelf.
  Bij het opruimen na poging 2 verwijderde `down` zo vijf van die namen.

### Wat `NoNewKeyring` verzwakt

Dit punt is gelezen in runc v1.4.2 en containerd v2.3.1, niet apart getest.
containerd geeft de instelling door als `--no-new-keyring` van runc.
runc maakt dan geen nieuwe sessiesleutelring, en de container erft de ring van het proces dat hem start.
Containers op dezelfde node verliezen zo hun eigen sessiesleutelring.
Die scheiding is zwakker dan met de configuratie van OpenLakeForge zelf.
De broncode van runc noemt de bescherming van een eigen ring zelf "marginal", omdat de rechten van de gebruiker de echte grens zijn.
De instelling is een omweg voor deze gedeelde host en geen instelling voor productie.
In productie past een hogere `kernel.keys.maxkeys` op de node beter.

### Controle met de suite van OpenLakeForge

`olf infra e2e run --env local --suite full --checks core --group data` is niet afgerond.
De spike brak de suite na 9 minuten af, tijdens het onderhoud op Silver en Gold.
Tot dat punt meldde de suite geen fout: pods, namespaces, alle productpijplijnen en de tabellen in Silver en Gold waren gecontroleerd.
De drills en de overige groepen zijn niet gedraaid.

### Herkomst van de binaries

De eerste twee punten zijn gelezen in de broncode en niet apart getest.

- Terraform komt van `releases.hashicorp.com`, Helm van `get.helm.sh`, kubectl van `dl.k8s.io` en kind van `github.com`.
- `olf` vergelijkt elke download met een sha256 uit `release/component-catalog.yaml` en stopt bij een verschil.
  Bij later gebruik controleert `olf` alleen of het bestand bestaat en uitvoerbaar is.
- De providers van Terraform voor het platform staan vast in `.terraform.lock.hcl`, en Terraform meldde ze als `signed by HashiCorp`.

## Vraag 1: hetzelfde dbt-project op drie engines

De vraag is of hetzelfde dbt-project op Trino, DuckDB en Polars dezelfde Gold-tabellen bouwt.

**Ja, op de voorbeelddata van OpenLakeForge.**
Alle 24 Gold-tabellen hadden op de drie engines dezelfde kolommen, dezelfde typen, evenveel rijen en dezelfde checksum per kolom.
Dat zijn 169 kolommen en 2.755 rijen, waarvan 2.557 in `dim_date`.
Het dbt-project bleef daarbij ongewijzigd ten opzichte van de vastgezette commit.
De uitkomst geldt niet voor elke invoer.
Drie modellen berekenen een percentage met een gemiddelde dat Trino op één decimaal afrondt en de andere twee engines niet.
Bij twee van de drie tickets op tijd geeft Trino 0,7, en DuckDB en Polars geven 0,667.
Dat kan een account in een andere klasse van `churn_risk` zetten.
De voorbeelddata bevat zo'n geval niet, zie [Waar de engines kunnen verschillen](#waar-de-engines-kunnen-verschillen).
Op 14 miljoen gemaakte orderregels bouwden Trino en DuckDB dezelfde tabellen, en week Polars per bedragkolom bij ongeveer 1 procent van de regels een cent af.
Dat staat bij [Vergelijking op gemaakte data](#vergelijking-op-gemaakte-data).

- **Werkt:** wisselen met één instelling, en gelijke tabellen op de voorbeelddata.
- **Vraagt een omweg:** het dbt-project heeft macro's van dbt, een eigen macro voor DuckDB en een eigen profiel per engine nodig, zie [de wijzigingen](#wat-het-dbt-project-ervoor-nodig-had).
  Dat werk zat al in de vastgezette commit.
- **Faalt:** gelijke bedragen op Polars zodra er een halve cent af te ronden is.

### Opstelling van de vergelijking

De meting liep in het kind-cluster van poging 2, een verse installatie met preset `slim`.
De volgorde was Trino, DuckDB, Polars en nogmaals Trino, met per engine de vier productpijplijnen na elkaar.

| Onderdeel | Versie |
|---|---|
| Trino | 484 |
| DuckDB | 1.5.6 |
| Polars | 2.1.0 |
| PyIceberg | 0.12.0 |
| dbt-core | 1.11.17 |
| dbt-trino, dbt-duckdb, dbt-polars | 1.10.2, 1.12.0, 0.7.0 |

- De stap `engine <naam>` zet alleen `spec.compute.engine` in `openlakeforge.yaml` en draait de fase `artifacts`.
  Een wijziging in Terraform was niet nodig.
- Elke run telt alleen als elke dbt-opdracht in de log de gekozen adapter noemt, zoals `Registered adapter: duckdb=1.12.0`.
  Vier van de 16 logs missen de slotregel van dbt met het aantal geslaagde tests, en de oorzaak is niet uitgezocht.
  Voor die vier runs telt de status `SUCCESS` van Dagster, samen met de commit per tabel hieronder.
- Na elke engine las dezelfde Trino alle tabellen, met `DESCRIBE` en `checksum()` per kolom.
  Elke Gold-tabel moest een commit hebben van na de wissel, zodat een tabel van de vorige engine niet meetelt.
  De snapshots bevestigen dat: elke build schreef alle 24 tabellen opnieuw.
  Ze staan in `gold-snapshots.jsonl` en geteld per build in `gold-snapshots-per-build.txt`.
- Silver is de invoer, en de 15 Silver-tabellen waren bij alle vier de builds gelijk.
- De tweede run op Trino gaf dezelfde uitkomst als de eerste.
  Geen enkel Gold-model gebruikt een laadtijd, run-id of `current_timestamp`, dus er is geen kolom overgeslagen.
- Ook de rijen zelf waren gelijk: de vier bestanden met alle gesorteerde rijen hebben dezelfde sha256.

Commentaar bij tabellen en kolommen, partities en de indeling van de bestanden zijn niet vergeleken.

De eerste DuckDB-ronde is niet gebruikt, omdat pijplijnen elkaar daarin overlapten.
De tweede ronde liep na elkaar en staat in de tabel.

### Uitkomst per tabel

Een cel geeft het aantal rijen en een korte hash over de checksums van alle kolommen.
De typen en de checksum per kolom staan per engine in `gold-<engine>.json` in de map met logs.

| Tabel | Kolommen | Typen | Trino | DuckDB | Polars | Trino, controle |
|---|---|---|---|---|---|---|
| `customer_health_gold.fct_nps_responses` | 4 | gelijk | 10, `5cce2864` | 10, `5cce2864` | 10, `5cce2864` | 10, `5cce2864` |
| `customer_health_gold.fct_subscriptions` | 7 | gelijk | 8, `78c60ea2` | 8, `78c60ea2` | 8, `78c60ea2` | 8, `78c60ea2` |
| `customer_health_gold.fct_support_tickets` | 6 | gelijk | 12, `0abe3e2b` | 12, `0abe3e2b` | 12, `0abe3e2b` | 12, `0abe3e2b` |
| `customer_health_gold.mart_churn_risk_by_segment` | 6 | gelijk | 6, `9f178f3f` | 6, `9f178f3f` | 6, `9f178f3f` | 6, `9f178f3f` |
| `customer_health_gold.mart_customer_health_score` | 12 | gelijk | 8, `69f092d5` | 8, `69f092d5` | 8, `69f092d5` | 8, `69f092d5` |
| `customer_health_gold.mart_support_sla_by_customer` | 9 | gelijk | 12, `b4ebba87` | 12, `b4ebba87` | 12, `b4ebba87` | 12, `b4ebba87` |
| `inventory_reliability_gold.dim_supplier` | 4 | gelijk | 5, `b71bcfb2` | 5, `b71bcfb2` | 5, `b71bcfb2` | 5, `b71bcfb2` |
| `inventory_reliability_gold.dim_warehouse` | 4 | gelijk | 5, `89aa4a85` | 5, `89aa4a85` | 5, `89aa4a85` | 5, `89aa4a85` |
| `inventory_reliability_gold.fct_inventory_snapshots` | 7 | gelijk | 15, `a4953fc8` | 15, `a4953fc8` | 15, `a4953fc8` | 15, `a4953fc8` |
| `inventory_reliability_gold.fct_purchase_order_receipts` | 11 | gelijk | 10, `7b539bf9` | 10, `7b539bf9` | 10, `7b539bf9` | 10, `7b539bf9` |
| `inventory_reliability_gold.fct_stockout_events` | 6 | gelijk | 7, `fa4b9b37` | 7, `fa4b9b37` | 7, `fa4b9b37` | 7, `fa4b9b37` |
| `inventory_reliability_gold.mart_inventory_position` | 10 | gelijk | 7, `f3ef7a68` | 7, `f3ef7a68` | 7, `f3ef7a68` | 7, `f3ef7a68` |
| `inventory_reliability_gold.mart_stockout_risk` | 10 | gelijk | 7, `b4a721b5` | 7, `b4a721b5` | 7, `b4a721b5` | 7, `b4a721b5` |
| `inventory_reliability_gold.mart_supplier_delivery_reliability` | 9 | gelijk | 5, `f9e04671` | 5, `f9e04671` | 5, `f9e04671` | 5, `f9e04671` |
| `order_revenue_gold.mart_order_revenue_by_account_segment` | 4 | gelijk | 6, `5ecaf257` | 6, `5ecaf257` | 6, `5ecaf257` | 6, `5ecaf257` |
| `order_revenue_gold.mart_order_revenue_by_channel` | 7 | gelijk | 11, `38eb7b37` | 11, `38eb7b37` | 11, `38eb7b37` | 11, `38eb7b37` |
| `order_revenue_gold.mart_order_revenue_by_day` | 7 | gelijk | 12, `56b592a4` | 12, `56b592a4` | 12, `56b592a4` | 12, `56b592a4` |
| `order_revenue_gold.mart_order_revenue_margin_by_product` | 8 | gelijk | 8, `6e6330d5` | 8, `6e6330d5` | 8, `6e6330d5` | 8, `6e6330d5` |
| `sales_core_gold.dim_account` | 6 | gelijk | 8, `6af6a273` | 8, `6af6a273` | 8, `6af6a273` | 8, `6af6a273` |
| `sales_core_gold.dim_channel` | 3 | gelijk | 3, `9fcd78df` | 3, `9fcd78df` | 3, `9fcd78df` | 3, `9fcd78df` |
| `sales_core_gold.dim_date` | 7 | gelijk | 2557, `ed7ac555` | 2557, `ed7ac555` | 2557, `ed7ac555` | 2557, `ed7ac555` |
| `sales_core_gold.dim_product` | 4 | gelijk | 8, `d8674c48` | 8, `d8674c48` | 8, `d8674c48` | 8, `d8674c48` |
| `sales_core_gold.dim_promotion` | 3 | gelijk | 4, `300d1e1d` | 4, `300d1e1d` | 4, `300d1e1d` | 4, `300d1e1d` |
| `sales_core_gold.fct_order_lines` | 15 | gelijk | 21, `19079c43` | 21, `19079c43` | 21, `19079c43` | 21, `19079c43` |

### Tijd per pijplijn

De tijden zijn seconden per Dagster-run, op een host die ook ander werk deed, dus dit is geen prestatiemeting.

| Pijplijn | Trino | DuckDB | Polars | Trino, controle |
|---|---|---|---|---|
| `sales_core_pipeline` | 34 | 49 | 50 | 36 |
| `order_revenue_pipeline` | 27 | 33 | 30 | 29 |
| `customer_health_pipeline` | 92 | 69 | 61 | 52 |
| `inventory_reliability_pipeline` | 108 | 79 | 68 | 51 |

### Waar de engines kunnen verschillen

In de builds was geen verschil, dus er is geen verschil tot op rij en kolom te verklaren.
Twee losse proeven met dezelfde versies vonden wel verschillen.
Ze gaven de SQL rechtstreeks aan elke engine, buiten dbt om, en staan in `probe-averages.log` en `probe-expressions.log`.

#### Gemiddelde van 1,0 en 0,0

De uitdrukking `cast(avg(case when … then 1.0 else 0.0 end) as double)` is het grootste verschil.
De proef gebruikte de waarden waar, waar en onwaar.

| Uitdrukking | Trino 484 | DuckDB 1.5.6 | Polars 2.1.0 |
|---|---|---|---|
| Het gemiddelde zelf | 0,7 | 0,6666666666666666 | 0,6666666666666667 |
| `health_score` met drie tickets en de NPS-scores 5, 6 en 6 | 75,0 | 74,33333333333333 | 74,33333333333334 |
| `churn_risk` bij die score | `low` | `medium` | `medium` |

- In Trino heeft het gemiddelde het type `decimal(2,1)`, dus één decimaal, en de cast naar `double` komt daarna.
- Drie modellen gebruiken de uitdrukking: `mart_customer_health_score` en `mart_support_sla_by_customer` voor `sla_rate`, en `mart_supplier_delivery_reliability` voor `on_time_rate`.
- `health_score` telt `sla_rate` twintig keer, en `mart_churn_risk_by_segment` leidt daar `churn_risk` uit af.
- In de voorbeelddata zijn alle drie de kolommen 0, 0,5 of 1, dus daar valt het verschil weg.
- DuckDB en Polars verschillen onderling in het laatste cijfer, en ook dat geeft een andere checksum.
- Met een cast naar `double` binnen het gemiddelde geeft Trino 0,6666666666666666, gelijk aan DuckDB.
  Polars wijkt dan nog af in het laatste cijfer.

#### Afronden op twee decimalen

| Waarde | Type | Trino | DuckDB | Polars |
|---|---|---|---|---|
| 0,0050 | `decimal(18, 4)` | 0,01 | 0,01 | 0,00 |
| -0,0050 | `decimal(18, 4)` | -0,01 | -0,01 | 0,00 |
| 0,0150 | `decimal(18, 4)` | 0,02 | 0,02 | 0,02 |
| 1,005 | `double` | 1,01 | 1,00 | 1,00 |
| -0,125 | `double` | -0,13 | -0,13 | -0,12 |
| 2,675 | `double` | 2,68 | 2,68 | 2,68 |

- De uitkomsten van Polars passen bij afronden naar het even cijfer, en die van Trino en DuckDB op `decimal` bij afronden van nul af.
- `fct_order_lines` rondt zo af in `gross_amount`, `net_amount` en `cost_amount`.
  Bedragen in de voorbeelddata hebben hoogstens twee decimalen, dus daar valt niets af te ronden.
  Met prijzen van drie of vier decimalen kunnen deze kolommen op Polars dus een cent afwijken, en dat gebeurde ook in [een build](#vergelijking-op-gemaakte-data).
- `fct_order_lines`, `dim_account` en `fct_subscriptions` zetten bedragen uit Silver, die `double` zijn, om naar `decimal(18, 2)`.

#### Overige uitdrukkingen

Alle gemiddelden, delingen, sommen en afrondingen in de 24 modellen zijn nagelopen.

| Uitdrukking | Waar | Uitkomst van de proef |
|---|---|---|
| `avg` van gehele getallen | `avg_nps`, `avg_resolution_hours`, `avg_days_late` | gelijk, 1,6666666666666667 bij 1, 2 en 2 |
| `avg` van `double` | `avg_health_score` | gelijk bij dezelfde drie waarden |
| `sum` van `decimal(18, 2)`, daarna naar `double` | de bedragen in de vier tabellen van `order_revenue` | gelijk |
| `sum` van `double` | `monthly_recurring_revenue` | gelijk bij drie waarden |
| Deling door 3 met `floor()` | `fiscal_quarter` in `dim_date` | gelijk in de builds, over alle 2.557 dagen |

- Een som of gemiddelde van `double` hangt af van de volgorde van optellen, zoals `arr_at_risk` en `avg_health_score`.
  Bij dit kleine aantal rijen gaf dat geen verschil, en grotere aantallen zijn hier niet gemeten.
- `mart_inventory_position` kiest de laatste stand met `row_number()` op alleen de datum.
  Bij twee standen op dezelfde dag ligt de keuze niet vast, ook niet op één engine (gelezen, niet gedraaid).

### Vergelijking op gemaakte data

De voorbeelddata rondt nooit af, dus deze vergelijking gebruikt 14 miljoen gemaakte orderregels met prijzen van vier decimalen.
Bij 2 procent van de regels is een bedrag vóór het afronden precies een halve cent.
Elke engine bouwde alle 24 Gold-tabellen, en daarna las Trino elke rij van elke tabel voor de checksums.
Trino draaide zijn eigen build in de maat `medium`, om de reden bij [vraag 3](#geheugen-en-bouwtijd-bij-14-miljoen-regels).
De 15 Silver-tabellen waren bij de drie builds gelijk.

- **Trino en DuckDB gaven 0 verschillen**, ook in `fct_order_lines` met 14 miljoen rijen.
- **Polars gaf 8 afwijkende kolommen in 5 tabellen.**
  De typen en de aantallen rijen waren overal gelijk.

| Tabel | Kolom | Rijen die verschillen van Trino | Grootste verschil per rij |
|---|---|---|---|
| `fct_order_lines` | `gross_amount` | 139.942 van 14.000.000 | 0,01 |
| `fct_order_lines` | `net_amount` | 140.341 van 14.000.000 | 0,01 |
| `mart_order_revenue_by_account_segment` | `net_revenue` | 6 van 6 | 351,86 |
| `mart_order_revenue_by_channel` | `net_revenue` | 36 van 36 | 44,84 |
| `mart_order_revenue_by_day` | `gross_revenue` | 2.190 van 2.190 | 1,06 |
| `mart_order_revenue_by_day` | `net_revenue` | 2.190 van 2.190 | 1,02 |
| `mart_order_revenue_margin_by_product` | `net_revenue` | 8 van 8 | 177,89 |
| `mart_order_revenue_margin_by_product` | `gross_margin` | 8 van 8 | 177,89 |

- Alle afwijkende regels liggen precies op een halve cent, en van zulke regels wijkt de helft af.
  Dat past bij afronden naar het even cijfer: 1 keer 94,9450 is 94,95 in Trino en 94,94 in Polars.
- Polars rondt daarbij steeds naar beneden af ten opzichte van Trino, dus de verschillen tellen op in plaats van weg te vallen.
  Op een netto omzet van 8,76 miljard is Polars in totaal 1.403,41 lager.
- `cost_amount` verschilde niet, want de kostprijzen in de voorbeelddata hebben twee decimalen.
- De documentatie van OpenLakeForge waarschuwt voor dit verschil van een cent bij Polars.
- De tabellen van `customer_health` en `inventory_reliability` draaiden op de voorbeelddata.
  Het verschil in het gemiddelde van 1,0 en 0,0 is dus nog steeds alleen in de losse proef gezien.

De aantallen en bedragen staan in `diff-polars-14.log`.

### Wat het dbt-project ervoor nodig had

Tussen `v0.8.0` en de vastgezette commit wijzigden zeven bestanden in `lakehouse_code/gold`, volgens `git diff v0.8.0 6f96d68a -- lakehouse_code/gold`.
De kolom "Bewijs" zegt of de noodzaak in de proef is gezien.
Bij "gelezen, niet gedraaid" komt de noodzaak uit de commit van OpenLakeForge.

| Wijziging | Nodig voor | Bewijs |
|---|---|---|
| `dim_date`: `dbt.generate_series` en `dbt.dateadd` in plaats van `sequence` | DuckDB en Polars | proef: `Scalar Function with name sequence does not exist!` in DuckDB en een `SQLSyntaxError` in Polars |
| `dim_date`: `floor()` rond de deling voor het kwartaal | DuckDB | proef: zonder `floor()` krijgen 861 van de 2.557 dagen een ander kwartaal in DuckDB, en 0 in Polars |
| `dim_date`: `dbt.type_string()` in plaats van `varchar` | Spark | gelezen, niet gedraaid: commit `6027c916`; in de proef werkte `varchar` in DuckDB en Polars |
| `mart_customer_health_score`: `dbt.bool_or` in plaats van `bool_or` | Polars | proef: `unsupported function 'bool_or'` in Polars, en DuckDB kent de functie |
| `mart_supplier_delivery_reliability`: `dbt.datediff` in plaats van `date_diff` | Polars | proef: `unsupported function 'date_diff'` in Polars, en DuckDB kent de functie |
| Nieuwe macro `materialization_table_duckdb.sql` | DuckDB | de macro draaide in de builds op DuckDB; alleen de noodzaak is gelezen, niet gedraaid: commit `58aec5ae` zegt dat de Iceberg-schrijver van DuckDB een tabel niet in één commit kan vervangen |
| `dbt_project.yml`: `+file_format` | Spark, met een uitzondering voor Polars | gelezen, niet gedraaid: commits `6027c916` en `1a67f87f`; Spark schrijft alleen Iceberg als dat gevraagd is, en Polars weigert elke waarde |
| `dbt_project.yml` en twee bestanden in `_sources`: geen `database` op Spark | Spark | gelezen, niet gedraaid: commit `6027c916` |

- De fout met het kwartaal is de gevaarlijkste soort, want DuckDB geeft dan geen foutmelding en wel andere cijfers.
  Het gemiddelde van 1,0 en 0,0 is een fout van dezelfde soort, en die staat nog in de vastgezette commit.
- Drie modellen gebruikten SQL die niet op elke engine werkt, en de macro's van dbt lossen dat op zonder aparte versie per engine.
- Buiten het dbt-project horen bij elke engine ook een profiel in `openlakeforge_runtime/dbt/profiles` en, bij DuckDB, de plugin uit vraag 2.

## Vraag 2: DuckDB met PyIceberg op Lakekeeper

De vraag is of een Gold-build van OpenLakeForge met DuckDB en PyIceberg één atomaire commit is, en of dat met Lakekeeper werkt.

**Beide antwoorden zijn ja.**
Een build van 5 miljoen rijen gaf precies één nieuw metadatabestand.
Een build die tijdens het schrijven een `SIGKILL` kreeg, liet het snapshot en de rijen van de tabel ongewijzigd.
Dat gold voor de set `olf` met de versies van OpenLakeForge en voor de set `polder` met de directe pakketten uit onze `uv.lock`.
De transactie met `DELETE` en `INSERT` die polder al heeft, gaf bij een kill dezelfde uitkomst.
Atomair vervangen is dus geen reden om over te stappen.

De plugin is ook bruikbaar voor dbt met `LAKE_FORMAT=iceberg`, waar onze eigen dbt-plugin nu stopt met `NotImplementedError`.
Lakekeeper vraagt daarvoor een andere [login](#login) dan Polaris, en die is hier niet gedraaid.

- **Werkt:** bouwen, herbouwen, kolommen wijzigen, en een heel gebleven tabel na een fout, een kill of een botsende commit.
- **Vraagt een omweg:** onderhoud dat de resten van een afgebroken build opruimt, en een extra stap voor ons [versieregister](#versieregister).
- **Faalt:** lezen met DuckDB 1.5.6 als het warehouse alleen remote signing aanbiedt (HTTP 403), en een kolom van `DECIMAL` naar `VARCHAR` wijzigen.

### Opstelling

De meting liep als verse installatie met `just spike-openlakeforge-run lakekeeper`.
Lakekeeper is v0.15.3 zonder login, met Postgres 17 als catalogus.
De opslag is een lokale S3-server, `pgsty/silo` met release 2026-09-03.
De hele run duurde 4 minuten en 9 seconden, inclusief het downloaden van de pakketten.

| Onderdeel | Set `olf` | Set `polder` |
|---|---|---|
| Python | 3.12.12 | 3.13.11 |
| DuckDB | 1.5.6 | 2.0.0 |
| Extensie `iceberg` van DuckDB | `890b78a9c` | `4c0c0874c4` |
| dbt-core | 1.11.17 | 1.11.14 |
| dbt-duckdb | 1.12.0 | 1.11.1 |
| PyIceberg | 0.12.0 | 0.12.0 |
| PyArrow | 27.0.0 | 24.0.0 |
| Floe | 1.7.0 | niet gebruikt |

De set `polder` zet negen pakketten vast op de versies uit `uv.lock`, en de overige pakketten kunnen afwijken.
De regels `VERSIONS` in de uitvoer noemen elk geïnstalleerd pakket.
De plugin `duckdb_iceberg` en de macro's komen ongewijzigd uit OpenLakeForge.
De plugin schrijft in de spike blokken van 16 MiB, en de standaard is 128 MiB.
Het warehouse heeft dezelfde instellingen als dat van polder, dus zonder STS en zonder remote signing.

### Uitkomst per scenario

Een metadatabestand is één commit in de catalogus.
Een wees is een object in de map van de tabel waar geen enkel bewaard snapshot naar verwijst.

| Scenario | Set | Uitkomst van de build | Rijen voor en na | Nieuwe metadatabestanden | Nieuwe snapshots | Nieuwe databestanden | Nieuwe wezen |
|---|---|---|---|---|---|---|---|
| `first-build` | beide | geslaagd | geen tabel, 5.000.000 | 1 | 14 | 14 | 0 |
| `rebuild` | beide | geslaagd | 5.000.000, 5.000.000 | 1 | 15 | 14 | 0 |
| `sql-error` | `olf` | `Binder Error` | 5.000.000, 5.000.000 | 0 | 0 | 0 | 0 |
| `error-while-writing` | `olf` | `Invalid Input Error: late row` | 5.000.000, 5.000.000 | 0 | 0 | 2 | 8 |
| `killed-while-writing` | beide | exit -9 | 5.000.000, 5.000.000 | 0 | 0 | 2 | 8 |
| `rebuild-after-kill` | beide | geslaagd | 5.000.000, 4.000.000 | 1 | 12 | 11 | 0 |
| `killed-delete-insert`, met kill | `olf` | exit -9 | 5.000.000, 5.000.000 | 0 | 0 | 11 | 22 |
| `killed-delete-insert`, met kill | `polder` | exit -9 | 5.000.000, 5.000.000 | 0 | 0 | 1 | 2 |
| `killed-delete-insert`, daarna zonder kill | `olf` | geslaagd | 5.000.000, 5.000.000 | 1 | 2 | 11 | 0 |
| `killed-delete-insert`, daarna zonder kill | `polder` | geslaagd | 5.000.000, 5.000.000 | 1 | 2 | 1 | 0 |

Waar "beide" staat, gaven de twee sets dezelfde getallen.
Na `rebuild-after-kill` klopten alle 4 miljoen waarden van `order_id`.

### Stand na een afgebroken build

- Bij een bestaande tabel blijft het oude snapshot het huidige, en alle oude rijen zijn leesbaar.
- Bij een eerste build ontstaat geen tabel, want `load_table` geeft `NoSuchTableError`.
- De kill viel nadat twee van de 14 blokken geschreven waren, en andere momenten zijn niet gemeten.
- Een afgebroken build ruimt niets op.
  Van een bestaande tabel blijven 8 objecten achter, waarvan 2 databestanden.
- Van een eerste build blijven 6 objecten achter, waarvan 2 databestanden.
  De volgende build van dezelfde tabel krijgt een andere map, dus die 6 liggen buiten elke tabel.
  Floe zoekt alleen in de map van een bestaande tabel en vindt ze dus niet (gelezen, niet gedraaid).

### Vergelijking met `DELETE` plus `INSERT`

`killed-delete-insert` volgt `IcebergCatalog.replace_table` van polder, met de kill na de `INSERT` en vóór de `COMMIT`.
Het scenario voert dezelfde SQL uit, zonder de code van polder zelf aan te roepen.

| Punt | Plugin van OpenLakeForge | `DELETE` plus `INSERT` van polder |
|---|---|---|
| Tabel na een kill | ongewijzigd | ongewijzigd |
| Commits op de tabel per vervanging | 1 | 1 |
| Snapshots per vervanging van 5 miljoen rijen | 15, bij blokken van 16 MiB | 2 |
| Tussenstanden in de historie | een lege tabel en 13 deels gevulde tabellen | een lege tabel |
| Oude rijen | de oude databestanden vervallen uit het nieuwe snapshot | de oude databestanden blijven met deletebestanden in de tabel, zie [de probe](iceberg-probe.md#vraag-2-snapshots-per-overschrijving) |

`replace_table` doet daarna nog een tweede commit, voor het versieregister (gelezen, niet gedraaid).
Een kill tussen die twee commits is niet gemeten.

Een lezer van de huidige tabel ziet de tussenstanden nooit.
Wie een ouder snapshot kiest, kan wel een deels gevulde tabel krijgen (gelezen, niet gedraaid).
Een regel die de laatste 10 snapshots bewaart, bewaart bij 15 snapshots per build dus nog geen volledige vorige versie.

### Andere kolommen

`schema-change` draaide met de set `olf`, met elke wijziging op het resultaat van de vorige.

| Wijziging | Uitkomst | Nieuwe metadatabestanden |
|---|---|---|
| Kolom weg | werkt | 1 |
| Kolom erbij | werkt | 1 |
| `INTEGER` naar `BIGINT` | werkt | 1 |
| `DECIMAL(18,2)` naar `VARCHAR` | `Cannot change column type: amount: decimal(18, 2) -> string` | 0 |

`plan_alterations` van polder vervangt in het laatste geval de kolom door een nieuwe (gelezen, niet gedraaid).

### Een tweede schrijver

Alleen de set `olf` draaide dit scenario, op tabellen van 1.000 rijen en met één blok per build.
`conflicting-commit` liet een andere PyIceberg-client committen nadat de plugin zijn blokken had geschreven en voordat hij committe.

| Commit van de ander | Uitkomst van de build | Werk van de ander |
|---|---|---|
| `append` van één rij | `ValidationException: Added data files were found matching the filter` | bewaard |
| `overwrite` met één rij | `ValidationException: Added data files were found matching the filter` | bewaard |
| een tabeleigenschap | geslaagd, met de 2.000 nieuwe rijen | bewaard |

Bij die ene `append` en die ene `overwrite` overschreef de build de rijen van de ander niet.
De controle op nieuwe databestanden geldt alleen bij isolatieniveau `serializable`, de standaard van PyIceberg (gelezen, niet gedraaid).
Het niveau `snapshot` en grotere tabellen zijn niet gemeten.
De fout is een `ValidationException`, terwijl het plan een `CommitFailedException` verwachtte.
PyIceberg 0.12.0 vangt de eerste `CommitFailedException` zelf op en probeert de commit opnieuw.
Bij die herhaling controleert het of er intussen databestanden bij kwamen, en dan stopt het.
Na de fout blijft één databestand als wees achter, want PyIceberg ruimt alleen de manifesten op.

### Toegang tot de opslag

Alleen de set `olf` draaide deze scenario's, dus het lezen met DuckDB geldt hier voor versie 1.5.6.
Lakekeeper stuurt per tabel instellingen mee, en die gaan in PyIceberg voor op het profiel.
De header `X-Iceberg-Access-Delegation` veranderde de namen van die instellingen in geen van de drie warehouses.
De instellingen van het warehouse bepalen dus wat er gebeurt.

| Warehouse | Profiel | Schrijven met PyIceberg | Lezen met DuckDB | Wat Lakekeeper meestuurt |
|---|---|---|---|---|
| zonder STS en remote signing, zoals bij polder | `keyed` | werkt | werkt | adres en regio, zonder sleutel |
| zonder STS en remote signing | `vended` | `ACCESS_DENIED` | niet bereikt | adres en regio, zonder sleutel |
| met STS | `vended` | werkt | werkt | een tijdelijke sleutel met `s3.session-token` |
| zonder STS, met remote signing | `vended` | werkt | HTTP 403 op de manifestlijst | `s3.signer` en `py-io-impl` |

- Het profiel `keyed` geeft PyIceberg een eigen S3-sleutel en zet de header op null.
  Op het warehouse zonder STS en remote signing slaagde een `append` ook met de standaardheader, dus daar is null niet nodig.
- DuckDB krijgt in dat profiel een S3-secret en `access_delegation_mode: none`.
  Zonder die modus gebruikt DuckDB 2.0.0 het secret niet, zoals [de probe](iceberg-probe.md#duckdb-logt-in) mat.
- De HTTP 403 komt doordat DuckDB 1.5.6 zonder sleutel leest.
  De melding is `No credentials are provided`, want Lakekeeper stuurt bij remote signing alleen het adres van de ondertekenaar mee.
- Zet remote signing uit in een warehouse dat met eigen sleutels werkt, zoals polder al doet.
  Met remote signing aan kiest Lakekeeper via `py-io-impl` de ondertekende route, ook als het profiel een sleutel noemt.
  PyIceberg opende de tabel toen met `FsspecFileIO`, en zonder remote signing met `PyArrowFileIO`.
- Met remote signing kan PyIceberg geen objecten verwijderen.
  Lakekeeper antwoordt met `Delete requests require a body`, omdat PyIceberg de inhoud van het verzoek niet meestuurt.
- Onderhoud met Floe verwijdert via PyIceberg en heeft dus een eigen of een tijdelijke sleutel nodig.

### Onderhoud met Floe

`maintenance` draaide met de set `olf` op de tabel met 41 snapshots en 16 wezen.

| Stap | Uitkomst |
|---|---|
| `maintain_table` met 0 dagen en 1 snapshot | geweigerd met `snapshot expiry below the retention floor`, minimaal 7 dagen en 10 snapshots |
| `maintain_table` met de standaardwaarden | 0 snapshots verlopen, want alle waren jonger dan 7 dagen, en 0 objecten verwijderd, want de 16 wezen waren jonger dan de wachttijd van 3 dagen |
| `expire_snapshots` met 0 dagen | 40 snapshots verlopen en 0 objecten verwijderd |
| `remove_orphans` met 0 dagen | 114 objecten verwijderd, en alle 114 zijn uit de opslag weg |

Het aantal objecten ging van 140 naar 27, en de tabel gaf daarna nog steeds 4.000.000 rijen.
De ruimte komt dus pas vrij bij `remove_orphans`.
De functies `expire_snapshots` en `remove_orphans` hebben zelf geen ondergrens.
`remove_orphans` zonder wachttijd kan de bestanden van een lopende build verwijderen (gelezen, niet gedraaid).

### Overige bevindingen

- `CREATE TABLE ... AS` op Lakekeeper faalt in DuckDB 1.5.6 met `Failed to create directory "data"`, en werkt in 2.0.0.
  Dat laatste mat ook [de probe](iceberg-probe.md#vraag-2-snapshots-per-overschrijving).
  In een losse controle, bewaard als `probe-create-table-as.log`, stuurde DuckDB 1.5.6 geen verzoek om de tabel te maken voordat het ging schrijven.
  De oorzaak in de extensie is niet uitgezocht.
  `killed-delete-insert` gebruikt daarom `CREATE TABLE` en `INSERT`.
- De macro van OpenLakeForge eist een map per product, zodat het schema hier `spike_gold` heet.

### Login

Deze paragraaf is gelezen, niet gedraaid.
De spike draaide zonder login.

OpenLakeForge haalt vóór elke dbt-run zelf een token op bij Polaris en zet dat als `token` in het profiel.
Lakekeeper vraagt in polder een OAuth2-login met een client bij Zitadel.
De plugin geeft al zijn instellingen behalve `chunk_bytes` door aan PyIceberg, dus andere sleutels vragen geen andere code.

| Plaats in het profiel | Bij Polaris | Bij Lakekeeper |
|---|---|---|
| Plugin, voor PyIceberg | `token` | `credential` met `<client-id>:<client-secret>`, `oauth2-server-uri` en `scope` |
| `secrets`, voor DuckDB | `token` | `client_id`, `client_secret`, `oauth2_server_uri` en `oauth2_scope` |
| Eigen CA, voor PyIceberg | geen sleutel in het profiel | `ssl.cabundle` of `REQUESTS_CA_BUNDLE` |
| Eigen CA, voor DuckDB | geen sleutel in het profiel | `SET ca_cert_file` en `SET enable_server_cert_verification = true` |

- Zonder `scope` geeft Lakekeeper HTTP 401, zoals [de probe](iceberg-probe.md#vraag-5-login-en-weigeringen) voor DuckDB en voor PyIceberg via dlt mat.
- `src/srdp/io/lake_dlt.py` bouwt dezelfde sleutels voor PyIceberg al op.
- Met `credential` haalt PyIceberg zelf een nieuw token na een weigering, en met alleen `token` kan dat niet.

### Versieregister

Dit punt is gelezen, niet gedraaid.
`IcebergCatalog.replace_table` schrijft na elke vervanging het laatste snapshot in een registertabel, met `_register_version`.
De plugin roept die functie niet aan, dus een tabel van dbt krijgt geen versie in het register.
`table_versions` geeft voor zo'n tabel een lege lijst.
Een overstap vraagt daarom een extra stap na de commit van de plugin, die alleen het laatste snapshot registreert.

## Vraag 3: geheugen en bouwtijd per engine

De vraag is of de verhoudingen in geheugen die de maker meldt ook op onze host gelden, en hoe lang een build per engine duurt.

**De volgorde van de engines klopt.**
DuckDB had bij beide volumes en in beide pijplijnen een lagere geheugenpiek dan Polars, zoals de maker meldt.
Dat geldt voor `memory.peak`, de piek die de kernel zelf bijhoudt.
Of de afstand tussen de engines ook klopt, staat niet vast.
Op het volume van de maker had de hoogste working set van Polars hier 1,6 keer de omvang van die van DuckDB, tegen 1,2 keer in de benchmark van de maker.
Per run liep dat uiteen van 1,2 tot 1,6 keer.
De working set is een steekproef die de korte piek van Polars kan missen, dus ook de verhouding van de maker kan te laag zijn.
Bij 14 miljoen orderregels raakte Polars de limiet van 6 GiB, en DuckDB bleef op 3,1 GiB.
Trino kon de grootste tabel bij 14 miljoen regels niet bouwen in de standaardmaat `small`, in één poging.

- **Werkt:** DuckDB en Polars bouwden alle tabellen bij 14 miljoen orderregels.
- **Vraagt een omweg:** Trino had voor de grootste tabel de maat `medium` nodig.
- **Faalt:** de grootste tabel op Trino in de maat `small`.
  Polars slaagde daar wel, zonder geheugen over te houden.

### Opstelling van de meting

De meting liep in hetzelfde kind-cluster en met dezelfde versies als bij vraag 1.

- De stap `load <regels>` maakt orders en orderregels, bouwt de image opnieuw en telt de regels daarna in Silver.
  Zonder die telling weigert `run` een meting.
- De drie volumes zijn 1 miljoen regels als rooktest, 2,1 miljoen en 14 miljoen regels.
  Op elke drie regels is er één order, en de andere tabellen houden hun voorbeelddata van hoogstens 15 rijen.
- `sales_core_pipeline` laadt de bestanden naar Bronze en Silver, en bouwt de dimensies en `fct_order_lines`.
  `fct_order_lines` heeft evenveel rijen als er orderregels zijn, dus daar zit het schrijfwerk.
- `order_revenue_pipeline` draait alleen dbt.
  Die pijplijn leest `fct_order_lines` en schrijft vier tabellen van samen hoogstens 2.240 rijen.
- `memory.peak` is de hoogste stand die de kernel voor de pod bijhield, inclusief page cache.
  `anon` is het geheugen van de processen zelf, elke seconde gelezen.
- De bouwtijd is de tijd van de dbt-stap volgens Dagster, inclusief ongeveer 20 seconden voorbereiding vóór dbt zelf start.
- De limiet van de dbt-pod is 6 GiB.
  Dat is ook de standaard, en `jobs.yml` legt die voor `order_revenue_pipeline` expliciet vast.
- Bij Trino draait dbt in de run-pod, met de limiet van 2 GiB van het `run`-deel.
  In `sales_core_pipeline` draait de Bronze-stap in diezelfde pod.
  Het werk zit bij Trino in de Trino-pod, dus vergelijk Trino op die kolom.
- De Trino-pod is vóór elke run vervangen, omdat `memory.peak` nooit daalt.
  Een deel van dat geheugen is de heap van Java, die in de maat `small` hoogstens 2 GiB is, in een pod met een limiet van 4 GiB.

De ruwe metingen staan per volume in `measurements/` in de map met logs.
`uv run python spikes/openlakeforge/measure.py table <json-bestanden>` drukt een tabel daaruit opnieuw af.

### Geheugen en bouwtijd bij 14 miljoen regels

"Betrouwbaar" betekent dat de belasting voor en na de run onder 32 bleef en dat de langste bouwtijd van een engine hoogstens 1,25 keer de kortste is.

`order_revenue_pipeline`:

| Engine | Run | dbt-pod piek (MiB) | dbt-pod anon (MiB) | Trino-pod piek (MiB) | Bouwtijd (s) | Belasting voor / na | Oordeel |
|---|---|---|---|---|---|---|---|
| `duckdb` | 1 | 2156 | 2003 | geen | 26,6 | 8,5 / 6,6 | betrouwbaar |
| `duckdb` | 2 | 2233 | 2118 | geen | 27,2 | 8,6 / 14,5 | betrouwbaar |
| `duckdb` | 3 | 2259 | 2165 | geen | 28,8 | 29,4 / 28,0 | betrouwbaar |
| `polars` | 1 | 3678 | 3427 | geen | 25,6 | 11,5 / 12,7 | betrouwbaar |
| `polars` | 2 | 3571 | 3332 | geen | 25,1 | 7,5 / 7,7 | betrouwbaar |
| `polars` | 3 | 3929 | 3090 | geen | 25,8 | 18,1 / 13,6 | betrouwbaar |
| `trino` | 1 | 427 | 405 | 3204 | 45,8 | 14,0 / 13,3 | tijd onbetrouwbaar |
| `trino` | 2 | 427 | 403 | 3307 | 52,3 | 13,2 / 10,9 | tijd onbetrouwbaar |
| `trino` | 3 | 426 | 405 | 3020 | 34,8 | 10,9 / 14,6 | tijd onbetrouwbaar |
| `trino` | 4 | 426 | 404 | 3067 | 33,6 | 12,2 / 11,7 | tijd onbetrouwbaar |
| `trino` | 5 | 426 | 403 | 3049 | 34,3 | 20,2 / 18,6 | tijd onbetrouwbaar |

- De langste bouwtijd van Trino is 1,6 keer de kortste, ook na de twee toegestane herhalingen.
  Run 3 tot en met 5 liggen binnen 2 seconden van elkaar, en waarom run 1 en 2 langer duurden is niet uitgezocht.
- Het geheugen van de Trino-pod verschilde in die vijf runs hoogstens 10 procent.

`sales_core_pipeline`, met Trino in de maat `medium`:

| Engine | Run | dbt-pod piek (MiB) | dbt-pod anon (MiB) | Trino-pod piek (MiB) | Bouwtijd (s) | Belasting voor / na | Oordeel |
|---|---|---|---|---|---|---|---|
| `duckdb` | 1 | 3205 | 2434 | geen | 32,9 | 8,3 / 8,5 | betrouwbaar |
| `duckdb` | 2 | 3041 | 2435 | geen | 33,7 | 6,6 / 8,6 | betrouwbaar |
| `duckdb` | 3 | 3170 | 2438 | geen | 34,5 | 14,5 / 29,4 | betrouwbaar |
| `polars` | 1 | 6144 | 6094 | geen | 26,7 | 10,2 / 11,5 | betrouwbaar |
| `polars` | 2 | 6144 | 6105 | geen | 26,9 | 12,7 / 7,5 | betrouwbaar |
| `polars` | 3 | 6144 | 6086 | geen | 27,6 | 7,7 / 18,1 | betrouwbaar |
| `trino` | 1 | 491 | 467 | 7106 | 40,0 | 12,2 / 9,1 | betrouwbaar |
| `trino` | 2 | 490 | 465 | 7665 | 42,5 | 8,3 / 10,3 | betrouwbaar |
| `trino` | 3 | 491 | 467 | 7232 | 39,0 | 9,1 / 11,2 | betrouwbaar |

- In de maat `small` is `fct_order_lines` één keer geprobeerd, en die build faalde met `Query exceeded per-node memory limit of 1GB`.
  Die maat is de standaard van de preset `slim`.
- In de maat `medium` mag een query 5 GB gebruiken, is de heap 8 GiB en de limiet van de pod 12 GiB.
  Het hoge cijfer van Trino hoort dus bij een grotere instelling, en zegt niet hoeveel Trino minimaal nodig heeft.
- Polars kwam in alle drie de runs precies op de limiet van 6.144 MiB uit, en `anon` alleen was al 6.086 MiB of meer.
  De runs slaagden, maar er was geen ruimte over.
  De piek duurde enkele seconden, bij het schrijven van `fct_order_lines`.
- DuckDB krijgt van OpenLakeForge de limiet van de pod min 1 GiB, dus hier 5 GiB, en kwam daar niet aan.

### De tijd van dbt zelf

Bij DuckDB en Polars bestaat de bouwtijd vooral uit vaste voorbereiding.
Bij Trino kan dbt zelf meer dan de helft zijn: in run 2 van `order_revenue_pipeline` duurden de modellen en tests samen 28,6 van de 52,3 seconden.
Deze tabel geeft de som van de modellen die dbt meldt, in seconden, met de laagste en de hoogste run.

| Pijplijn, 14 miljoen regels | DuckDB | Polars | Trino |
|---|---|---|---|
| `order_revenue_pipeline` | 1,9 tot 2,5 | 1,7 tot 1,9 | 8,4 tot 22,8 |
| `sales_core_pipeline` | 8,9 tot 9,5 | 3,1 tot 3,7 | 11,3 tot 15,1, in de maat `medium` |

De cijfers staan in `dbt-times.log`.

### Naast de cijfers van de maker

De maker noemt in [het bericht op LinkedIn](https://www.linkedin.com/posts/alexis-metwalli_dbt-apacheiceberg-polars-share-7541125512094474241-P2IN/) 1,32 GiB voor DuckDB en 1,48 GiB voor Polars, en geen cijfer voor Trino.
Het bericht zegt niet hoe die pieken gemeten zijn.

| Engine | Bericht van de maker (GiB) | `memory.peak` hier, 2,1 miljoen regels, hoogste run (GiB) | `memory.peak` hier, 14 miljoen regels, hoogste run (GiB) |
|---|---|---|---|
| DuckDB | 1,32 | 1,45 | 3,13 |
| Polars | 1,48 | 1,96 | 6,00, de limiet |

De twee openbare benchmarkruns uit [OpenLakeForge #1944](https://github.com/OpenLakeForge/openlakeforge/issues/1944#issuecomment-7925701229) komen er het dichtst bij, met 1,31 en 1,49 GiB.
Het is waarschijnlijk niet dezelfde meting, want de limiet van de dbt-pod was in die runs 2 GiB en in het bericht 6 GiB.

In die benchmark zijn "14 miljoen rijen" de rijen van alle vijftien bronbestanden samen, en `order_lines` telt er 2,1 miljoen.
Daarom is hier ook met 2,1 miljoen regels gemeten.

De benchmark meet de working set, dus `memory.current` min `inactive_file`, met 2 seconden tussen de metingen (gelezen, niet gedraaid).
Dat staat in [`_pod_peaks.py`](https://github.com/OpenLakeForge/openlakeforge-bench/blob/9e50342afc55ad18ca3f6f8751f92fcd184a766b/olf_bench/_pod_peaks.py) en de standaardwaarde van `etl` in [`cli.py`](https://github.com/OpenLakeForge/openlakeforge-bench/blob/9e50342afc55ad18ca3f6f8751f92fcd184a766b/olf_bench/cli.py#L65), op de commit van de run met DuckDB.
De run met Polars draaide op een latere commit met dezelfde meetmethode.
Onze working set volgt dezelfde formule, met 1 seconde tussen de metingen.

De tabel vergelijkt alleen working sets bij 2,1 miljoen orderregels.
De kolom van de maker geeft de eerste build en de herhaling binnen één workflowrun per engine, van laag naar hoog.
De kolom van hier geeft de laagste en de hoogste van drie losse runs.

| Pijplijn | Engine | Benchmark van de maker, eerste build en herhaling in één workflowrun (MiB) | Hier, 3 runs (MiB) |
|---|---|---|---|
| `sales_core_pipeline` | DuckDB | 1170 en 1186 | 1159 tot 1196 |
| `sales_core_pipeline` | Polars | 1425 en 1449 | 1356 tot 1907 |
| `order_revenue_pipeline` | DuckDB | 728 en 914 | 979 tot 1008 |
| `order_revenue_pipeline` | Polars | 611 en 931 | 863 tot 1281 |

- Bij beide partijen kwam het hoogste cijfer uit `sales_core_pipeline`.
- DuckDB komt daar overeen met de maker: hoogstens 1,17 GiB hier en 1,16 GiB daar.
- Polars gaf daar in drie runs 1356, 1876 en 1907 MiB.
  De eerste ligt onder het cijfer van de maker, en de andere twee liggen erboven.
  `memory.peak` lag in dezelfde runs veel dichter bij elkaar, op 1998, 2003 en 1945 MiB.
  De spreiding past dus bij een korte piek die een steekproef soms mist.
- De hoogste runs geven Polars 1,6 keer het geheugen van DuckDB, en de eerste runs 1,2 keer.
  Een grotere afstand dan bij de maker is daarmee een waarneming en geen vastgestelde uitkomst.
- In `order_revenue_pipeline` geeft de working set geen vaste volgorde, ook niet bij de maker.
- De 1,31 en 1,49 GiB van de maker horen bij de benchmark met 2,31 miljoen orderregels.

Dezelfde runs hier, met de piek van de kernel, de bouwtijd en de belasting:

| Pijplijn, 2,1 miljoen regels | Engine | `memory.peak` (MiB) | Bouwtijd (s) | Hoogste belasting | Oordeel |
|---|---|---|---|---|---|
| `sales_core_pipeline` | DuckDB | 1335 tot 1482 | 26,3 tot 27,2 | 11,8 | betrouwbaar |
| `sales_core_pipeline` | Polars | 1945 tot 2003 | 26,0 tot 27,8 | 12,0 | betrouwbaar |
| `order_revenue_pipeline` | DuckDB | 1037 tot 1058 | 25,1 tot 25,3 | 8,6 | betrouwbaar |
| `order_revenue_pipeline` | Polars | 1379 tot 1445 | 24,2 tot 26,1 | 14,0 | betrouwbaar |

Trino is op dit volume niet gemeten.

De opstellingen verschillen op deze punten:

| Punt | Maker, benchmark | Hier |
|---|---|---|
| Host | runner van GitHub met 4 vCPU en 16 GB | `demo-host` met 32 CPU's, gedeeld met ander werk |
| Data | alle vijftien bestanden 100.000 keer herhaald, dus ook 800.000 producten | alleen orders en orderregels groot, en 8 producten |
| Pijplijnen | alle vier | `sales_core_pipeline` en `order_revenue_pipeline` |
| Limiet van de dbt-pod | 2 GiB, en 6 GiB volgens het bericht op LinkedIn | 6 GiB |
| Geheugen voor DuckDB zelf | 1 GiB, afgeleid uit die limiet | 5 GiB |

### Afgebroken DuckDB-build in de pod

Deze proef herhaalt de kill van [vraag 2](#uitkomst-per-scenario) in het cluster, met Polaris als catalogus.
`sales_core_pipeline` bouwde `fct_order_lines` met 14 miljoen rijen over een bestaande tabel heen.
De stap `abort` verwijderde de dbt-pod met `--grace-period=0 --force` nadat het eerste nieuwe databestand in de Gold-bucket stond.

| Moment | Tijd (UTC) | Snapshot | Snapshots | Rijen | Databestanden | Objecten | Wezen |
|---|---|---|---|---|---|---|---|
| Vóór de build | 13:52:25 | `6685232241896807670` | 85 | 14.000.000 | 79 | 343 | 0 |
| Direct na de verwijdering | 13:53:33 | `6685232241896807670` | 85 | niet geteld | 84 | 360 | 17 |
| Na het einde van de run | 13:53:40 | `6685232241896807670` | 85 | 14.000.000 | 85 | 363 | 20 |
| Na een geslaagde volgende build | 13:55:09 | `7953613933240363610` | 103 | 14.000.000 | 102 | 417 | 20 |

- **De tabel bleef heel.**
  Het snapshot, het aantal rijen en de checksum van alle 15 kolommen waren na de kill gelijk aan daarvoor.
- De build had toen al databestanden geschreven, dus de kill viel tussen het eerste bestand en de commit.
  Na de verwijdering van de pod kwam er nog één databestand bij, want Kubernetes wacht bij `--force` niet tot het proces weg is.
- Dagster meldde de run als `FAILURE`.
- De afgebroken build liet 20 wezen achter, waarvan 6 databestanden.
  De volgende build slaagde zonder ingreep en ruimde ze niet op.
- De checksum na de volgende build is ook gelijk, omdat de invoer gelijk bleef.
  Het nieuwe snapshot bewijst daar dat de tabel opnieuw gebouwd is.
- De logs van de proef tellen op elk moment 5 wezen meer.
  Dat waren statistiekbestanden van Trino, waar de metadata van de tabel wel naar verwijst en die de telling toen niet herkende.
  De bestandstijden in `maintenance/orphans-detail.txt` bevestigen dat, en de tabel hierboven is ervoor gecorrigeerd.
- De kill is één keer gedaan, vroeg in het schrijven, en andere momenten zijn hier niet gemeten.

## Vraag 4: promotie en de CLI

De vraag is hoe OpenLakeForge een versie van `dev` naar `prod` brengt, en wat de CLI `olf` biedt naast onze `just`-recepten.

**De promotie werkt: dezelfde image en dezelfde revisie stonden na elkaar in `dev` en in `prod`.**
Een revisie activeren duurde 25 tot 26 seconden per stage, en ook teruggaan naar de vorige revisie duurde 25 seconden.
Het bouwen en publiceren vroeg op deze host drie omwegen.
Bij de CLI missen wij vooral een controle vooraf, een statusoverzicht, een onderhoudsrun met proefstand en een vaste vergelijking tussen de actieve en de vastgelegde versie.

- **Werkt:** promotie, teruggaan naar een vorige revisie, `olf infra status`, `olf infra doctor` en `olf infra maintenance run`.
- **Vraagt een omweg:** bouwen en publiceren voor de promotie, en Python 3.12 voor een deel van `olf check all`.
- **Faalt:** `olf jobs usage` in deze opstelling.

### Promotie van dev naar prod

De proef liep in het bestaande kind-cluster van poging 2 en met de vastgezette commit.
De registry was een tijdelijke container in het netwerk van kind, met een poort op alleen `127.0.0.1`.
Er is niets naar een registry buiten de host gestuurd.

| Stap | Commando | Tijd (s) | Uitkomst |
|---|---|---|---|
| Image bouwen, publiceren en in kind laden | `olf infra project image` | 16 | geslaagd, met een build uit de cache |
| Stage `prod` toevoegen | `olf infra platform apply --phase platform` | 170 | 26 nieuwe onderdelen, 9 gewijzigd, 5 vervangen |
| Revisie vastleggen | `olf infra project build --image <image@digest>` | 2 | revisie `sha256:1c499d7d…` |
| Activeren in `dev` | `olf infra project deploy --stage dev` | 26 | geslaagd |
| Activeren in `prod` | `olf infra project deploy --stage prod` | 25 | geslaagd |
| Controle | `olf infra project status --json` | 3 | beide stages `active` met dezelfde revisie |
| Terug naar de vorige revisie in `dev` | `olf infra project deploy --stage dev` | 25 | geslaagd, `prod` bleef op de nieuwe |

- De code-servers van beide stages draaiden op dezelfde image met dezelfde digest, `sha256:41043e1f…`.
- Een promotie kopieert geen data.
  In `prod` waren direct na de activatie 0 tabellen in Silver en Gold.
  Na `sales_core_pipeline` en `order_revenue_pipeline` in `prod` had `mart_order_revenue_by_day` 12 rijen en voor `net_revenue` dezelfde checksum als in `dev`.
- `olf infra project build` weigerde een revisie toen `prod` wel in het profiel stond en nog niet was uitgerold.
  De melding was `contract stages ['dev'] must equal enabled topology stages ['dev', 'prod']`.
  Die regel is achteraf overgenomen uit de uitvoer van de sessie, want de volgende build overschreef het log.
- `olf` weigerde om `prod` weer weg te halen zonder `--allow-stage-removal`.
  Met die optie duurde het 115 seconden, en de database `dagster_prod` en de drie buckets van `prod` bleven staan.
- GitHub Actions, de goedkeuring op een GitHub-omgeving en een pull met een pull secret zijn gelezen, niet gedraaid.
  `olf` laadde de image via de host in de nodes, dus een node heeft in deze proef niet zelf uit de registry gelezen.

De uitvoer staat in `promotion/` in de map met logs.

#### Omwegen bij de promotie

De opties van `registry:3` en het `HEAD`-verzoek met de header `Accept` zijn in de sessie genoteerd en staan niet in de logs.

- **Clusternaam.**
  `olf infra project` heeft geen optie voor een andere clusternaam dan `openlakeforge-local`, en negeerde `KUBE_CONTEXT` met de fout `context "kind-openlakeforge-local" does not exist`.
  Een startscript in Python importeert `DeploymentContext` uit `olf.common.deployment.context`.
  Het zet in `DeploymentContext.for_provider.__func__.__kwdefaults__` de sleutels `cluster_name` en `kubeconfig_path` op de waarden van de spike, en roept daarna `main()` uit `olf.cli` aan.
  Start het met `uv run --project tools/olf --locked python <script> infra project …` in de broncodemap, met dezelfde omgeving als `olf_run` in `spike.sh`.
- **Registry zonder TLS.**
  De registry is de image `registry:3`, vastgezet op digest, gestart met `--name srdp-openlakeforge-spike-registry --network kind -p 127.0.0.1:18482:5000`.
  `down` vindt de registry alleen onder die naam.
  `PROJECT_CODE_IMAGE_REPOSITORY=localhost:18482/project-code` en `PROJECT_CODE_IMAGE_TAG=dev` wijzen `olf` daarheen.
  Podman eist TLS bij `push` en `pull`, en de instellingen van de host mochten niet wijzigen.
  Een script `docker` vooraan op `PATH` stuurt alleen die twee opdrachten voor `localhost:18482/` naar de socket van Podman, met een `POST`.
  Voor `push` is het pad `/v5.0.0/libpod/images/<image>/push?destination=<image>&tlsVerify=false`, en voor `pull` is het `/v5.0.0/libpod/images/pull?reference=<image>&tlsVerify=false`.
  De naam van de image staat daarin met URL-codering, en een regel met `"error"` in het antwoord telt als fout, ook bij HTTP 200.
  Elke andere opdracht gaat door naar `spikes/openlakeforge/bin/docker`.
  Het script haalt daarvoor eerst zijn eigen map uit `PATH`, want anders roepen de twee scripts elkaar eindeloos aan.
- **Digest.**
  `olf infra project image` drukte op Podman een digest af die niet in de registry staat, want de registry gaf er HTTP 404 op.
  De juiste digest staat in de header `Docker-Content-Digest` van een `HEAD` op `http://127.0.0.1:18482/v2/project-code/manifests/dev`.
  Geef daarbij de header `Accept: application/vnd.docker.distribution.manifest.v2+json` mee.
  `localhost:18482/project-code@<die digest>` gaat naar `olf infra project build --image`.

#### Naast onze eigen werkwijze

De kolom "Bij ons" is gelezen in de Justfile, de chart en de workflows, en niet gedraaid.

| Punt | OpenLakeForge | Bij ons |
|---|---|---|
| Wat promoveert | een revisie met een hash over de projectcode, de contracten, dbt en de image | een versie van de chart, met de tags van de images erin |
| Verwijzing naar de projectimage | digest | tag, die volgens `platform-release.yml` nooit verschuift |
| Stages | meer stages in één cluster | een eigen omgeving per cluster |
| Uitrollen van alleen projectcode | `olf infra project deploy`, zonder Terraform | `just prod-full-platform <versie>`, dat de hele release bijwerkt |
| Terugdraaien | dezelfde opdracht met een oudere revisie | geen apart recept; hetzelfde recept met een oudere versie |
| Controle achteraf | `olf infra project status` vergelijkt wat draait met wat is vastgelegd | geen recept |

### CLI naast onze recepten

De tijden zijn van één aanroep.

| Commando | Uitkomst | Wat onze recepten missen |
|---|---|---|
| `olf check all` | gestopt na 347 s, zie hieronder | `just ci` doet lint op `src/` en `projects/`, typecontrole en tests, en geeft geen samenvatting per controle en geen JSON-rapport |
| `olf infra status` | geslaagd in 2 s, met adressen, pods, services en volumes per namespace, ook als JSON | een recept dat de adressen en de staat van de stack toont; `just beelink-status` toont alleen wie de stack bezet houdt |
| `olf infra doctor` | geslaagd in 1 s, met 11 controles op hulpmiddelen, broncode en Docker, ook als JSON | een recept dat vooraf alle hulpmiddelen controleert |
| `olf jobs usage` | geen uitkomst, zie hieronder | een recept dat het geheugen per run van Dagster naast de limiet zet en een maat voorstelt; enkele spike-recepten tonen een momentopname van het verbruik, zoals `spike-catalog-run` en `kafka-profile-spike-usage` |
| `olf infra maintenance run` | geslaagd, zie [vraag 5](#onderhoud-in-het-cluster) | een recept voor onderhoud, met een proefstand en een rapport per tabel |

- `olf check all` stopte met `project-code check requires Python >=3.12,<3.13; found 3.13`.
  Alles tot dat punt slaagde, waaronder de Terraform-tests en de controle op digests.
  De vier onderdelen `project-code`, `dbt`, `security` en `skills` slaagden daarna los met Python 3.12.
  De broncodemap groeide door deze controle van 0,4 naar 5,5 GiB, onder meer door de Terraform-providers voor AWS en Azure.
- `olf infra status` werkt in dit cluster alleen met `--cluster-name` en `--kubeconfig-path`.
- `olf infra doctor` controleerde ook zonder die twee opties alles met `PASS`.
  Het commando kijkt naar de host, dus een `PASS` zegt niet dat het cluster gezond is.
- `olf jobs usage` gaat altijd naar poort 80 van `olf.localhost`, en die poort is hier van de demo.
  Het commando stopte daarom met `cannot verify the TLS certificate of olf.localhost`, voordat een login aan de orde kwam.
  Rechtstreekse verzoeken aan de API via `127.0.0.1:18480` werkten zonder login, want aanmelden staat uit in deze opstelling.
  Ze gaven de jobs en de runs, en op het verbruik van een run HTTP 404.
  De API komt uit release 0.8.0, en het commando is pas daarna toegevoegd.
  De documentatie zegt dat de cijfers uit Prometheus komen, dat bij de preset `slim` uit staat (gelezen, niet gedraaid).

De uitvoer staat in `cli/` in de map met logs.

## Vraag 5: kosten van het geheel en onderhoud

De vraag is wat het platform kost aan tijd, geheugen en schijf, en wat het onderhoud van de tabellen doet.

**Een verse installatie duurde 14 minuten en 26 seconden. Na alle builds gebruikte het platform in rust 6,6 GiB geheugen en 42 GiB schijf op de drie nodes.**
Vlak na de installatie zijn geheugen en schijf niet gemeten.
De schijf is ruimer gevuld dan na een verse installatie, want de builds met veel data van vraag 3 staan er nog op.
Van start tot een groene `order_revenue_pipeline` duurde 16 minuten en 47 seconden, met wachttijd en twee pijplijnen.
Een tweede stage kostte in rust 1,9 GiB erbij.
Het onderhoud draaide zonder fouten op alle 39 tabellen, en verwijderde niets omdat alles jonger was dan 7 dagen.

- **Werkt:** de installatie en het onderhoud.
- **Vraagt een omweg:** kind en de poorten, zie [Omwegen op deze host](#omwegen-op-deze-host).
- **Faalt:** twee onderdelen stopten met exit 137 en [herstartten](#herstarts-van-platformonderdelen), zonder bekende oorzaak.

### Tijd

De installatie zelf, van `up-toolchain` tot en met `up-artifacts`, duurde in poging 2 samen 14 minuten en 26 seconden aan fasen.
De tijd per fase staat bij [Tijd per fase](#tijd-per-fase).
De langste fase was `up-prefetch` met 281 seconden, die de images ophaalt en in de nodes laadt.

### Geheugen in rust

De stap `costs` leest de working set uit de kubelet.
De meting liep zonder lopende pijplijn, met Trino in de maat `small` en een belasting van 9,2 op 32 CPU's.

| Node | Working set (MiB) | RSS (MiB) |
|---|---|---|
| control-plane | 1.126 | 904 |
| worker | 3.861 | 3.567 |
| worker2 | 1.801 | 1.410 |
| Samen | 6.788 | 5.881 |

| Namespace | Inhoud | Pods | Working set (MiB) |
|---|---|---|---|
| `olf-dev` | Dagster, Trino en de projectcode | 4 | 3.416 |
| `olf-system` | Polaris, SeaweedFS, PostgreSQL, Traefik, API en portaal | 12 | 1.211 |
| `kube-system` | Kubernetes zelf | 12 | 859 |
| `olf-log-collector` | verzamelen van logs | 2 | 108 |
| `local-path-storage` | opslag van kind | 1 | 12 |

- De namespaces tellen op tot 5.606 MiB.
  De overige 1.182 MiB van de nodes hoort niet bij een pod, zoals de kubelet en containerd.
- De Trino-pod gebruikte ongeveer 2.771 MiB, dus ruim 80 procent van `olf-dev`.
  Die pod had al pijplijnen gedraaid, en een verse pod gebruikt minder.
- Met de stage `prod` erbij gebruikte `olf-prod` 1.272 MiB kort na het uitrollen, en 1.922 MiB na twee pijplijnen.

### Schijf

**Deze cijfers zijn niet die van een verse installatie.**
De opslag bevat nog de snapshots van de builds met 14 miljoen regels en de wezen van de afgebroken build.
De nodes en de host bevatten ook de images met de gemaakte data.

| Onderdeel | Grootte (MiB) | Waarvan door de spike vergroot |
|---|---|---|
| Volume van de control-plane | 9.297 | ja, door de images |
| Volume van worker | 19.550 | ja, door de images en de data |
| Volume van worker2 | 14.323 | ja, door de images |
| waarvan images op de drie nodes | 37.375 | ja |
| waarvan volumes van SeaweedFS en PostgreSQL | 5.511 | ja, vrijwel alles is SeaweedFS |
| `OLF_HOME`, met de hulpmiddelen en de cache | 352 | nee |
| Broncodemap | 382 | nee |

- Elke node heeft een eigen kopie van de images, dus dezelfde image telt drie keer.
- De projectimage met de voorbeelddata is 1.314 MiB op de host.
  De drie images met gemaakte data zijn 116, 246 en 1.695 MiB groter, samen 2 GiB aan extra lagen op de host en op elke node.
  Op de host staat ook nog een projectimage van 1.314 MiB uit poging 1.
- De image van de API is 184 MiB op de host.
- De image van de kind-node bestond niet vóór de spike en is 919 MB, en die blijft na `down` staan.
- De hele schijf van de host is niet als maat gebruikt, want andere sessies schreven er tussendoor ook op.

### Onderhoud in het cluster

De stap `maintenance` telt eerst alle tabellen, draait `olf infra maintenance run` als proef en daarna echt, en telt opnieuw.
Beide lagen draaiden met de standaardwaarden: 7 dagen, 10 snapshots, en voor wezen 7 dagen in Gold en 3 dagen in Silver.

| Laag | Tabellen | Snapshots voor en na | Objecten voor en na | Wezen voor en na | Verwijderd, proef en echt | Tijd (s) |
|---|---|---|---|---|---|---|
| Gold | 24 | 676, 676 | 3.962, 3.962 | 152, 152 | 0, 0 | 53 |
| Silver | 15 | 273, 273 | 1.600, 1.600 | 0, 0 | 0, 0 | 52 |

- "Niets verwijderd" klopt met de ondergrens, want het cluster was pas enkele uren oud.
  Echte verwijdering is in [vraag 2](#onderhoud-met-floe) gezien, met Floe rechtstreeks op Lakekeeper en zonder ondergrens.
- Van de 152 wezen in Gold zijn 132 oude metadatabestanden en 20 de resten van de afgebroken build.
  Bij de twee tabellen die apart zijn nagekeken, noemt de metadata de laatste 100 metadatabestanden, en zijn de wezen ouder dan die 100.
- Trino schrijft bij een build een statistiekbestand, en dat is geen wees.
- Het rapport noemt voor Gold geen aantal snapshots, dus de telling vóór en na komt van de spike.
- De ondergrens is niet omzeild.

De JSON-uitvoer staat in `maintenance/` in de map met logs.

#### Naast ons eigen onderhoud

De kolom "Bij ons" en de rij "Planning" zijn gelezen, niet gedraaid.

| Punt | OpenLakeForge | Bij ons, `lake_maintenance_job` |
|---|---|---|
| Starten vanaf de opdrachtregel | `olf infra maintenance run` | geen recept, wel een job in Dagster |
| Proefstand | `--dry-run` | geen |
| Rapport | per tabel, als JSON | één aantal per stap |
| Bewaartijd voor snapshots | 7 dagen en minstens 10 snapshots | 7 dagen, instelbaar vanaf 1 dag, en de versies die een rapport nodig heeft |
| Wachttijd voor wezen | 7 dagen in Gold, 3 dagen in Silver | 2 dagen |
| Planning | wekelijks, en standaard uit | dagelijks om 04:30 |

### Herstarts van platformonderdelen

Twee onderdelen stopten tijdens deze proeven met exit 137, en Kubernetes startte ze opnieuw.
`seaweedfs-filer-0`, een deel van de objectopslag, stopte om 15:04:25 UTC, en `local-path-provisioner` herstartte twee keer, de laatste keer na exit 137 om 15:24:10 UTC.
Er is geen aanwijzing voor geheugentekort: Kubernetes geeft als reden `Error`, het kernellog toont geen OOM-regel en de filer gebruikte bij vijf losse metingen 106 tot 175 MiB van zijn limiet van 512 MiB.
Geen van die metingen viel op het moment van de stop, dus een korte piek is niet uitgesloten.
De oorzaak is niet uitgezocht.
Het bewijs staat in `restarts/` in de map met logs.

## Herhalen en opruimen

| Doel | Recept |
|---|---|
| De kern herhalen: Lakekeeper, installatie, kosten, twee pijplijnen en onderhoud | `just spike-openlakeforge-run` |
| Alleen vraag 2 | `just spike-openlakeforge-run lakekeeper` |
| Eén stap, zoals een andere engine | `just spike-openlakeforge-run engine duckdb` |
| Alles verwijderen, behalve de logs | `just spike-openlakeforge-down` |

- Kijk vóór `up` in `/proc/key-users` op de host hoeveel sleutelringen jouw gebruiker heeft.
  De vierde kolom geeft het aantal en de limiet, zoals `112/200`.
  Begin niet als het aantal dicht bij de limiet ligt, want in poging 1 startten daardoor [containers van anderen](#wat-er-misging-en-wat-hielp) niet meer.
- De host heeft naast `just`, `git` en `docker` met Compose ook `uv`, `jq`, `perl` en `openssl` nodig.
  `olf` haalt kind, kubectl, Helm en Terraform zelf op.
- De overige stappen staan in `spikes/openlakeforge/spike.sh`.
  Eindigt een stap met exit 75, herhaal dan dezelfde stap.
  Dat geldt niet voor `e2e`, want die suite begint elke keer opnieuw en liep bij de limiet van 540 seconden nog.
  Wacht na exit 75 van `run` of `abort` eerst met de stap `pipeline <job>`, want die afgebroken meting telt niet.
- Na `load` blijft de gemaakte data in de broncodemap en in het cluster staan, en een latere vergelijking gebruikt die dan zonder melding.
  Zo ga je terug naar de voorbeelddata:
  1. Draai `git checkout -- lakehouse_code/bronze` in `.data/openlakeforge-spike/src`.
  2. Verwijder daar `lakehouse_code/jobs.yml`.
  3. Verwijder `lines.checked` en `lines.requested` uit de map met logs, zodat `run` weer een telling eist.
  4. Draai de stap `engine trino`.
  5. Draai de pijplijnen opnieuw, met `sales_core_pipeline` als eerste.
- De promotie heeft geen recept, en [de omwegen](#omwegen-bij-de-promotie) beschrijven hoe zij is gedaan.
- `down` verwijdert het cluster, het Compose-project, de werkmap, het secretbestand, de kubeconfig, de images die `olf` vastlegde en de images met de naam `olf.local/project-code`.
  Ook vergeet `down` welke data was geladen, dus na een nieuwe `up` weigert `run` tot `load` opnieuw heeft geteld.
  De image van de kind-node blijft staan, net als de images van het Compose-project: Lakekeeper, silo, PostgreSQL en uv.
  Wie de promotie herhaalt, houdt ook de image `registry:3` over.
  Twee keer `down` achter elkaar duurde 31 seconden en 1 seconde, beide met exit 0.
  Daarna waren er geen containers, volumes en bestanden van de spike meer, behalve de logs.

## Advies per onderdeel

Het advies geldt voor ons platform zoals het nu is: DuckLake als standaard, Iceberg met Lakekeeper als keuze, dlt en Dagster voor de keten, en dbt alleen op DuckLake.
"Later" noemt de voorwaarde waaronder het onderdeel relevant wordt, en krijgt nu geen issue.

| Onderdeel | Advies | Reden | Issue |
|---|---|---|---|
| `duckdb_iceberg` voor dbt op Iceberg | later | De plugin werkt met Lakekeeper en met de versies uit onze `uv.lock`, en vult het gat van dbt op Iceberg. Nu gebruikt geen keten dat. Voor `replace_table` levert zij niets op, want die is al atomair. **Voorwaarde:** een project wil dbt draaien met `LAKE_FORMAT=iceberg`. Test dan eerst de login, en bouw de registratie in het versieregister | geen |
| dbt-polars | niet | Polars had in elke pijplijn een hogere geheugenpiek dan DuckDB, raakte de limiet van 6 GiB en rondt een halve cent anders af. Polars-assets in Dagster hebben wij al, zonder dbt | geen |
| dbt-trino | niet | Trino gaf op onze proefdata dezelfde tabellen als DuckDB, en draait bij ons niet. De maat `small` faalde op de grootste tabel, en in de maat `medium` piekte de pod op 7,5 GiB. [Lakehouse](../architecture/lakehouse.md#engine-transformatie-en-onderhoud) wijst Trino als vaste engine al af. Komt Trino er om een andere reden, dan is deze adapter gemeten en bruikbaar | geen |
| `floe.maintain_table` | later | Ons platform heeft geen onderhoud voor Iceberg, en Floe ruimde op Lakekeeper snapshots en wezen op. De functie voegt geen bestanden samen (gelezen, niet gedraaid). Tabellen van `replace_table` houden hun oude databestanden met deletebestanden in de huidige versie, en die ruimt Floe naar verwachting dus niet op. **Voorwaarde:** Iceberg wordt de standaard, of een omgeving blijft erop draaien. Vergelijk Floe dan met [het onderhoud van Trino](lake-op-objectopslag.md#opruimen-op-iceberg), en houd een wachttijd voor wezen aan | geen |
| Promotie van een vaste revisie | later | Promotie en teruggaan werkten in 25 tot 26 seconden per stage. Wij promoveren al een vaste versie van de chart, met een cluster per omgeving. **Voorwaarde:** een team wil projectcode uitrollen zonder een release van het hele platform. Neem dan het idee over en niet de code, want `olf` hangt aan zijn eigen cluster en stages | geen |
| `olf check` | niet | De controles horen bij de opbouw van de broncode van OpenLakeForge, en een deel ervan eist Python 3.12. `just ci` en de CI dekken lint, types en tests van onze code | geen |
| `jobs.yml` met `olf jobs usage` | later | Het verbruik per run is niet gezien, want het commando gaf geen uitkomst. Limieten per job hebben wij al, in `src/srdp/resources/k8s.py`. **Voorwaarde:** runs op Kubernetes lopen tegen hun geheugenlimiet, en Prometheus bewaart het verbruik per pod | geen |
| De kind-shim voor deze host | overnemen | Twee verse clusters met drie nodes startten ermee, zonder sudo en zonder herstart van de demo. Onze recepten `kind-up` en `local-deploy` hebben er een plek voor. Onze eigen chart is er nog niet mee getest. `kind-up` heeft ook andere hostpoorten nodig, want de kind-config bindt 80 en 443, en die houdt de demo bezet. Een cluster kan bovendien de sleutelringen opmaken die andere containers op de host nodig hebben. Neem `NoNewKeyring` alleen over voor een testcluster op een gedeelde host | [#615](https://github.com/ceferonl/polder/issues/615) |

Voor de onderdelen met "later" tellen ook deze grenzen uit de spike:

- Een afgebroken build laat wezen achter, en geen volgende build ruimt ze op.
- Floe weigert onderhoud onder 7 dagen en 10 snapshots, dus een kortere bewaartijd kan niet via `maintain_table`.
- DuckDB 1.5.6 las niet via remote signing, dus elke lezer heeft een eigen of een tijdelijke sleutel nodig.
- Twee onderdelen van OpenLakeForge herstartten met exit 137, en dat is niet verklaard.
