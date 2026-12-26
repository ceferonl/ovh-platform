# Pseudonimiseer HR-gegevens in de canonieke laag, en laat niemand zowel Gold als de ODS lezen

Het advies is bouwen, voor de batchroute en voor de CDC-route.
Maak de pseudoniemen in Silver, en splits daarna de canonieke laag in tabellen per gevoeligheid.
In deze keten is Gold die laag.
Een analist leest dan Gold met een pseudoniem, en alleen de ODS-taak koppelt de echte id's terug.

In de spike stond in de gesplitste Gold geen personeelsnummer, BSN, naam, salaris of verzuimreden, ook niet in de databestanden en de catalogus.
De ODS uit de gesplitste tabellen was gelijk aan de ODS uit de ongesplitste Gold.
Een analist met alleen het leesrecht op Gold kwam niet bij de koppeltabel, Silver of de quarantaine, en kon het pseudoniem niet zelf berekenen.

**De rest is groot.**
Wie zowel Gold als de ODS leest, koppelt in deze synthetische set 98,9 procent van de actieve medewerkers één op één terug, met alleen afdeling, fte en startdatum.
Daar is geen sleutel en geen fout in de inrichting voor nodig.
Niemand mag dus beide lezen.
Gold bevat na de splitsing nog steeds persoonsgegevens, en heeft dus toegangsbeheer nodig.

Deze notitie hoort bij [#421](https://github.com/ceferonl/polder/issues/421) en bij de rij "Pseudonimisering" in [keuzes nu en later](../reference/keuzes-nu-en-later.md).
Ze bouwt voort op [de spike van #380](2026-12-24-pseudonimisering-openbao.md), die de HMAC uit OpenBao testte.
De vraag en de acceptatiecriteria van de spike staan in [issue #421](https://github.com/ceferonl/polder/issues/421).

## Begrippen

| Begrip | Betekenis in deze notitie |
|---|---|
| Pseudoniem | Een vaste vervanger van een id, zoals `persnr_` met 32 tekens in plaats van een personeelsnummer |
| HMAC | Een berekening die van een waarde en een geheime sleutel altijd dezelfde uitkomst maakt |
| Canonieke laag | De laag met één opgeschoonde versie van elk gegeven, waar alle afnemers uit putten |
| Silver, Gold en Platinum | In deze keten zijn dat de opgeschoonde rijen, de canonieke tabellen en de tabellen voor één rapport |
| ODS | Een PostgreSQL-kopie van de actuele rijen, waar de API en de koppelingen uit lezen |
| Catalogus | De PostgreSQL-database waarin DuckLake bijhoudt welke tabellen en bestanden er zijn, met statistieken per kolom |
| Splitsing | Eén tabel verdelen over meer catalogi, elk met een eigen leesrecht |
| Koppeltabel | De tabel met het pseudoniem naast het echte id |
| Batch en CDC | De twee routes naar Bronze. Batch leest de bron met dlt. CDC leest wijzigingen uit Kafka, die Debezium daar neerzet |
| Quarantaine | De tabellen met rijen die Silver heeft afgekeurd |
| BIV en FG | De indeling op beschikbaarheid, integriteit en vertrouwelijkheid, en de functionaris gegevensbescherming die haar beoordeelt |

## Uitkomst per criterium van #421

| Criterium | Uitkomst |
|---|---|
| De notitie vergelijkt zes plekken in productie, voor batch en CDC apart | Gedaan in [de vergelijking](#vergelijking-van-zes-plekken). Alleen de splitsing is voor beide routes getest, en dlt voor batch in #380 |
| De zoektest vindt geen bronwaarde in Gold en Platinum | Gehaald voor beide routes, in de tabellen, de databestanden en de catalogus |
| De ODS uit de gesplitste Gold is gelijk aan die uit de ongesplitste Gold | Gehaald voor alle vier de tabellen, in beide routes |
| Een lezer van Gold kan de koppeltabel, Silver en de quarantaine niet lezen, en het pseudoniem niet berekenen | Gehaald. Van de vijftien databases gingen alleen de twee van Gold open, en 900.000 geprobeerde nummers gaven geen treffer |
| Gold is na sleutelrotatie opnieuw te bouwen zonder nieuwe laadbeurt | Gehaald voor batch. Voor CDC is rotatie niet getest |
| De notitie eindigt met een advies voor één plek per route, en legt uit waarom O, T en A simulatiedata gebruiken | Zie [het advies](#advies) en [O, T en A](#o-t-en-a) |
| De spike is met een recept te herhalen en raakt de demo-stack niet | `just spike-pseudo-split-run`, in een eigen Compose-project zonder gepubliceerde poorten |
| De rij over pseudonimisering in de keuzes noemt de uitkomst | Zie de rij "Pseudonimisering" in [keuzes nu en later](../reference/keuzes-nu-en-later.md) |

## Versies en omgeving

| Onderdeel | Versie of waarde | Digest |
|---|---|---|
| Kluizen | OpenBao v2.7.4 (`dhi.io/openbao`) | `sha256:f2dc643f7f80a7583f5ccf48680c4b70e5d6b79c483ac6ec91f1282939e421d5` |
| Bron, catalogi en ODS | PostgreSQL 18.6 (`postgres:18-alpine`) | `sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873` |
| Runner en analist | Python 3.13.11 (`ghcr.io/astral-sh/uv:0.9-python3.13-bookworm-slim`) | `sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca` |
| Bibliotheken | DuckDB 2.0.0 met `ducklake` 417a9117f5 en `postgres_scanner` c0f5a3c0c4, Polars 2.1.0, dlt 1.33.0, psycopg2-binary 2.9.13, httpx 0.28.1 en pydantic 2.13.4 | niet van toepassing |
| Runtime | rootless Podman 5.8.4, aangestuurd met de `docker` CLI 29.10.2 | niet van toepassing |
| Machine | de Beelink, met een AMD Ryzen AI Max+ 395 en 32 threads | niet van toepassing |

De cijfers komen uit drie runs op 25 december 2026, op commit `a2b79b51`, elk vanuit lege volumes.
Ze duurden 259, 181 en 179 seconden en eindigden met exitcode 0.
Elke run gaf 76 regels `RESULT`, namelijk 60 keer `ok`, 16 keer `measured` en geen enkele keer `fails`.
De runs verschillen alleen in de laadtijden, de grootte van de logs en het aantal nieuwe sleutels in de statistieken van de catalogus na de rotatie.
De tabellen hieronder gelden dus voor alle drie, behalve waar een run genoemd staat.
Op dezelfde machine draaiden ook andere taken.

Na deze runs veranderde de spike op drie punten.

- Het foutpad is aangepast. dlt schrijft de melding van een mislukte laadtaak niet meer naar de log, en het startpunt vangt één fout van Polars extra af. Alleen de melding van de splitsing zelf komt in de log, want die noemt alleen tabel, kolom en aantal.
- `main` is in de branch samengevoegd, met de eerste twee delen van [#359](https://github.com/ceferonl/polder/issues/359). Die verplaatsten generieke functies van de demo uit `projects/hr` naar `src/srdp`, en de spike importeert ze nu daar.
- De toetsen zijn strenger. Ze vergelijken ook de afgesloten rijen van de delen, controleren `/cache` bij de analist, en eisen een logregel van OpenBao zelf.

Een bevestigingsrun op 25 december 2026 draaide de eindcode, op commit `2e97bd15` en vanuit lege volumes.
Hij duurde 156 seconden, eindigde met exitcode 0 en gaf 78 regels `RESULT`, namelijk 62 keer `ok`, 16 keer `measured` en geen enkele keer `fails`.
De twee extra regels zijn de vergelijking van de versies, één per route.
De aantallen in de tabellen hieronder waren in deze run gelijk.
De mediaan per stap lag hooguit 0,03 seconde buiten de waarden van run 1 tot en met 3, dus de tabel met laadtijden toont die drie runs.
Het foutpad kwam in geen enkele geslaagde run aan bod, dus alleen offline tests dekken het.

De verwijzingen naar bestand en regel in deze notitie gelden voor de stand na de samenvoeging.

Op commit `a2b79b51` slaagde ook `just spike-openbao-run` van #380, met 100 keer `ok`, 18 keer `measured` en exitcode 0.
De bevestigingsrun van dat recept op commit `2e97bd15` gaf dezelfde aantallen en exitcode 0, in 188 seconden.

## Opzet

De spike breidt het Compose-project van #380 uit en gebruikt de functies van de demo voor Silver, Gold, Platinum en de ODS, uit `projects/hr` en `src/srdp`.
De bron is synthetisch, met 200 gewone medewerkers en enkele foute rijen voor de quarantaine.
De spike voegt BSN, schaal, salaris en verzuim zelf toe, omdat de demo die niet heeft.

```text
Bronze -> Silver -> sleuteltabellen (HMAC uit OpenBao)
             |            |
             +-----> Gold in het geheugen -> splitsen
                                               |-> gold       analist, Platinum
                                               |-> identity   alleen de ODS-taak
                                               '-> sensitive  alleen wie het nodig heeft

gold + identity + sensitive -> ODS-taak -> ODS -> API en koppelingen
```

Bronze, Silver, de sleuteltabellen en de quarantaine staan in een vierde catalogus, `werk`.
Elke catalogus heeft een eigen database, een eigen schrijfrol, een eigen leesrol en een eigen map met databestanden.

| Catalogus | Tabellen | Wat erin staat |
|---|---|---|
| `gold` | `hr_employee`, `hr_contract`, `hr_organisation` en `fte_per_ou` | `person_key` en `contract_key`, met status, afdeling, fte en contractdatums. De geldigheid van medewerkers en contracten is afgerond op een datum |
| `identity` | `hr_employee_identity`, `hr_contract_identity` en `hr_absence_identity` | Het pseudoniem naast het echte id, met de BSN, de namen en de exacte geldigheid |
| `sensitive` | `hr_contract_salary` en `hr_absence` | Schaal en salaris, en de datums en reden van verzuim |

De batchroute leest de bron met dlt.
Voor de CDC-route maakt de spike berichten in de vorm van Debezium, met een verwijderde medewerker, en leest die met de code van de demo (`src/srdp/cdc.py:102-139`).
Beide routes gebruiken daarna dezelfde sleutels en dezelfde splitsing.

Vijf regels houden de splitsing veilig.

- Een kolom zonder vaste toewijzing stopt de run, zodat een nieuwe kolom niet ongemerkt in Gold komt.
- Een id zonder sleutel stopt de run. De melding noemt tabel, kolom en aantal, en geen waarde.
- Een actuele verzuimrij met een andere BSN dan de medewerker stopt de run, want de ODS haalt die BSN uit `identity` en zou anders stil veranderen. Corrigeert de bron de BSN van een medewerker, dan stopt dus elke bouwbeurt tot de verzuimrijen volgen.
- De ongesplitste Gold staat alleen in het geheugen. In de spike gaat die ook naar een aparte ODS, om te vergelijken.
- Elke tabel is gesorteerd op het eigen pseudoniem. De volgorde van het personeelsnummer zou anders verraden welke rij bij wie hoort.

## Bewijs

### Zoektest per catalogus

De test zoekt elke BSN, elk personeelsnummer, elke naam, elk salaris, elke verzuimreden en elke verzuimdatum uit de bron.
Het contractnummer bevat het personeelsnummer en valt daarom onder dezelfde soort.
Het verzuim kreeg datums die nergens anders in de bron voorkomen, zodat een gevonden datum altijd van verzuim is.
De tabel toont hoeveel verschillende waarden de test vond.

| Plek | Namen | BSN's | Personeelsnummers | Salarissen | Redenen | Verzuimdatums |
|---|---|---|---|---|---|---|
| `werk`, tabellen en bestanden | 403 | 201 | 201 | 213 | 122 | 196 |
| `werk`, catalogus bij batch | 10 | 7 | 8 | 6 | 4 | 5 |
| `werk`, catalogus bij CDC | 8 | 6 | 8 | 6 | 3 | 5 |
| **`gold`, tabellen, bestanden en catalogus** | **0** | **0** | **0** | **0** | **0** | **0** |
| `identity`, tabellen en bestanden | 401 | 200 | 200 | 0 | 0 | 0 |
| `identity`, catalogus | 4 | 2 | 2 | 0 | 0 | 0 |
| `sensitive`, tabellen en bestanden | 0 | 0 | 0 | 211 | 121 | 195 |
| `sensitive`, catalogus | 0 | 0 | 0 | 2 | 2 | 4 |
| ODS en API bij batch | 400 | 200 | 200 | 210 | 121 | 195 |
| ODS bij CDC | 398 | 199 | 200 | 209 | 119 | 191 |
| API bij CDC | 398 | 199 | 199 | 209 | 119 | 191 |

Waar geen route staat, waren de aantallen van batch en CDC gelijk.
De catalogus bevat bronwaarden zonder dat iemand een tabel opent, want DuckLake bewaart per kolom de laagste en hoogste waarde.
Een splitsing in tabellen binnen één catalogus is daarom niet genoeg.

Op elke plek plantte de test daarna zelf waarden in een kopie van de tekst, en hij vond die overal.
De logs van de runner, de analist en OpenBao bevatten geen bronwaarde.
De auditlog van OpenBao telde 26 HMAC-aanroepen en geen leesbare invoer.

Het bestaande `personId` is met een vaste waarde uit de code te berekenen uit het personeelsnummer (`projects/hr/src/hr_model/rules.py:9`).
Het stond 200 keer in `werk` en geen enkele keer in `gold`.

### De toetsen vinden een lek

In een aparte run ging de achternaam met opzet naar `gold`.
Het recept stopte met exitcode 1 en gaf precies zes regels met `fails`.
In beide routes vond de test 201 namen in de tabellen, 201 in de bestanden en 2 in de catalogus.

### De ODS en Platinum blijven gelijk

De runner bouwde de ODS twee keer, namelijk rechtstreeks uit de ongesplitste Gold en uit de drie catalogi.
De vier tabellen hadden dezelfde kolommen en dezelfde inhoud, in beide routes.
De ODS bevat geen pseudoniem, zodat een afnemer van de API niet rechtstreeks met Gold kan koppelen.
Platinum was in alle drie de bouwbeurten per route gelijk aan Platinum uit de ongesplitste Gold.

### De analist kan niet koppelen

De dienst `analist` heeft alleen de leesrol en de databestanden van `gold`.
Daarnaast ziet hij de code van de demo en de spike, en `/cache` met de Python-omgeving en de extensies van DuckDB, alles alleen-lezen.
De runner vult `/cache`, dus de toets op de bestanden faalt als daar iets anders staat.
In de bevestigingsrun stond er niets anders.

| Poging | Uitkomst |
|---|---|
| Elke database op de server openen | `batch_gold` en `cdc_gold` gaan open, en hun tabellen zijn te lezen. De dertien andere weigeren, waaronder `werk`, `identity`, `sensitive` en de ODS van beide routes |
| De bestanden van de andere catalogi lezen | De mappen bestaan niet in zijn container |
| OpenBao en de bron bereiken | Hun namen zijn op zijn netwerk niet te vinden |
| Het pseudoniem berekenen uit alle 900.000 nummers van zes cijfers, met `uuid5`, MD5, SHA-1 en SHA-256 | 0 treffers op 200 pseudoniemen. De zeven geplante controles vond de test wel |

De derde poging bewijst alleen dat de namen niet te vinden zijn.
De runner bereikte dezelfde diensten vlak daarvoor wel, dus ze stonden aan.
Een verbinding op IP-adres is niet geprobeerd.

Met het recht op HMAC's is de koppeling wel te maken.
De runner berekende uit de personeelsnummers alle 200 pseudoniemen, in beide routes.
Zonder token en met een verzonnen token gaf OpenBao HTTP 403, en met het token van de pipeline HTTP 200.

Beide routes gaven dezelfde 200 personen hetzelfde pseudoniem.
De HMAC komt na het opschonen, dus de route maakt voor de sleutel niet uit.

### Afgekeurde rijen

De afgekeurde rijen staan leesbaar in de quarantaine in `werk`.
De toets telt per route vijf afgekeurde ids, namelijk één medewerker, drie contracten en één verzuimrij.
Geen daarvan staat in `identity`.
De zoektest kan een afgekeurde rij in `gold` of `sensitive` niet zien, want zo'n rij draagt daar een pseudoniem, zoals een `contract_key`.
De bevestigingsrun vergeleek daarom elke versie van medewerkers, contracten en verzuim in `gold` en `sensitive` met die in `identity`, op het eigen pseudoniem van de rij, geldigheid als datum en `is_current`.
Ook de afgesloten versies telden mee.
In beide routes waren ze gelijk, met 201 versies van medewerkers, 213 van contracten en 121 van verzuim.
Een afgekeurde medewerker, contract of verzuimrij staat dus ook niet onder een pseudoniem in `gold` of `sensitive`.
Verwijzingen naar een andere persoon, zoals die naar een leidinggevende, vallen buiten deze vergelijking.
Daar stopt de splitsing zelf bij een id zonder sleutel uit Silver.

De toets laat rijen buiten beschouwing die door een verwijdering zijn afgekeurd.
Bij CDC is dat er één, volgens een offline telling met de code van de spike.
De quarantaine van contracten bevat daar vier rijen, tegen drie bij batch.
De vierde rij is een contract van de verwijderde medewerker, met de regel `person_deleted`.
Dezelfde versie staat ook als afgesloten rij in `gold`, `identity` en `sensitive`.
Dat hoort bij het ontwerp, want de versie was tot de verwijdering geldig en blijft deel van de historie.
Een lezer van Gold ziet die versie dus wel, met een pseudoniem en zonder de reden van afkeuring.

Verzuim volgt die regel niet.
Een verzuimversie vanaf de verwijdertijd van de medewerker valt in de spike weg zonder afgekeurde rij.
De synthetische data bevat dit geval niet, en het hoort bij [de bouw](#wat-er-moet-veranderen).

### Sleutelrotatie, alleen batch

De runner roteerde de sleutel in OpenBao, vulde de sleuteltabellen opnieuw en bouwde Gold opnieuw uit Silver.

| Toets | Uitkomst |
|---|---|
| Pseudoniemen | 200 personen en 212 contracten kregen allemaal een nieuw pseudoniem |
| ODS en Platinum | gelijk aan de stand vóór de rotatie |
| Bronze | evenveel rijen als ervoor, dus geen nieuwe laadbeurt |
| Bestanden direct na de bouw | alle 412 oude pseudoniemen stonden er nog |
| Tabellen, bestanden en catalogus na het opruimen van de snapshots | geen oud pseudoniem meer |

DuckLake bewaart oude versies van een tabel als snapshot.
Zonder opruimen staan oude en nieuwe pseudoniemen dus naast dezelfde gegevens, en zijn ze aan elkaar te koppelen.
Rotatie is pas klaar als de oude snapshots verlopen en hun bestanden gewist zijn.
[#450](https://github.com/ceferonl/polder/issues/450) gaat over dat onderhoud.

### Laadtijd

De tabel toont per run de mediaan van drie bouwbeurten, in seconden.
De tijd van een stap telt ook het openen van de catalogi die ze gebruikt.

| Stap | Batch, run 1 | Batch, run 2 | Batch, run 3 | CDC, run 1 | CDC, run 2 | CDC, run 3 |
|---|---|---|---|---|---|---|
| Sleutels, met de HMAC's | 0,291 | 0,388 | 0,411 | 0,324 | 0,309 | 0,281 |
| Gold in het geheugen | 0,026 | 0,038 | 0,034 | 0,024 | 0,031 | 0,032 |
| Splitsen | 0,010 | 0,011 | 0,011 | 0,010 | 0,010 | 0,010 |
| Drie catalogi schrijven | 0,777 | 0,933 | 0,856 | 0,742 | 0,799 | 0,754 |
| Platinum | 0,338 | 0,424 | 0,424 | 0,347 | 0,372 | 0,344 |
| ODS uit drie catalogi | 0,546 | 0,792 | 0,668 | 0,604 | 0,658 | 0,559 |
| ODS rechtstreeks, ter vergelijking | 0,030 | 0,044 | 0,038 | 0,036 | 0,037 | 0,030 |

De spike schrijft de ongesplitste Gold in geen tabel, dus de tijd zonder splitsing is een schatting uit #380.
Daar kostte de laag Gold, met het schrijven, 0,28 tot 0,34 seconden en de ODS 0,04 tot 0,06 seconden, op dezelfde machine.
De sleutels, Gold, het splitsen, het schrijven en de ODS kosten hier samen 1,6 tot 2,2 seconden, als som van de medianen.
De splitsing voegt dus ongeveer 1,2 tot 1,8 seconden per bouwbeurt toe bij 200 medewerkers.
Bijna alles zit in het openen, schrijven en lezen van de extra catalogi en in de sleutels, want het splitsen zelf kost 0,01 seconde.
Een meting met de aantallen van een echte instelling ontbreekt.

## Wat er overblijft

### Wie Gold en de ODS leest, vindt bijna iedereen terug

De spike mat welk deel van de actieve medewerkers één op één te koppelen is op kolommen die in Gold en in de ODS staan.

| Kolommen | Batch, 186 personen | CDC, 185 personen |
|---|---|---|
| Afdeling, fte en eerste startdatum | 98,9 procent | 98,9 procent |
| Ook de datums waarop de contracten geldig werden | 100 procent | 98,9 procent |
| Ter vergelijking, met de exacte tijdstippen | 100 procent | 98,9 procent |

De drie getallen van CDC zijn gelijk omdat alle nagemaakte snapshotrijen één tijdstip delen.
De conclusie over datums en tijdstippen rust daarom alleen op batch.
Daar helpt het afronden op een datum niet, want met de datums is al iedereen te koppelen.
De eerste rij laat zien dat ook het weglaten van alle datums van geldigheid het probleem niet oplost.

Het percentage komt van een kleine synthetische set en kan bij een echte instelling anders zijn.
De eis blijft gelijk, want niemand mag leesrecht op zowel Gold als de ODS hebben.
Dat geldt ook voor een afnemer van de API die daarnaast rapporten op Gold maakt.
Een ODS met minder kolommen per koppeling verkleint het risico, en is niet gemeten.

### Kennis van buiten het platform

Iemand die alleen Gold leest, kan een collega herkennen aan afdeling, fte en startdatum.
Gold bevat ook de naam van elke afdeling met het pseudoniem van de leidinggevende.
Wie weet wie een afdeling leidt, kent dus het pseudoniem van die persoon, en daarmee alle rijen in Gold.
[De notitie van #380](2026-12-24-pseudonimisering-openbao.md#leidinggevenden) mat dat 11,3 procent van de actieve medewerkers een afdeling leidt.

### Het recht op HMAC's is even gevoelig als de sleutel

Wie HMAC's mag laten berekenen en Gold leest, probeert alle personeelsnummers.
#380 berekende daarvoor ongeveer 17 seconden.
Alleen de taak die de sleuteltabellen vult, mag dit recht dus hebben.
In de spike deed één runner al het werk, dus die scheiding tussen taken is niet getest.

Rotatie neemt dit risico voor oude gegevens niet weg.
Volgens [de documentatie van OpenBao](https://github.com/openbao/openbao/blob/v2.7.4/website/content/docs/api/secret/transit.mdx) mag een aanroep een oudere sleutelversie vragen, zolang `min_encryption_version` die niet uitsluit.
De oude pseudoniemen in een back-up of een export blijven dan te berekenen.
Het ophogen van die grens is niet getest.

### Plekken waar leesbare waarden blijven

- **`werk`.** Bronze, Silver en de quarantaine blijven volledig leesbaar, met de sleuteltabellen erbij. Alleen de pipeline en de beheerder van de afgekeurde rijen horen daar te lezen.
- **De Kafka-topics.** De topics `hr-cdc.public.*` hebben `retention.ms=-1` en bewaren leesbare waarden voor altijd (`deploy/docker/kafka-init.sh:24-29`).
- **`identity`.** De exacte `mutatiedatum` van verzuim staat in `hr_absence_identity`. In een echte bron ligt die vaak op de dag van de ziekmelding, en dan verraadt ze de begindatum. Bij CDC staat daar het tijdstip van de wijziging in de bron. De tabel noemt geen persoon, en een lezer die ook `sensitive` leest, vindt daar het pseudoniem van de persoon. De zoektest ziet dit niet, omdat hij alleen de begin- en einddatum zoekt.
- **De ODS na een verwijdering.** Bij CDC bleef het personeelsnummer van de verwijderde medewerker als leidinggevende van één afdeling in de ODS staan, volgens een offline telling met de code van de spike. Dat doet de demo nu ook, want de splitsing bewaart de inhoud.

### Gepseudonimiseerd is niet anoniem

Gepseudonimiseerde gegevens blijven persoonsgegevens onder de [AVG](https://eur-lex.europa.eu/eli/reg/2016/679/oj), zoals overweging 26 zegt.
De splitsing verlaagt de BIV van een tabel niet vanzelf.
De demo gebruikt nu per Gold-tabel de BIV uit [het HR-model](../reference/hr-model.md), en geen FG of privacy officer heeft die waarden beoordeeld.
De BIV van de gesplitste tabellen is daarom een open vraag voor een FG.

| Tabel | BIV nu | Vraag voor de FG |
|---|---|---|
| `gold.hr_employee` | m·h·h | Wordt de vertrouwelijkheid lager zonder naam en nummer, terwijl bijna elke rij uniek is? |
| `gold.hr_contract` | l·m·m | Verandert de waarde, nu het salaris apart staat en een persoon herkenbaar blijft? |
| `gold.hr_organisation` | l·m·l | Past een lage vertrouwelijkheid bij het pseudoniem van de leidinggevende naast de naam van de afdeling? |
| `gold.fte_per_ou` | geen | Vanaf hoeveel medewerkers per afdeling is een totaal geen persoonsgegeven meer? |
| `identity.hr_employee_identity` | geen | Welke waarde krijgt de tabel die elk pseudoniem oplost, met BSN en naam? |
| `identity.hr_contract_identity` | geen | Volgt deze tabel de medewerker, omdat het contractnummer het personeelsnummer bevat? |
| `identity.hr_absence_identity` | geen | Telt een tijdstip van een ziekmelding zonder persoon als gegeven over gezondheid? |
| `sensitive.hr_contract_salary` | geen | Welke waarde krijgt een salaris bij een pseudoniem? |
| `sensitive.hr_absence` | geen | Welke eisen gelden voor gegevens over gezondheid bij een pseudoniem? |

## Vergelijking van zes plekken

De eerste tabel vat de vergelijking samen, en daarna volgt een tabel per plek.
"Niet getest" betekent dat de uitspraak rust op documentatie, code of redenering.

| Plek | Bewijs | Batch | CDC |
|---|---|---|---|
| 1. In Kafka Connect | Niet getest | Bestaat niet in deze route | Valt af, want de berichtsleutel blijft leesbaar en de ODS verliest de echte id's |
| 2. In dlt, vóór Bronze | Batch getest in #380, CDC niet getest | Valt af, want de ODS verliest de echte id's | Valt af om dezelfde reden, en de topics blijven leesbaar |
| **3. Sleutel in Silver, splitsing in Gold** | **Getest** | **Advies** | **Advies, met afgeschermde topics** |
| 4. Een aparte analytische kopie van Gold | Niet getest | Mogelijk, met dubbele opslag en één grote gevoelige Gold | Gelijk aan batch |
| 5. Pas in Platinum | Niet getest | Mogelijk, als een analist nooit Gold leest | Gelijk aan batch |
| 6. Bij het lezen | Niet getest | Mogelijk, als elke lezer langs de bemiddelde route gaat, en die is nog niet gebouwd | Gelijk aan batch |

In de demo van nu leest één rol, `ducklake_reader`, elke laag van de lake (`src/srdp/setup/catalog.py:55-67`).
Elke plek vraagt dus ook een scheiding van rechten die er nu niet is.

### 1. In Kafka Connect

Deze plek is niet getest.
[Debezium 3.7](https://debezium.io/documentation/reference/3.7/connectors/postgresql.html) kan tekstkolommen vervangen door een hash met een salt, met `column.mask.hash.v2`.
De connector van de demo doet dat niet (`deploy/docker/kafka-connect/connect-config.sh:70-88`).

| Vraag | Batch | CDC |
|---|---|---|
| Leesbare waarden, en wie erbij kan | Deze route gebruikt geen Kafka Connect. Alles blijft leesbaar zoals nu | De berichtsleutel blijft leesbaar, want `TableSchemaBuilder` past de maskering alleen toe op de waarde van een bericht. De sleutel van `employee` is het personeelsnummer, en die van `contract` bevat het. Salaris en datums zijn geen tekst en blijven ook leesbaar. Oude berichten veranderen niet. De gebruikers `cdc-connect` en `cdc-reader` kunnen erbij, en de beheerder van Kafka ook |
| ODS herleidbaar | Niet van toepassing | Nee. Er is geen koppeltabel, dus de echte id's zijn na Kafka weg |
| Afgekeurde rijen | Niet van toepassing | De quarantaine bevat de hash. De hash komt vóór het opschonen, dus een BSN met een spatie krijgt een andere hash dan dezelfde BSN zonder |
| Rotatie | Niet van toepassing | Een nieuwe salt vraagt een nieuwe snapshot van de bron en een nieuwe Bronze |
| Kosten | Niet van toepassing | Weinig bouw, want het is een instelling. De salt staat in de config van de connector, en die staat in het topic `hr-cdc.connect-configs`. Wie de salt kent, kan alle nummers proberen |

### 2. In dlt, vóór Bronze

Voor batch komen deze antwoorden uit [de metingen van #380](2026-12-24-pseudonimisering-openbao.md).
Voor CDC is deze plek niet getest.

| Vraag | Batch | CDC |
|---|---|---|
| Leesbare waarden, en wie erbij kan | Van Bronze tot en met de API vond #380 geen bronwaarde. De toestand van dlt in Bronze bevat de nieuwste echte wijzigingsdatum per tabel, en elke lezer van Bronze kan die lezen | De topics blijven volledig leesbaar, want dlt leest de berichten na Kafka (`src/srdp/cdc.py:319-335`) |
| ODS herleidbaar | Nee. Ook de ODS en de API bevatten alleen pseudoniemen, dus een koppeling op personeelsnummer met een ander systeem breekt | Nee, om dezelfde reden |
| Afgekeurde rijen | Staan met pseudoniemen in de quarantaine. Fouten in namen, zoals spaties en hoofdletters, zijn niet meer te zien | Gelijk aan batch |
| Rotatie | Een volledige nieuwe laadbeurt uit de bron, want Bronze voegt alleen rijen toe. Niet getest in #380 | Alle berichten opnieuw lezen. Dat kan alleen zolang de topics alles bewaren |
| Kosten | Een volledige laadbeurt duurde in de eerste twee runs van #380 2,0 tot 2,6 seconden, met en zonder pseudonimisering. Ze vroeg 1.525 HMAC's. Elke bronkolom vraagt een vaste behandeling | Dezelfde behandeling in het lezen van de berichten, naast de bescherming van de topics |

### 3. Een sleutel in Silver en een splitsing in Gold

Deze plek is getest voor batch en CDC, behalve waar iets anders staat.
Van de lezers is alleen de analist getest, en de verdeling over de andere lezers is het ontwerp.

| Vraag | Batch | CDC |
|---|---|---|
| Leesbare waarden, en wie erbij kan | In `werk` alleen de pipeline en de beheerder van de afgekeurde rijen, in `identity` alleen de ODS-taak, in `sensitive` wie het nodig heeft, en in de ODS de API en de koppelingen. Een lezer van Gold kan bij geen van deze plekken | Gelijk aan batch. De topics blijven daarnaast leesbaar voor `cdc-connect` en `cdc-reader` |
| ODS herleidbaar | Ja. De inhoud is gelijk aan die uit de ongesplitste Gold | Ja, met dezelfde toets |
| Afgekeurde rijen | Leesbaar in `werk`, dus de beheerder van de afgekeurde rijen kan ze nog herstellen. Een lezer van Gold ziet ze niet | Gelijk aan batch, behalve voor een rij die door een verwijdering is afgekeurd. Die staat in de quarantaine, en als afgesloten versie ook in `gold`, `identity` en `sensitive`. Een lezer van Gold ziet haar met een pseudoniem |
| Rotatie | Sleuteltabellen en Gold opnieuw bouwen uit Silver, en daarna oude snapshots opruimen. Geen nieuwe laadbeurt | Niet getest. Beide routes gebruiken dezelfde code na Silver, dus de verwachting is gelijk |
| Kosten | Vier catalogi met eigen rollen en opslag, een ODS-taak die er drie leest, en ongeveer 1,2 tot 1,8 seconden extra per bouwbeurt bij 200 medewerkers | Gelijk aan batch, met de bescherming van de topics erbij |

### 4. Een aparte analytische kopie van Gold

Deze plek is niet getest.
De herleidbare Gold blijft staan, en een tweede Gold bevat de pseudoniemen.

| Vraag | Batch | CDC |
|---|---|---|
| Leesbare waarden, en wie erbij kan | In Bronze, Silver, de quarantaine, de ODS en de hele herleidbare Gold. Wie die Gold leest, ziet naam, salaris en verzuim bij elkaar. De analist mag alleen bij de kopie, en die heeft een eigen catalogus nodig | Gelijk aan batch, met de topics erbij |
| ODS herleidbaar | Ja, de ODS-taak verandert niet | Ja |
| Afgekeurde rijen | Leesbaar in de quarantaine, zoals nu | Gelijk aan batch |
| Rotatie | Alleen de kopie opnieuw bouwen, en daarna oude snapshots opruimen | Gelijk aan batch |
| Kosten | Alle gegevens van Gold staan dubbel, met twee sets contracten en checks. De ODS-taak blijft eenvoudig | Gelijk aan batch |

### 5. Pas in Platinum

Deze plek is niet getest.
Gold blijft herleidbaar, en alleen Platinum is voor analisten.

| Vraag | Batch | CDC |
|---|---|---|
| Leesbare waarden, en wie erbij kan | In alle lagen tot en met Gold, en in de ODS. Een analist die Gold mag lezen, ziet alles | Gelijk aan batch, met de topics erbij |
| ODS herleidbaar | Ja, de ODS-taak verandert niet | Ja |
| Afgekeurde rijen | Leesbaar in de quarantaine, zoals nu | Gelijk aan batch |
| Rotatie | Alleen Platinum opnieuw bouwen, en daarna oude snapshots opruimen | Gelijk aan batch |
| Kosten | Nu het minst, want Platinum bevat alleen totalen per afdeling (`projects/hr/src/etl/platinum.py:38-71`). Elke vraag op het niveau van een persoon vraagt later een eigen tabel in Platinum | Gelijk aan batch |

### 6. Bij het lezen, via de bemiddelde route

Deze plek is niet getest.
Een dienst voert de query uit namens de lezer en vervangt de id's in een view of in de query zelf.

| Vraag | Batch | CDC |
|---|---|---|
| Leesbare waarden, en wie erbij kan | In alle lagen. Volgens [ADR 0009](../adr/0009-data-plane-credential-materialization.md) kan alleen een bemiddelde route per kolom maskeren. Wie een directe verbinding met DuckLake heeft, omzeilt de view | Gelijk aan batch, met de topics erbij |
| ODS herleidbaar | Ja, de opslag verandert niet | Ja |
| Afgekeurde rijen | Leesbaar in de quarantaine. Een view daarop vraagt een eigen behandeling per kolom | Gelijk aan batch |
| Rotatie | Alleen de sleutel van de dienst, zonder nieuwe bouw. Eerdere uitvoer bij gebruikers houdt oude pseudoniemen | Gelijk aan batch |
| Kosten | Het hoogst aan bouw en beheer. [ADR 0008](../adr/0008-identity-propagation-and-data-contracts.md) laat nog open of deze route kolommen mag maskeren, en ADR 0009 kiest nog geen middel | Gelijk aan batch |

## Advies

### Hoe het advies tot stand komt

De spec legde de regel vooraf vast.

| Oordeel | Regel |
|---|---|
| Bouwen | Alle testen van de spec slagen |
| Aanpassen | Een test faalt, en de regel voor "niet doen" geldt niet |
| Niet doen | De zoektest vindt een bronwaarde in `gold`, of de analist kan de koppeling maken |

Alle testen slaagden in de drie runs, dus het oordeel is "bouwen".
Bij dat oordeel is de splitsing het advies voor elke route waarin ze getest is.
De koppeling via Gold en de ODS samen valt buiten die testen, omdat de analist geen recht op de ODS heeft.
De spec behandelt haar vooraf als rest, met de eis dat niemand beide rechten heeft.

### Per route

- **Batch.** Maak de sleutels in Silver, en splits de canonieke laag. Pseudonimiseer niet in dlt, omdat koppelingen dan breken.
- **CDC.** Maak de sleutels in Silver, en splits de canonieke laag, met dezelfde code als batch. Scherm de topics af en geef ze een bewaartermijn, want de splitsing verandert ze niet.

### Welke laag canoniek is

Het advies geldt voor de canonieke laag, en die heet niet overal Gold.

| Indeling | Canonieke laag | Waar de splitsing zit | Wat de analist leest |
|---|---|---|---|
| Bronze, Silver, Gold en Platinum, zoals in deze keten | Gold | Na Silver, bij het schrijven van Gold | Gold en Platinum |
| Bronze, Silver en Gold | Silver | Na het opschonen, bij het schrijven van Silver | De open tabellen van Silver, en Gold |

De tweede indeling is ook die van [het ontwerp van onderwijsdata-schema](https://github.com/cedanl/onderwijsdata-schema/blob/b0d9b67/docs/superpowers/specs/2026-12-18-onderwijsdata-schema-design.md), dat een persoon splitst in `PersonIdentity` en `Person`.
De spike testte alleen de eerste indeling.

Een instelling kan de ODS ook zien als opgeschoonde brondata, dus als Silver.
In deze keten voedt Silver dan de ODS, en heeft de ODS-taak `identity` niet meer nodig.
De splitsing van Gold blijft gelijk.
In een keten met drie lagen koppelt de ODS-taak de gesplitste tabellen van Silver, zoals hier die van Gold.
Deze variant is niet getest.

### Een HMAC of een willekeurige sleutel

De spike gebruikt een HMAC uit OpenBao.
Dezelfde persoon krijgt dan altijd hetzelfde pseudoniem, ook als de sleuteltabel verloren gaat.
Daar staat tegenover dat de koppeling met het HMAC-recht te berekenen is.

Een willekeurige sleutel die alleen in de sleuteltabel staat, is een alternatief zonder kluis.
Niemand kan die berekenen.
Gaat de tabel verloren, dan is ook de koppeling met eerdere pseudoniemen weg, dus de tabel heeft een back-up nodig.
Deze variant is niet getest.
De keuze hoort bij de bouw.

### Wat ernaast nodig is

1. **Niemand leest zowel Gold als de ODS.** Leg dit vast bij het toekennen van rollen, en controleer het periodiek. De techniek dwingt dit niet af.
2. **Elke catalogus heeft eigen rechten, ook in de opslag.** Een leesrol per database is niet genoeg als alle bestanden met één S3-sleutel te lezen zijn. [#388](https://github.com/ceferonl/polder/issues/388) regelt een S3-gebruiker per dienst.
3. **De topics zijn afgeschermd en hebben een bewaartermijn.** Alleen de connector en de lezer van Bronze horen erbij te kunnen. Met een termijn is Bronze niet meer volledig uit de topics te herbouwen, dus dat vraagt een back-up van Bronze.
4. **Alleen de sleuteltaak mag HMAC's laten berekenen.** Verhoog na een rotatie ook de laagste toegestane sleutelversie.
5. **Oude snapshots verlopen.** Anders blijven oude pseudoniemen en verwijderde gegevens leesbaar.
6. **De voorwaarden van #380 over OpenBao blijven gelden**, zoals TLS, bewaking en een aparte rol voor het beheer.

Ook plekken buiten de keten kunnen waarden bevatten.
De spike las daarvoor de code en testte deze plekken niet.

| Plek | Wat er nu in staat | Bestand en regel | Wat nodig is |
|---|---|---|---|
| Lineage in Marquez | Namen en typen van kolommen, de herkomst per kolom en het aantal rijen. Geen waarden | `src/srdp/lineage/openlineage_bridge.py:92-130` | Kolomnamen zoals `bsn` tonen waar gevoelige gegevens staan. Beperk wie de lineage leest |
| OpenMetadata | Dezelfde events uit Dagster, met alleen de datasets van de lake. De inrichting registreert ook namen en typen van kolommen | `src/srdp/openmetadata/sensor.py:74-91` en `:139-147`, en `src/srdp/openmetadata/setup.py:246-257` | Er staat geen profiler aan en er zijn geen voorbeeldrijen. Laat dat zo voor `werk`, `identity` en `sensitive` |
| Events op `srdp.gold.materialized` | Tabel, run, job, aantal rijen en `max_modified_at` | `src/srdp/events/model.py:58-68` | `max_modified_at` is het exacte tijdstip van de laatste wijziging (`src/srdp/events/watermark.py:10-24`). Met de ODS erbij wijst dat vaak één persoon aan. Hetzelfde tijdstip staat bij de assets in Dagster |

De demobron laat zien hoe scherp zo'n tijdstip is.
Volgens een telling met de code van de bron is `mutatiedatum` uniek voor alle 200 medewerkers en alle 212 contracten.
Afgerond op een datum is ze nog uniek voor 149 medewerkers en 147 contracten.

### Wat er moet veranderen

Het vervolg staat in [#474](https://github.com/ceferonl/polder/issues/474), met de volledige lijst en de open beslissingen.

| Onderdeel | Wijziging |
|---|---|
| `projects/hr`, Silver | Sleuteltabellen voor medewerkers en contracten, in beide routes |
| `projects/hr`, Gold | De assets rekenen samen in het geheugen. Nu leest `gold.hr_employee` de contracten met echte id's terug uit de opslag (`projects/hr/src/etl/gold.py:460-468`) |
| `projects/hr`, ODS | De taak koppelt drie catalogi, en stopt als een actuele rij geen tegenhanger heeft of als de delen uit verschillende runs komen. Dat vraagt een gedeeld run-id op de delen, of een vergelijking van de geldigheid |
| `projects/hr`, Platinum | Personen tellen op `person_key` (`projects/hr/src/etl/platinum.py:56`) |
| `projects/hr`, verzuim | Verzuim na een verwijdering gaat naar de quarantaine, zoals contracten dat nu doen |
| `src/srdp`, event | Een watermark zonder exact tijdstip van één persoon. UC3 gebruikt `max_modified_at` nu om te bepalen wat nieuw is |
| `src/srdp`, CDC | `parse_change` geeft bij een kapot bericht de fout van pydantic door, en die bevat bronwaarden (`src/srdp/cdc.py:118`). In productie staan die dan in de log van de run |
| `src/srdp`, lake | Meer dan één catalogus per project. Nu kennen `io/lake.py`, `io/ducklake.py` en `io/io_manager.py` er één |
| `src/srdp`, inrichting | Vier databases met rollen en Secrets. `setup/bootstrap.py` en `setup/catalog.py` ondersteunen dat per database al |

## O, T en A

Productie levert geen gegevens aan O, T of A.
Elke omgeving heeft een eigen bron, dus daar valt niets te pseudonimiseren.
Dat past beter dan gepseudonimiseerde productiegegevens, want die blijven persoonsgegevens.
In deze spike was bijna elke actieve medewerker met drie kolommen terug te vinden door wie zowel Gold als de ODS leest.

- **O** bevat weinig gegevens, en die zijn synthetisch.
- **T** bevat alleen wat een test nodig heeft, ook synthetisch.
- **A** gebruikt simulatiedata die er realistisch uitziet, zodat gebruikers de keten echt kunnen valideren.

De demobron is daarvoor nog te beperkt, met 200 medewerkers en geen BSN, salaris of verzuim.
[#430](https://github.com/ceferonl/polder/issues/430) gaat over realistische simulatiedata voor A.

Vraagt een instelling toch om echte patronen in A, dan ligt het moment vóór de bron van A.
Dat is dan een extract dat al gepseudonimiseerd is.
De spike testte dat niet.

## Grenzen

**De CDC-route**

- De spike maakt de berichten zelf en gebruikt geen Kafka. Topics, rechten op topics en de connector zijn niet getest.
- De uitspraken over maskeren komen uit de documentatie van Debezium 3.7 en [de broncode van 3.7.1](https://github.com/debezium/debezium/blob/v3.7.1.Final/debezium-connector-common/src/main/java/io/debezium/relational/TableSchemaBuilder.java). De demo gebruikt 3.8.0. Die versie is niet getest.
- Rotatie is bij CDC niet getest.

**Opslag en rechten**

- De databestanden staan in lokale mappen. De analist ziet de andere mappen niet omdat ze in zijn container ontbreken. Dat bewijst geen rechten op S3, zie #388.
- Alleen de leesrol van `gold` is op weigeringen getest. De andere leesrollen delen in de spike een wachtwoord, dus de scheiding tussen lezers van `identity` en `sensitive` is niet getest.
- De spike gebruikt DuckLake. Een andere catalogus, zoals die van Iceberg, is niet getest.
- De API van #380 draait in het proces van de runner. De zoektest leest haar uitvoer, en een poging van de analist om de API als dienst te bereiken is niet getest.
- Vier catalogi zijn geen transactie. Valt een run tussen twee catalogi stil, dan stopt de ODS-taak alleen als een actuele rij geen tegenhanger heeft. Die regel vergelijkt alleen sleutels. Delen uit verschillende runs met dezelfde actuele sleutels koppelen dus zonder fout, bijvoorbeeld met een nieuwe fte naast een oude `modified_at`. De bouw heeft daarom een gedeeld run-id op de delen nodig, of een vergelijking van de geldigheid. Die vergelijking ziet twee versies op één dag niet, want `gold` bevat alleen datums.

**De toetsen**

- De zoektest leest de catalogusdatabase met SQL. Dode rijen, het transactielog en back-ups van PostgreSQL zijn niet doorzocht.
- Het verzuimnummer en de schaal zijn geen soort in de zoektest. Alleen een offline test op de kolommen bewaakt dat ze niet in `gold` staan.
- De rotatietoets vergelijkt de sleutels van personen en contracten. De sleutels van verzuim zijn niet apart vergeleken.
- De ODS bevat alleen actuele rijen. Wijkt de BSN van een oude verzuimversie af van die van de persoon, dan is de oude BSN niet uit de gesplitste tabellen terug te halen.
- [De grenzen van de zoektest van #380](2026-12-24-pseudonimisering-openbao.md#grenzen-van-de-zoektest) gelden verder ook hier, behalve die over oude snapshots. Deze zoektest leest alle bestanden in de map van een catalogus.

**Schaal**

- De set heeft 200 medewerkers. Laadtijd, opslag en het koppelbare deel kunnen bij een echte instelling anders zijn.

## Bestanden

| Wat | Waar |
|---|---|
| Startpunt met alle fasen | `spikes/openbao-pseudonimisering/runner/split.py` |
| Toewijzing van kolommen, sleutels, splitsing en terugkoppeling | `spikes/openbao-pseudonimisering/runner/ps_split.py` |
| Catalogi, rollen en mappen | `spikes/openbao-pseudonimisering/runner/ps_split_storage.py` |
| Bouwen, laadtijd en rotatie | `spikes/openbao-pseudonimisering/runner/ps_split_load.py` |
| Berichten in de vorm van Debezium, en Silver van de CDC-route | `spikes/openbao-pseudonimisering/runner/ps_split_cdc.py` |
| Zoektest per catalogus, ODS gelijk, versies gelijk en het koppelbare deel | `spikes/openbao-pseudonimisering/runner/ps_split_checks.py` |
| Pogingen van de analist | `spikes/openbao-pseudonimisering/runner/ps_split_analyst.py` |
| Diensten en netwerken | `spikes/openbao-pseudonimisering/compose.yml` |
| Tests | `tests/spikes/test_pseudonimisering_splitsing.py` |

De secrets staan in `~/.config/platform/openbao-spike.secrets`, met mode 600.
Naast de sleutels van #380 zijn dat `OPENBAO_SPIKE_SPLIT_WRITER_PASSWORD`, `OPENBAO_SPIKE_SPLIT_READER_PASSWORD` en `OPENBAO_SPIKE_SPLIT_ANALYST_PASSWORD`.
Elke run maakt ze opnieuw.

## Reproduceren

1. Draai `just spike-pseudo-split-run`.
2. Lees de regels `RESULT`. Alle aantallen en tijden in de paragrafen over het bewijs en de rest komen daaruit, behalve waar een andere herkomst staat. Het opzettelijke lek zit niet in het recept.
3. Controleer dat het recept eindigt met exitcode 0.
4. Draai `just spike-openbao-down` om de containers, de volumes, de logs en het secretsbestand te verwijderen.

Elke run begint met lege volumes.
