# Keuzes: nu in de demo en later op een platform

Deze lijst houdt per onderwerp bij wat de demo nu doet en wat beter past bij een platform dat een instelling in productie neemt.
De demo kiest voor eenvoud op één machine met synthetische data.
Een productieplatform vraagt scheiding, herstel, brede leesbaarheid en een exit.

Werk een rij bij zodra een spike of issue iets bewijst.
De kolom "Bewijs" zegt wat wij zelf hebben getest, en welk issue de volgende stap zet.
Een issue met het label `needs-session` start pas als de maintainer het oppakt.

## Opslag en data

| Onderwerp | Nu in de demo | Beter voor een platform | Waarom | Bewijs |
|---|---|---|---|---|
| Tabelformaat | DuckLake | Apache Iceberg | Meer engines lezen het, dus een opvolger of tweede tool kan erbij | Spike #94: `CREATE`, `INSERT`, `MERGE` en `DELETE` met DuckDB werken op OVHcloud. De HR-keten draait er nog niet op |
| Catalogus van de tabellen | PostgreSQL, als deel van DuckLake | Lakekeeper of Apache Polaris | Iceberg heeft een REST-catalogus nodig | Lakekeeper werkt in spike #94. Polaris is niet getest en krijgt spike #163 |
| Toegang tot de opslag | Eén schrijf- en één leessleutel | Tijdelijke toegang per tabel, uitgegeven door de catalogus | Een gelekte sleutel opent dan minder | Lukt nog niet met DuckDB op OVHcloud (spike #94). OVHcloud gaf Lakekeeper geen tijdelijke sleutels, en DuckDB kan geen remote signing. PyIceberg kan dat wel. Vervolg in spike #164 |
| Wijzigingen uit de bron | Debezium tot en met Silver, en Gold op `mutatiedatum` | Debezium tot en met Gold | Een verwijderd record verdwijnt dan ook uit Gold en de API | Tot en met Silver getest in #102. De rest staat in #150 |
| Opslag voor de API | DuckDB rechtstreeks op DuckLake | Een PostgreSQL-ODS naast Gold | Veel gelijktijdige aanroepen, en los van analytische verwerking | Gepland in #96 |
| Vorige stand van het rapport | DuckLake time travel op de snapshots van `platinum.fte_per_ou`, ten hoogste 144 versies terug | Een historietabel, of een retentie van snapshots die het rapport nodig heeft als het platform snapshots opruimt | Een opruiming van snapshots wist de vorige stand, en een historietabel bewaart hem los van de opslag van de tabel | Getest in #145 met een fixture op DuckLake. Een historietabel is niet gebouwd |
| Semantische laag | Geen | Definities in het platform, bijvoorbeeld met Cube Core | Elke BI-tool gebruikt dan dezelfde definitie | Spike #155 |

## Integratie

| Onderwerp | Nu in de demo | Beter voor een platform | Waarom | Bewijs |
|---|---|---|---|---|
| Ontsluiting van bronnen | dlt en Debezium, elk met een eigen pad | Eén ontsluitingslaag voor lakehouse, servicebus en API | Elke bron wordt één keer ontsloten | Uit te werken in #157 |
| Broker | Eén Kafka-container | Managed Kafka of een eigen cluster met minstens drie nodes | Uitval van één node mag geen berichten kosten | De container werkt sinds #102. Een cluster is niet getest. Spike #165 test de managed Kafka, vóór de uitrol in #105 |
| Gateway | Gravitee CE | Gravitee CE, of APISIX als de portal uit een ander product komt | Alleen Gravitee heeft een open-source portal. APISIX is lichter en staat als bestand in git | Beide getest in #97 |
| Berichtschema's | JSON met het schema in elk bericht | Een schema registry, bijvoorbeeld Apicurio | Een brekende wijziging valt op voordat een afnemer stukgaat | Niet getest. Spike #166 |

## Beheer en beveiliging

Pad C werkt de meeste rijen in deze tabel uit.
Het ontwerp staat in [de spec van pad C](../specs/2026-12-22-pad-c-ovhcloud-productie-design.md).

| Onderwerp | Nu in de demo | Beter voor een platform | Waarom | Bewijs |
|---|---|---|---|---|
| Omgevingen | Eén Compose-stack op één machine | Aparte omgevingen voor dev, stage en prod op Kubernetes | Een test raakt productie niet | SRDP draaide één keer op OVHcloud in #66, zonder HR-keten. Pad C bouwt eerst dev in #124, en daarna stage en prod in #134 |
| Domeinnaam | Testdomein `demo-platform.eu`, met domein en DNS bij OVHcloud | Een subdomein van de instelling, met een delegatie naar de DNS van het platform | Gebruikers herkennen de naam, en de instelling houdt hem bij een andere leverancier | Een zone en een DNS-sleutel per omgeving zijn getest in #123. Een delegatie vanuit een domein bij een andere partij is niet getest en staat in #171 |
| Regio | Gravelines, met één zone | Parijs, met drie zones | De dienst overleeft de uitval van een datacenter | Alleen Gravelines is getest. De regio van pad C wordt gekozen in #124 |
| PostgreSQL | Eén container voor alle databases | Managed PostgreSQL per omgeving | Back-up, herstel en minder gedeelde uitval | Gepland in #126 |
| Secrets | Bestanden op de machine | External Secrets met een secret manager | Rotatie en controle op toegang | Gepland in #127 |
| Rollen | Met de hand toegekend in Zitadel | Afgeleid uit groepen in Entra ID | Wie uit dienst gaat, verliest de toegang zonder handwerk in Zitadel | Inloggen met Entra werkt sinds #28. Rollen uit groepen zijn niet getest en staan in #167 |
| Datacatalogus | De assetcatalogus van Dagster, met lineage in Marquez | OpenMetadata-server | Data stewards zoeken en beschrijven data zonder Dagster | De server is getest in een spike. De inrichting staat in #31 voor Compose en in #117 voor pad C. Spike #168 toetst de keuze vanuit data stewards |
| Monitoring | Runs en checks in Dagster | Dashboards voor API, servicebus en platform samen | Een storing is zichtbaar voordat een afnemer belt | Uit te werken in #147 |
