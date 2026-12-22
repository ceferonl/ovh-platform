# Keuzes: nu in de demo en later op een platform

Deze lijst houdt per onderwerp bij wat de demo nu doet en wat beter past bij een platform dat een instelling in productie neemt.
De demo kiest voor eenvoud op één machine met synthetische data.
Een productieplatform vraagt scheiding, herstel, brede leesbaarheid en een exit.

Werk een rij bij zodra een spike of issue iets bewijst.
De kolom "Bewijs" zegt wat wij zelf hebben getest.

## Opslag en data

| Onderwerp | Nu in de demo | Beter voor een platform | Waarom | Bewijs |
|---|---|---|---|---|
| Tabelformaat | DuckLake | Apache Iceberg | Meer engines lezen het, dus een opvolger of tweede tool kan erbij | Spike #94: `CREATE`, `INSERT`, `MERGE` en `DELETE` met DuckDB werken op OVHcloud. De HR-keten draait er nog niet op |
| Catalogus van de tabellen | PostgreSQL, als deel van DuckLake | Lakekeeper of Apache Polaris | Iceberg heeft een REST-catalogus nodig | Lakekeeper werkt in spike #94. Polaris is niet getest |
| Toegang tot de opslag | Eén schrijf- en één leessleutel | Tijdelijke toegang per tabel, uitgegeven door de catalogus | Een gelekte sleutel opent dan minder | Lukt nog niet met DuckDB op OVHcloud (spike #94). OVHcloud gaf Lakekeeper geen tijdelijke sleutels, en DuckDB kan geen remote signing. PyIceberg kan dat wel |
| Wijzigingen uit de bron | Debezium tot en met Silver, en Gold op `mutatiedatum` | Debezium tot en met Gold | Een verwijderd record verdwijnt dan ook uit Gold en de API | Tot en met Silver getest in #102. De rest staat in #150 |
| Opslag voor de API | DuckDB rechtstreeks op DuckLake | Een PostgreSQL-ODS naast Gold | Veel gelijktijdige aanroepen, en los van analytische verwerking | Gepland in #96 |
| Semantische laag | Geen | Definities in het platform, bijvoorbeeld met Cube Core | Elke BI-tool gebruikt dan dezelfde definitie | Spike #155 |

## Integratie

| Onderwerp | Nu in de demo | Beter voor een platform | Waarom | Bewijs |
|---|---|---|---|---|
| Ontsluiting van bronnen | dlt en Debezium, elk met een eigen pad | Eén ontsluitingslaag voor lakehouse, servicebus en API | Elke bron wordt één keer ontsloten | Uit te werken in #157 |
| Broker | Eén Kafka-container | Managed Kafka of een eigen cluster met minstens drie nodes | Uitval van één node mag geen berichten kosten | De container werkt sinds #102. Een cluster is niet getest |
| Gateway | Gravitee CE | Gravitee CE, of APISIX als de portal uit een ander product komt | Alleen Gravitee heeft een open-source portal. APISIX is lichter en staat als bestand in git | Beide getest in #97 |
| Berichtschema's | JSON met het schema in elk bericht | Een schema registry, bijvoorbeeld Apicurio | Een brekende wijziging valt op voordat een afnemer stukgaat | Niet getest |

## Beheer en beveiliging

| Onderwerp | Nu in de demo | Beter voor een platform | Waarom | Bewijs |
|---|---|---|---|---|
| Omgevingen | Eén Compose-stack op één machine | Aparte omgevingen voor dev, stage en prod op Kubernetes | Een test raakt productie niet | SRDP draaide één keer op OVHcloud in #66, zonder HR-keten. De rest is pad C |
| Regio | Gravelines, met één zone | Parijs, met drie zones | De dienst overleeft de uitval van een datacenter | Alleen Gravelines is getest |
| PostgreSQL | Eén container voor alle databases | Managed PostgreSQL per omgeving | Back-up, herstel en minder gedeelde uitval | Gepland in #126 |
| Secrets | Bestanden op de machine | External Secrets met een secret manager | Rotatie en controle op toegang | Gepland in #127 |
| Rollen | Met de hand toegekend in Zitadel | Afgeleid uit groepen in Entra ID | Wie uit dienst gaat, verliest direct de toegang | Niet getest |
| Datacatalogus | De assetcatalogus van Dagster, met lineage in Marquez | OpenMetadata-server | Data stewards zoeken en beschrijven data zonder Dagster | De server is getest in een spike. De inrichting staat stil in #31 |
| Monitoring | Runs en checks in Dagster | Dashboards voor API, servicebus en platform samen | Een storing is zichtbaar voordat een afnemer belt | Uit te werken in #147 |
