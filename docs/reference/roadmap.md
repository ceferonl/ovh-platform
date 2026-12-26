# Roadmap: later werk en het moment waarop het nodig is

Deze roadmap bewaart werk dat nu niet nodig is, en zegt wanneer het aan de beurt komt.
[Keuzes: nu in de demo en later op een platform](keuzes-nu-en-later.md) beschrijft per onderwerp wat later beter past, waarom, en wat wij hebben getest.

De roadmap is ingedeeld op het moment dat het werk nodig maakt, en noemt geen datums.
Het kan zijn dat een later moment eerder komt.

## Zo werkt de roadmap

- Een regel verwijst naar een gesloten issue met de uitwerking, of naar een notitie als er nog geen uitwerking is.
- Komt het moment, dan gaat het issue weer open en verdwijnt de regel.
- Een regel zonder issue krijgt pas dan een issue.
- Werk met een vaste datum of een lopende vraag bij een ander blijft een open issue, want een roadmap waarschuwt niet op tijd.

De regels voor de labels staan in [Labels](../developer/labels.md#later-work).

## 1. OVHcloud verhoogt het quotum

Dit werk staat al in open issues, in de milestone "Vervolg: gescheiden omgevingen na uitbreiding bij OVHcloud".
Het antwoord van OVHcloud staat in #264.

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| Stage en prod in een eigen project | Een test raakt productie niet | De genoemde milestone |

## 2. Een eerste klant tekent of betaalt

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| OVHcloud Startup Program aanvragen | Tegoed en hulp van een engineer in het eerste jaar. Deelnemen kan maar één keer, dus te vroeg aanvragen kost het tegoed | #318 en [de programma's van OVHcloud](ovhcloud-programmas.md) |

## 3. Een instelling neemt het platform in productie

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| Beheerde Harbor als registry voor het cluster | Een nieuwe pod start ook als een publieke registry uitvalt of een image verdwijnt | #439 |
| Eén schakelaar voor hoge beschikbaarheid | De API, de hub en de login blijven werken als één node uitvalt. Dat vraagt een cluster met meer nodes, en bij voorkeur meer zones | #411 |

## 4. Een tweede instelling of een extern team komt op hetzelfde platform

De uitwerking van deze drie onderwerpen staat in [de vergelijking met een gedeeld developer platform](../research/2026-12-24-vergelijking-developer-platform.md).

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| Een sjabloon per tenant, met namespace, quotum, rechten en netwerkregels | Een team kan de andere teams op het cluster niet verdringen of bereiken | Nog geen issue |
| Beleid met een tool zoals Kyverno | Een fout in de manifesten van een ander valt op voordat hij schade doet | Nog geen issue |
| Inloggen via een onderwijsfederatie | Gebruikers van meer instellingen en gasten loggen in met hun eigen account | Nog geen issue |

## 5. Een tweede domein, zoals onderwijsdata, komt op hetzelfde lakehouse

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| `hr-seed reset` verwijdert alleen de tabellen en de dlt-state van HR | Een reset van HR laat de tabellen van het andere domein staan | #460 |

## 6. Er komt een nieuwe manier om het lake te lezen of te beheren

Beide onderwerpen zijn kandidaten voor een spike uit #446, en elk heeft een eigen moment.

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| Spike met [Quack on Demand](https://github.com/starlake-ai/qod), zodra SQL-clients of BI-tools direct op DuckLake moeten lezen | Rechten per tabel, rij en kolom boven DuckLake, zonder eigen bouw | Nog geen issue |
| Spike met het [beheerde Lakehouse van OVHcloud](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-getting-started) op Iceberg, zodra het uit de alpha is | Duidelijkheid of een beheerde dienst past bij de keuze voor Iceberg uit #382. DuckDB kan op Iceberg geen `CREATE OR REPLACE`, dus neem dat mee in de test | Nog geen issue |

## 7. Een voorwaarde uit de spike met OpenLakeForge treedt in

Elk onderwerp heeft een eigen moment, en de redenen staan in [het advies van spike #602](openlakeforge.md#advies-per-onderdeel).

| Onderwerp | Wat het oplevert | Uitwerking |
|---|---|---|
| Onderhoud op Iceberg met Floe of Trino, zodra Iceberg de standaard wordt of een omgeving erop blijft draaien | De opslag groeit niet blijvend door met elke vervanging | Nog geen issue |
| dbt op Iceberg met de plugin `duckdb_iceberg`, zodra een project dbt wil draaien met `LAKE_FORMAT=iceberg` | Een team dat SQL kent, kan dbt ook op Iceberg gebruiken | Nog geen issue |
| Projectcode uitrollen als vaste revisie, zodra een team dat wil zonder een release van het hele platform | Een wijziging in projectcode staat sneller op een omgeving | Nog geen issue |
| Geheugen per run naast de limiet tonen, zodra runs op Kubernetes tegen hun limiet lopen en Prometheus het verbruik per pod bewaart | Een limiet volgt uit gemeten verbruik | Nog geen issue |
