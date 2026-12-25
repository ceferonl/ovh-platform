# Keuzes: nu in de demo en later op een platform

Deze lijst houdt per onderwerp bij wat de demo nu doet en wat beter past bij een platform dat een instelling in productie neemt.
De demo kiest voor eenvoud op één machine met synthetische data.
Een productieplatform vraagt scheiding, herstel, brede leesbaarheid en een exit.

Voor later zijn er twee richtingen.

- **Stabiel en beheerd** kiest per onderdeel de meest gangbare oplossing en neemt waar het kan een beheerde dienst af. De drie tabellen hieronder volgen deze richting.
- **Volledig Europees** kiest per onderdeel software van een Europese maker, met open broncode en weinig lock-in. Deze richting staat in [een eigen tabel](#later-volledig-europees).

Een instelling kan de richtingen per onderdeel mengen.

De [roadmap](roadmap.md) zegt op welk moment later werk aan de beurt komt.

Werk een rij bij zodra een spike of issue iets bewijst.
De kolom "Bewijs" zegt wat wij zelf hebben getest, en welk issue de volgende stap zet.
Een issue met het label `needs-session` start pas als de maintainer het oppakt.

## Opslag en data

| Onderwerp | Nu in de demo | Later: stabiel en beheerd | Waarom | Bewijs |
|---|---|---|---|---|
| Tabelformaat | DuckLake | Apache Iceberg | Meer engines lezen het, dus een opvolger of tweede tool kan erbij. DuckDB schrijft de hele keten op Iceberg zelf, op Delta Lake niet | Spike #94: `CREATE`, `INSERT`, `MERGE` en `DELETE` met DuckDB werken op OVHcloud. [Spike #248](../research/2026-12-23-delta-duckdb-ovhcloud.md): op Delta Lake doet DuckDB 2.0.1 alleen `CREATE` en `INSERT`, en `MERGE` en `DELETE` vragen delta-rs. Commits zijn op OVHcloud veilig zonder lock. Het advies blijft Iceberg. De HR-keten draait er nog niet op. Delta Lake en Unity Catalog OSS zijn open source, maar alleen lezen is los van Databricks te combineren. Schrijven buiten delta-rs en de koppeling met Iceberg vragen Databricks-tools zoals Spark of de gehoste Unity Catalog. [Spike #368](../research/2026-12-24-ducklake-s3-ovhcloud.md) toont dat DuckLake met DuckDB 2.0.0 en een Postgres-catalogus op OVHcloud opruimt met `ducklake_cleanup_old_files` of `CHECKPOINT`, en dat de bucket daarna met de catalogus klopt. Bij twee schrijvers weigert DuckLake een botsende update met een fout, en een catalogus en een bucket van verschillende momenten geven bij lezen een HTTP 404. De back-up neemt daarom eerst de catalogus en daarna de bucket, zonder opruiming ertussen. Stap 1 van de migratie (#382) is klaar: projecten en apps gebruiken de interface `LakeCatalog`, en `LAKE_FORMAT` kiest het formaat. De variant voor Iceberg is nog niet gebouwd, dus alleen `ducklake` werkt. [Spike #446](../research/2026-12-24-datavloot-en-open-source-platforms.md) vond op papier twee open punten voor DuckLake: een fout die bestanden wist als het antwoord op een `COMMIT` wegvalt (#449, nagespeeld op DuckDB 2.0.0 en 2.0.1, zie [de valkuil](srdp.md#databestanden-weg-na-een-verloren-antwoord-op-commit)), en gepland onderhoud dat nog ontbreekt (#450). [Spike #369](../research/2026-12-24-iceberg-s3-ovhcloud.md) toont dat Trino oude Iceberg-bestanden echt van de S3 van OVHcloud verwijdert, en dat Lakekeeper met een purge een hele tabel verwijdert. `expire_snapshots` van PyIceberg verwijdert geen objecten. Van de vier gemeten engines heeft alleen PyIceberg met PyArrow een instelling voor checksums nodig |
| Catalogus van de tabellen | PostgreSQL, als deel van DuckLake | Lakekeeper of Apache Polaris | Iceberg heeft een REST-catalogus nodig | Lakekeeper werkt in spike #94. [Spike #163](../research/2026-12-23-polaris-duckdb-ovhcloud.md): Apache Polaris 1.9.1 werkt op OVHcloud met `stsUnavailable: true` en een eigen S3-sleutel per engine, net als Lakekeeper. Met STS faalt CREATE TABLE op dezelfde STS-fout van OVHcloud. Rechten per tabel en login via Keycloak werken, maar zonder STS schermen ze alleen de catalogus af. Polaris gebruikte ongeveer 700 MiB en Lakekeeper 40 MiB, maar die waarden zijn niet onder gelijke omstandigheden gemeten. Het advies blijft Lakekeeper met Polaris als terugvaloptie. [Spike #389](../research/2026-12-24-lakekeeper-oidc-rechten.md): Lakekeeper v0.15.3 met Zitadel en OpenFGA laat een lezer in de catalogus alleen zijn ene tabel lezen, ook na een herstart, en het lidmaatschap van een rol moet daarvoor ook in Lakekeeper zelf staan. Lakekeeper en OpenFGA gebruikten na een herstart samen 94 tot 97 MiB. [Spike #249](../research/2026-12-23-unity-catalog-duckdb-ovhcloud.md): Unity Catalog OSS 0.8.0 werkt op OVHcloud alleen met een eigen S3-sleutel per engine, net als Lakekeeper. Tijdelijke sleutels per tabel falen op dezelfde STS-fout van OVHcloud, en DuckDB doet op Delta via Unity Catalog geen `DELETE`. Unity Catalog is daarom alleen een kandidaat bij Delta, en spike #248 houdt Iceberg aan. Delta Lake en Unity Catalog OSS zijn open source, maar alleen lezen is los van Databricks te combineren. Schrijven buiten delta-rs en de koppeling met Iceberg vragen Databricks-tools zoals Spark of de gehoste Unity Catalog |
| Toegang tot de opslag | Eén schrijf- en één leessleutel | Tijdelijke toegang per tabel, uitgegeven door de catalogus. Dat vraagt STS bij de opslagaanbieder of remote signing in DuckDB, en tot dan blijven eigen sleutels per laag of per rol. Advies uit spike #164 voor DuckLake: een S3-gebruiker per laag met een policy op zijn prefix. Voor een gelekte sleutel verwijdert de operator de hele gebruiker | Een gelekte sleutel opent dan minder | [Spike #164](../research/2026-12-23-toegang-opslag-ovhcloud.md): tijdelijke sleutels (STS) falen op OVHcloud met HTTP 400, los en via Lakekeeper. Remote signing werkt met PyIceberg via Lakekeeper, en DuckDB 2.0.1 kent geen `remote_signing`. Een S3-gebruiker per laag met een policy op zijn prefix werkt, ook met DuckLake en een sleutel per laag. Een ingetrokken credential las nog ongeveer 1540 s, en het verwijderen van de gebruiker leidde binnen ongeveer 3 minuten tot een weigering (één meting per sleutel). [Spike #368](../research/2026-12-24-ducklake-s3-ovhcloud.md) toont dat het onderhoud van DuckLake, een LIST boven 1000 objecten en de vier S3-clients op deze opslag werken, en dat een afgebroken multipart upload blijft staan, en [#399](https://github.com/ceferonl/polder/issues/399) meet nog of een lifecycle-regel hem afbreekt. [Spike #369](../research/2026-12-24-iceberg-s3-ovhcloud.md) toont dat een leessleutel per Iceberg-tabel werkt in de standaardindeling en met `write.object-storage.enabled=true`, omdat alle bestanden binnen de map van de tabel blijven. Een schrijfsleutel per tabel is niet gemeten |
| Wijzigingen uit de bron | Debezium tot en met Gold | Debezium tot en met Gold, op een platform in productie | Een verwijderd record verdwijnt dan ook uit Gold en de API | Getest in #102 en #150. Een DELETE van een medewerker meldt `changed_since` niet |
| Opslag voor de API | Een PostgreSQL-ODS naast Gold | Dezelfde ODS, op managed PostgreSQL | Veel gelijktijdige aanroepen, en los van analytische verwerking | De ODS draait in de demo sinds #96. Managed PostgreSQL is gepland in #126 |
| Vorige stand van het rapport | DuckLake time travel op de snapshots van `platinum.fte_per_ou`, ten hoogste 144 versies terug | Een historietabel, of een retentie van snapshots die het rapport nodig heeft als het platform snapshots opruimt | Een opruiming van snapshots wist de vorige stand, en een historietabel bewaart hem los van de opslag van de tabel | Getest in #145 met een fixture op DuckLake. Een historietabel is niet gebouwd. [Spike #446](../research/2026-12-24-datavloot-en-open-source-platforms.md): het rapport telt in versies en DuckLake ruimt op naar leeftijd, dus een termijn in dagen is geen garantie. Het onderhoud staat in #450 |
| Semantische laag | Geen | Definities in het platform, bijvoorbeeld met Cube Core | Elke BI-tool gebruikt dan dezelfde definitie | [Spike #155](../research/2026-12-23-cube-core-semantische-laag.md): Cube Core 1.8.46 leest de DuckLake-catalogus van de demo niet, omdat zijn DuckDB 1.5.6 versie 1.1 weigert. Op de ODS geeft Cube exact de cijfers van platinum, voor de actuele stand zonder historie. Het advies is Cube op de ODS. [Spike #226](../research/2026-12-23-trino-iceberg-cube.md): Cube 1.8.46 via Trino 484 op de Iceberg-tabellen in Lakekeeper geeft exact de cijfers van platinum, ook op een eerdere peildatum met een historietabel of met time travel. Een upgrade van Trino of van het Iceberg-formaat vroeg geen wijziging aan Cube. Trino kost 4,5 tot 5,4 GiB na belasting, tegen 359 MiB voor Cube op de ODS. Het advies is de definities nu in Qlik te laten, en Cube op Trino op Iceberg te kiezen als een tweede afnemer de definities met historie nodig heeft. Voor alleen de actuele stand blijft Cube op de ODS het advies. [Qlik-test #306 en #317](../research/2026-12-24-qlik-cube-voorbereiding.md): Qlik Cloud leest metingen uit Cube met een laadscript via de Direct Access-gateway, en de cijfers zijn gelijk aan platinum. Direct Query werkt niet via die gateway. Het advies is Qlik op Cube in de demo te tonen met een laadscript |

## Integratie

| Onderwerp | Nu in de demo | Later: stabiel en beheerd | Waarom | Bewijs |
|---|---|---|---|---|
| Ontsluiting van bronnen | dlt en Debezium, elk met een eigen pad | Eén ontsluitingslaag voor lakehouse, servicebus en API | Elke bron wordt één keer ontsloten | Zie [de ontsluitingslaag](ontsluitingslaag.md). Debezium en dlt zijn gebouwd, SOAP is deels gebouwd, en SaaS, webhook en bestanden zijn niet gebouwd |
| Broker | Eén Kafka-container | Managed Kafka of een eigen cluster met minstens drie nodes | Uitval van één node mag geen berichten kosten | De container werkt sinds #102. [Spike #165](../research/2026-12-23-managed-kafka-ovhcloud.md) toont dat de managed Kafka van OVHcloud (`production`, 3 nodes `b3-8`, € 609 per maand) geen bericht verloor bij de upgrade van 4.2 naar 4.3. Debezium, een Python-client met `confluent-kafka` zoals Dagster, en Camel werken er met mTLS op. In RBX is `production` `b3-8` het kleinste plan voor Kafka. Het plan `business` `db1-4` kost € 353 per maand, maar staat alleen in andere regio's en is niet getest. Het advies is de managed Kafka, met Debezium in een eigen Kafka Connect op het integratiecluster. [Spike #394](../research/2026-12-24-strimzi-profiel-ovhcloud.md) mat een eigen cluster met Strimzi 1.4.0 op drie nodes `b3-8`, voor € 138 tot € 204 per maand. De upgrade van Kafka 4.3.2 naar 4.4.0 en de uitval van een broker en een node kostten geen bericht. Dev blijft bij de managed Kafka, omdat drie brokers niet naast het integratiecluster passen en het team anders het beheer overneemt. #346 en #350 gaan het profiel in `deploy/kubernetes/kafka-profile/` gebruiken op twee andere clouds, en daar is het nog niet getest. De uitrol volgt in #105 |
| Streamverwerking | Geen. Een batch in Dagster verwerkt de CDC-events elke tien minuten | Apache Flink van Kafka tot en met Silver, alleen als Gold binnen seconden actueel moet zijn en de tabellen op Iceberg staan. RisingWave is een mogelijk alternatief voor Flink | Een stream haalt de wachttijd weg, maar kost vast geheugen, regels in SQL en onderhoud op kleine bestanden | [Spike #247](../research/2026-12-23-flink-kafka-iceberg.md): Flink 2.3.1 geeft op Iceberg dezelfde versies en quarantaine als de Polars-regels, met 1,1 tot 1,3 seconde vertraging (mediaan) en 2,3 GiB geheugen. Alleen lokaal getest, zonder Gold. Het advies is de batch te houden. RisingWave is niet getest en krijgt nu geen spike. Het verwerkt streams in SQL en ruimt volgens [de maker](https://risingwave.com/blog/risingwave-vs-flink-iceberg-ingestion/) zelf kleine bestanden op Iceberg op |
| Gateway | Gravitee CE | Gravitee CE, of APISIX als de portal uit een ander product komt | Van deze twee heeft alleen Gravitee een open-source portal. APISIX is lichter en staat als bestand in git | Beide getest in #97 |
| Berichtschema's | JSON met het schema in elk bericht | Apicurio Registry met JSON Schema, een gesloten contentmodel en de regel `BACKWARD`, op het integratiecluster | Een brekende wijziging valt op voordat een afnemer stukgaat | [Spike #166](../research/2026-12-24-schema-registry-apicurio.md) toont dat Debezium 3.8.0.Final via Apicurio Registry 3.4.0 berichten schrijft die Bronze na een vertaalstap gelijk leest als nu, met diff 0 en berichten die 81 tot 84 procent kleiner zijn. Met de standaardinstelling (open model, regel `FULL`) weigert de registry elke kolom erbij of eraf, en gaat de CDC-taak op `FAILED`. Met een gesloten model en `BACKWARD` laat de registry een kolom erbij door en weigert hij een verwijderde verplichte kolom, zonder bericht op het topic. De converter van Confluent valt onder de Confluent Community License, en `BACKWARD_TRANSITIVE` is niet getest. Alleen lokaal getest, op een verse installatie. Het advies is de registry nu niet in de demo te zetten. De uitrol volgt in #105. [Spike #446](../research/2026-12-24-datavloot-en-open-source-platforms.md) adviseert, alleen op papier, om de events het NL GOV-profiel voor CloudEvents te laten volgen en de topics later met AsyncAPI te beschrijven |

## Beheer en beveiliging

Pad C werkt de meeste rijen in deze tabel uit.
Het ontwerp staat in [de spec van pad C](../specs/2026-12-22-pad-c-ovhcloud-productie-design.md).

| Onderwerp | Nu in de demo | Later: stabiel en beheerd | Waarom | Bewijs |
|---|---|---|---|---|
| Omgevingen | Eén Compose-stack op één machine | Aparte omgevingen voor dev, stage en prod op Kubernetes | Een test raakt productie niet | SRDP draaide één keer op OVHcloud in #66, zonder HR-keten. Pad C bouwt eerst dev in #124, en daarna stage en prod in #134 |
| Domeinnaam | Testdomein `demo-platform.eu`, met domein en DNS bij OVHcloud | Een subdomein van de instelling, met een delegatie naar de DNS van het platform | Gebruikers herkennen de naam, en de instelling houdt hem bij een andere leverancier | Een zone en een DNS-sleutel per omgeving zijn getest in #123. Een delegatie vanuit een domein bij een andere partij is niet getest en staat in #171 |
| Regio | Gravelines, met één zone | Parijs, met drie zones | De dienst overleeft de uitval van een datacenter | Alleen Gravelines is getest. De regio van pad C wordt gekozen in #124 |
| PostgreSQL | Eén container voor alle databases | Managed PostgreSQL per omgeving | Back-up, herstel en minder gedeelde uitval | Gepland in #126 |
| Back-up en herstel | De Compose-stack heeft geen back-up. De chart maakt elke nacht een dump van PostgreSQL op een volume in het cluster | Elke nacht een dump en de databestanden buiten het cluster, met de geheimen apart bewaard, en elk jaar een hersteltest | Na het verlies van het cluster is de dump van de chart ook weg | [Hersteltest #383](../research/2026-12-25-hersteltest-platform.md): op 25 december 2026 kwam het hele platform op OVHcloud terug vanaf een back-up buiten het cluster, met chart 0.1.0-rc.7. Het herstel duurde 15 min 36 s, en 25 tabellen met 2189 rijen synthetische data waren gelijk aan de back-up. Zonder de Secrets `login-client` en `iam-admin-pat` van Zitadel lukt dat niet. Managed PostgreSQL en pad D zijn niet getest. [#422](https://github.com/ceferonl/polder/issues/422) zet de nachtelijke kopie in de chart |
| Secrets | Bestanden op de machine | External Secrets met een secret manager | Rotatie en controle op toegang | Gepland in #127 |
| Pseudonimisering | Niet gebouwd. De demo laadt geen BSN, salaris of verzuim, en O, T en A draaien volgens #421 op simulatiedata, dus geen omgeving heeft dit nu nodig | Als techniek een HMAC-sleutel in een OpenBao die opengaat met een sleutel van de klant. De klant moet een herstart van de kluis kunnen afdwingen, alleen de pipeline mag HMAC's laten berekenen, en elke omgeving krijgt een eigen sleutel. Het moment in de keten staat open | Koppelingen op BSN en personeelsnummer blijven werken zonder leesbare waarden. De gegevens blijven wel persoonsgegevens | [Spike #380](../research/2026-12-24-pseudonimisering-openbao.md) met OpenBao 2.7.4 en synthetische data vond na de bewerking geen leesbare bronwaarden van Bronze tot en met de API. Het advies gaat over de techniek en keurt de kolombehandeling van de spike niet goed voor productie. De toestand van dlt in Bronze bevat nog de nieuwste echte wijzigingsdatum per tabel. Na het intrekken door de klant werkt de kluis door tot een herstart, en de beheerder van de kluis kan de sleutel exporteerbaar maken. TLS, CDC en een HSM zijn niet getest. [#421](https://github.com/ceferonl/polder/issues/421) zoekt het moment van pseudonimiseren uit |
| Toegang voor operators | Headscale op een eigen VM, met een mesh-router per omgeving | Een beheerde dienst of een Headscale met hoge beschikbaarheid | Eén VM met een SQLite-database is een enkel punt van uitval, en een versie-upgrade is nu handwerk | Offline getest in #125. De live run in dev staat open |
| Rollen | Met de hand toegekend in Zitadel | Afgeleid uit groepen in Entra ID | Wie uit dienst gaat, verliest de toegang zonder handwerk in Zitadel | Inloggen met Entra werkt sinds #28. Rollen uit groepen werken in een [spike](../research/2026-12-23-entra-groepen-naar-rollen.md) met een echte Entra-tenant (#167). Dat vraagt een webhook naast Zitadel. De rol verdwijnt pas bij een nieuwe login via Entra, dus pad C heeft kortere sessies en tokens nodig |
| Datacatalogus | De assetcatalogus van Dagster, met lineage in Marquez | OpenMetadata-server | Data stewards zoeken en beschrijven data zonder Dagster | De server is getest in een spike. De inrichting staat in #31 voor Compose. Die voor pad C komt uit #117 en staat in de leaf van dev; de live run op dev volgt na de merge. Een [spike](../research/2026-12-24-datacatalogus-data-stewards.md) toetste de keuze vanuit data stewards (#168). DataHub heeft dezelfde gaten in rollen, contracten en asset checks en kost meer geheugen, dus OpenMetadata blijft. Rollen uit Zitadel, ODCS-contracten en asset checks komen nog niet in OpenMetadata aan |
| Monitoring | Het profiel `monitoring` met Prometheus, Loki, Grafana Alloy en Grafana, plus node-exporter en postgres-exporter in Compose. In Compose leest Alloy de logs via een socket-proxy, die alleen de leesverzoeken doorlaat die Alloy nodig heeft (#392). De bewaartijd is 7 dagen. Dashboards tonen API, platform, host en logs per container. Runs en checks staan in Dagster. De demo telt dead letters in Camel | Alertmanager en tracing. Een apart netwerk voor alleen de socket-proxy en Alloy (#459). Langere bewaartijd en dashboards voor servicebus en platform samen (het UC3-deel). Voor dead letters past een Kafka-exporter of de metrics van de managed Kafka beter | Een storing is zichtbaar voordat een afnemer belt, en de logs van elke container staan op één plek | Het dashboard van pad D toont aanroepen, gemiddelde responstijd en fouten per API-versie (#147) en de leveringen, de doorlooptijd en de dead letters van UC3 (#203). De dashboards `srdp-platform` en `srdp-logs` en het profiel komen uit #377. [Spike #446](../research/2026-12-24-datavloot-en-open-source-platforms.md) adviseert, alleen op papier, voor productie een lijst met mislukte berichten die een beheerder opnieuw kan afspelen |
| Registry voor images | Publieke registries, met onze eigen images op `ghcr.io` | Een beheerde Harbor naast de publieke registry, waar het cluster al zijn images ophaalt | Een storing bij een publieke registry of een verdwenen image houdt dan geen nieuwe pod tegen | Alleen op papier vergeleken in de [vergelijking met een developer platform](../research/2026-12-24-vergelijking-developer-platform.md#registry). Uitgewerkt in #439 |
| Hoge beschikbaarheid | Eén container per dienst | Meer pods voor de API, de hub en de login, verdeeld over nodes en zones, met één schakelaar in de chart | Uitval of onderhoud van één node stopt de dienst niet | Niet getest. Uitgewerkt in #411 |

## Later: volledig Europees

De scores komen van [EU Sovereignty Score](https://eusovereigntyscore.eu/nl), opgehaald op 23 december 2026.
Drie deelscores tellen hier mee, elk van 0 tot 100.

- **J** is de jurisdictie van de maker en zijn eigenaren.
- **L** is de vrijheid van lock-in.
- **B** is de soevereiniteit van broncode en runtime.

Een kandidaat past als J 100 is en L en B elk minstens 80 zijn.
Die grens is onze eigen keuze.
De deelscores voor dataresidentie en sleutels laten wij weg, omdat wij de software zelf draaien.

| Onderwerp | Europese kandidaat | J / L / B | Past | Wat het vraagt of kost |
|---|---|---|---|---|
| Dataplatform als geheel | [Stackable](https://eusovereigntyscore.eu/nl/vendors/stackable), Duitsland | 100 / 90 / 100 | Ja | Levert operators voor onder meer Kafka, Trino, Airflow, Superset en OpenSearch, met betaalde ondersteuning. Vraagt Kubernetes. Dagster, DuckDB en DuckLake zitten er niet in. Op papier neemt Stackable in [spike #176](../research/2026-12-24-stackable-platform.md) alleen Kafka en Trino over, en de praktische delen faalden op de Beelink omdat kind daar geen rootless cluster maakt. Het advies is Stackable niet als basis te nemen, zonder live run (#390 gesloten). Trino, Superset, OpenSearch en Airflow bouwen wij deels zelf in. Wat wij anders willen dan Stackable biedt, zoals Zitadel, images op `dhi.io`, DuckLake en Dagster, blijft onze ondersteuning, dus een instelling krijgt twee loketten |
| Engine en tabelformaat | [DuckDB](https://eusovereigntyscore.eu/nl/vendors/duckdb) met DuckLake, Nederland | 100 / 100 / 100 | Ja | Dit draait nu al. DuckLake heeft geen eigen score. Apache Iceberg scoort 10 / 80 / 65, omdat de stichting Amerikaans is |
| Catalogus van de tabellen | Lakekeeper, Duitsland | Geen score | Onbekend | Alleen nodig bij Iceberg. Werkt in spike #94. Apache Polaris scoort 10 / 80 / 65. Polaris werkt in spike #163 ook op OVHcloud, en het advies van #163 blijft Lakekeeper. [Spike #389](../research/2026-12-24-lakekeeper-oidc-rechten.md) bevestigt dat advies na een test van de login via Zitadel en de rechten per tabel |
| Opslag | [Garage](https://eusovereigntyscore.eu/nl/vendors/garage), Frankrijk | 100 / 95 / 100 | Ja | Zit al in SRDP. In productie beheert de instelling dan zelf de opslag en de back-up |
| PostgreSQL | [PostgreSQL](https://eusovereigntyscore.eu/nl/vendors/postgresql-selfhost), zelf gehost | 100 / 100 / 100 | Ja | Back-up en herstel worden eigen werk. De operator CloudNativePG scoort 10 / 80 / 65 |
| Ontsluiting van bronnen | [dlt](https://eusovereigntyscore.eu/nl/vendors/dlthub), Duitsland | 100 / 70 / 90 | Net niet | Dit draait nu al. Voor CDC is geen Europese vervanger van Debezium (10 / 80 / 65) gevonden |
| Orkestratie | [Kestra](https://eusovereigntyscore.eu/nl/vendors/kestra), Frankrijk | 100 / 80 / 90 | Ja | Kent geen assets zoals Dagster (10 / 80 / 75), dus alle pijplijnen moeten om |
| Broker | Apache Kafka via Stackable, Duitsland | 100 / 90 / 100 voor Stackable | Ja, voor de leverancier | De code van Kafka zelf blijft van een Amerikaanse stichting en scoort 10 / 80 / 75. De uitval van één node in een Kafka-cluster van Stackable met drie nodes is in [spike #176](../research/2026-12-24-stackable-platform.md) niet getest, omdat het kind-cluster op de Beelink niet startte. Stackable valt af als basis. [Spike #394](../research/2026-12-24-strimzi-profiel-ovhcloud.md) mat daarom Strimzi naast de managed Kafka uit #165, en de harde reboot van één node van drie kostte geen bericht |
| Integratie-engine | [Frank!Framework](https://eusovereigntyscore.eu/nl/vendors/frank-framework), Nederland | 100 / 95 / 100 | Ja | Heeft onderdelen voor Kafka, SFTP en SOAP. Pad D kiest Apache Camel (10 / 80 / 65), dus de koppelingen van #98 en #103 moeten dan om |
| Gateway | [Otoroshi](https://eusovereigntyscore.eu/nl/vendors/otoroshi), Frankrijk | 100 / 100 / 100 | Ja | Controleert JWT's tegen een externe login. De portal is een apart product, Daikoku. Gravitee scoort 10 / 60 / 65 |
| Berichtschema's | Karapace van Aiven, Finland | Geen score | Onbekend | Open broncode, met ondersteuning voor Avro, JSON Schema en Protobuf. Aiven als bedrijf scoort 70 / 60 / 35 |
| Inlogdienst | [Zitadel](https://eusovereigntyscore.eu/nl/vendors/zitadel), Zwitserland | 100 / 100 / 90 | Ja | Dit draait nu al |
| Bron van de accounts | [Nubus](https://eusovereigntyscore.eu/nl/vendors/nubus) van Univention, Duitsland | 100 / 95 / 100 | Ja | Vervangt Entra ID (10 / 40 / 15). Dat besluit gaat over de hele instelling. Zolang Entra ID blijft, staat Zitadel ertussen |
| Datacatalogus | [EntryScape Catalog](https://eusovereigntyscore.eu/nl/vendors/entryscape-catalog), Zweden | 100 / 80 / 100 | Ja | Beschrijft datasets volgens DCAT-AP. Lineage uit de pijplijn is niet nagegaan. OpenMetadata scoort 10 / 80 / 75 |
| Monitoring | [Prometheus](https://eusovereigntyscore.eu/nl/vendors/prometheus), Europese gemeenschap | 100 / 95 / 100 | Ja | Voor dashboards is geen passende kandidaat gevonden. De demo gebruikt toch Grafana, dat 10 / 60 / 65 scoort, omdat het Prometheus direct leest (#147). Loki en Alloy komen ook van Grafana Labs, zijn open source onder AGPL en draaien op het platform zelf (#377) |
| Kubernetes | [Gardener](https://eusovereigntyscore.eu/nl/vendors/gardener), Duitsland, of [K3s](https://eusovereigntyscore.eu/nl/vendors/k3s) van SUSE, Luxemburg | 100 / 95 / 100 en 100 / 80 / 100 | Ja | De instelling of een partner beheert de clusters zelf |
| Cloud | [OVHcloud](https://eusovereigntyscore.eu/nl/vendors/ovhcloud), Frankrijk | 100 / 60 / 55 | Nee | Europees, met gesloten software. Hetzner en Aruba Cloud hebben dezelfde totaalscore van 75. Met open software erop blijft een overstap mogelijk |
| Code en images | [Forgejo](https://eusovereigntyscore.eu/nl/vendors/forgejo) met [Woodpecker CI](https://eusovereigntyscore.eu/nl/vendors/woodpecker-ci), Duitsland | 100 / 95 / 100 en 100 / 85 / 100 | Ja | Vervangt GitHub. Lighthouse ondersteunt Forgejo nog niet. Dat staat in [een spike in lighthouse](https://github.com/CorneeldH/lighthouse/issues/1123) |
| Secrets | Geen kandidaat gevonden | Geen | Nee | OpenBao is open en zelf te draaien, en scoort 10 / 80 / 65. De secret manager van STACKIT is Duits en gesloten, en scoort 100 / 40 / 55 |
| Semantische laag | Geen kandidaat gevonden | Geen | Nee | Cube scoort 10 / 80 / 75. Definities als views in DuckDB of PostgreSQL vermijden een extra product |

### Welk risico telt

De maintainer accepteert Dagster, Kafka en Debezium als keuze, ook met een lage score voor jurisdictie.
Alle drie hebben een Apache 2.0-licentie en draaien op eigen servers.
Een versie die wij al gebruiken, blijft onder die licentie beschikbaar.
Het risico zit in nieuwe versies en in de images.

| Onderdeel | Wie erachter zit | Risico op een andere licentie | Terugval |
|---|---|---|---|
| Kafka | Apache Software Foundation | Laag, want geen bedrijf bezit het project | Ondersteuning van een Europese partij, zoals Stackable |
| Debezium | Commonhaus Foundation | Laag, om dezelfde reden | Periodiek ophalen met dlt, zonder verwijderde records |
| Dagster | Dagster Labs. Prefect kondigde in juli 2026 de overname aan | Hoger, want één bedrijf bepaalt de koers | Een fork als die er komt, en anders Airflow of Kestra |

GitHub is een ander soort risico.
Dat is een dienst die een ander beheert, dus een fork of een oude versie helpt niet.

### Wat elk onderdeel doet

Deze onderdelen lijken op elkaar, maar ze lossen elk iets anders op.

| Onderdeel | Vraag die het beantwoordt | Nu in de demo |
|---|---|---|
| Orkestratie | Welke dataverwerking draait wanneer, en in welke volgorde? | Dagster |
| CDC | Welke rij is in de bron gewijzigd of verwijderd? | Debezium |
| Broker | Waar staan de berichten tot elke afnemer ze heeft gelezen? | Kafka |
| Berichtschema's | Welke vorm heeft een bericht, en mag die vorm veranderen? | Het schema zit in elk bericht |
| Integratie-engine | Hoe komt een bericht in de juiste vorm bij een ander systeem? | Apache Camel, sinds #103 voor SOAP en sinds #216 voor de levering van #98. |

Frank!Framework is een integratie-engine en vervangt dus Camel.
Het leest van en schrijft naar Kafka, en het controleert berichten tegen een XML- of JSON-schema.
Het neemt de broker, de orkestratie van dataverwerking en het beheer van schemaversies niet over.
In de broncode is ook geen CDC op het databaselog gevonden.

### Hoe je de scores leest

De twee richtingen botsen vooral bij beheerde diensten.
Een beheerde dienst van een Europese cloud scoort goed op jurisdictie en laag op lock-in en broncode.
Volledig Europees betekent dus meer zelf beheren, of ondersteuning inkopen bij de maker, zoals bij Stackable.

De J van 10 bij Apache- en CNCF-projecten volgt uit het land van de stichting.
De site geeft die score ook als je de software zelf in Europa draait.
De broncode blijft dan open en vrij te gebruiken.

EU Sovereignty Score is een private catalogus van Accans B.V. en geen keurmerk.
Een aanbesteding vraagt een eigen toets, bijvoorbeeld met het instrument van DICTU.
De [onderzoeksnotitie over soevereiniteit](../research/2026-12-20-eu-soevereiniteit-srdp-tooling.md) beschrijft de methode en de beperkingen.

Van de Europese kandidaten draaien nu DuckDB met DuckLake, dlt, PostgreSQL en Zitadel in de demo.
Lakekeeper is getest in spike #94.
De andere kandidaten zijn alleen op papier vergeleken.
