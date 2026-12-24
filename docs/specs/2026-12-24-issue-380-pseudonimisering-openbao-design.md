# Ontwerp: spike pseudonimisering van HR-gegevens met een sleutel in OpenBao (#380)

Issue: #380.
Basis: `origin/main` op `bc352330`.

"Code" verwijst naar een bestand in deze repo, "docs" naar een link en "gemeten" naar een controle op 2026-12-24.
"Niet geverifieerd" markeert een aanname die de spike zelf moet toetsen.
"Eigen keuze" markeert een besluit van de schrijver van deze spec dat de maintainer niet apart heeft genomen.

## 1. Doel

De HHs noemt pseudonimisering van BSN-, salaris- en verzuimgegevens in O, T en A "zeker wenselijk", samen met sleutelbeheer door de klant.
In deze repo is dat niet gebouwd en niet getest.
De spike toetst met synthetische gegevens of een HMAC uit OpenBao hiervoor werkt, wat er in de keten door breekt en hoe lang het duurt.

De uitkomst is een verslag in `docs/research/` met een advies: bouwen, aanpassen of niet doen.
De spike slaagt ook als het advies "niet doen" is.
De spike mislukt als het advies niet op een meting rust.

## 2. Scope

Doelen:

- Een los Compose-project met een eigen HR-bron, waarin BSN, salaris en verzuim voorkomen.
- Pseudonimisering in de batchroute, in de dlt-stap vóór Bronze.
- Een kleine keten door Bronze, Silver, Gold, de ODS en een data-API, met de bestaande functies uit `projects/hr`.
- Een zoektest die alle opslagplekken doorzoekt op bronwaarden, en die bewijst dat hij een lek kan vinden.
- Een OpenBao die ontsloten wordt met een sleutel in een tweede OpenBao, die de klant voorstelt.
- Metingen van de laadtijd en van de snelheid waarmee iemand met HMAC-recht pseudoniemen kan terugzoeken.

Niet-doelen:

- Geen keuze voor het definitieve moment van pseudonimiseren (§8).
- Geen CDC-route. Het verslag beschrijft het gat in Kafka (§3.2).
- Geen wijziging aan `projects/`, `src/`, `deploy/docker/` of de Beelink-stack.
- Geen echte gegevens en geen resources op OVHcloud.
- Geen test met een HSM of met de KMS van OVHcloud, en geen import van een eigen HMAC-sleutel van de klant. Het verslag noemt deze punten als niet getest.
- Geen Dagster, Zitadel of lineage in de spike.
- Geen inrichting voor productie, zoals TLS, hoge beschikbaarheid of back-up van OpenBao.

## 3. Feiten vooraf

### 3.1 De huidige keten

- De demo laadt geen BSN, salaris of schaal (code, `docs/reference/hr-model.md:435`). De bron heeft alleen `organisation_unit`, `employee` en `contract` (code, `projects/hr/src/seed/source.py:17`), dus ook geen verzuim.
- De batchroute leest met `SELECT *` (code, `projects/hr/src/etl/ingest.py:104`). Een nieuwe bronkolom komt dus vanzelf in Bronze.
- `make_resource` accepteert alleen de drie bestaande tabellen (code, `projects/hr/src/etl/ingest.py:79` en `:123`) en geeft rij voor rij door (code, `:133`). De spike heeft voor verzuim en voor batches een eigen dlt-resource nodig.
- Silver bewaart van een afgekeurde rij alle Bronze-kolommen (code, `projects/hr/src/etl/silver.py:161`). Een leesbare waarde in Bronze staat dus ook in de quarantaine.
- De demo leidt `personId` met `uuid5` en een vaste namespace af van het personeelsnummer (code, `projects/hr/src/api/mapping.py:58` en `projects/hr/src/etl/silver.py:194`). Wie de namespace kent, kan alle personeelsnummers proberen en de `personId` terugzoeken.
- Het contractnummer bevat het personeelsnummer, zoals `100042-1` (code, `projects/hr/src/seed/generate.py:13`).
- Gold gebruikt het contractnummer als laatste sorteersleutel bij de keuze van de hoofdafdeling (code, `projects/hr/src/etl/gold.py:243`). Een HMAC over het hele contractnummer kan die keuze veranderen.
- Silver toetst of de persoon van een contract bestaat, met de regel `person_unknown` (code, `projects/hr/src/etl/silver.py`, `EMPLOYMENT_REFERENCE_RULES`). Een pseudoniem moet dus in alle tabellen gelijk zijn.

### 3.2 De CDC-route

De CDC-route schrijft wijzigingen naar Bronze nadat ze uit Kafka zijn gelezen (code, `projects/hr/src/etl/cdc.py:315-325`).
Een stap in dlt laat de waarden in de Kafka-topics dus leesbaar.

### 3.3 OpenBao

| Onderdeel | Versie | Bron |
|---|---|---|
| OpenBao | 2.7.4 | gemeten, `gh api` op de laatste release en het label van de image |
| Image | `dhi.io/openbao:2.7.4@sha256:f2dc643f7f80a7583f5ccf48680c4b70e5d6b79c483ac6ec91f1282939e421d5` | gemeten met `skopeo` |
| dlt | 1.33.0 | code, `uv.lock` |
| DuckDB | 2.0.0 | code, `uv.lock` |
| httpx | 0.28.1 | code, `uv.lock` |

- De transit-engine berekent een HMAC op de server met `POST /transit/hmac/:name`. Een aanroep kan een lijst waarden bevatten en geeft de uitkomsten in dezelfde volgorde terug (docs, [transit-API](https://openbao.org/docs/api/secret/transit/)).
- Een fout in één waarde staat in het veld `error` van dat ene resultaat (docs, zelfde pagina). De client moet dus elk resultaat controleren.
- Transit kent een sleuteltype `hmac` (docs, zelfde pagina).
- Een sleutel is standaard niet te exporteren en niet leesbaar te back-uppen. Beide instellingen zijn na het aanzetten niet meer uit te zetten (docs, zelfde pagina). Een beheerder van OpenBao kan ze mogelijk later nog aanzetten. Dat is niet geverifieerd.
- De uitvoer begint met `vault:v<versie>:`. Zonder `key_version` gebruikt OpenBao de nieuwste sleutelversie (docs, zelfde pagina). Na rotatie krijgt dezelfde BSN dan een ander pseudoniem.
- Met `seal "transit"` ontsluit een tweede OpenBao de eerste. Het token daarvoor heeft alleen `update` nodig op `encrypt` en `decrypt` van één sleutel, en is het best een los, periodiek token (docs, [transit seal](https://openbao.org/docs/configuration/seal/transit/)).

### 3.4 Wat een HMAC niet oplost

De pipeline kan de sleutel niet lezen, maar mag wel HMAC's laten berekenen.
Een BSN heeft negen cijfers, en de elfproef laat daarvan ongeveer 91 miljoen over.
Wie het HMAC-recht heeft en de pseudoniemen kan lezen, kan alle BSN's proberen en ze zo terugzoeken.
Een personeelsnummer van zes cijfers is nog sneller terug te vinden.
De sleutel geheim houden is dus niet genoeg, want ook het recht om HMAC's te berekenen moet beperkt zijn.

Gepseudonimiseerde gegevens blijven persoonsgegevens onder de AVG.
Afdeling, fte en startdatum blijven leesbaar, en een combinatie daarvan kan één persoon aanwijzen.
Het verslag noemt beide punten, en de spike meet het tweede (§7).

## 4. Aanpakken

### 4.1 Wat onherkenbaar wordt

| Aanpak | Voordeel | Nadeel |
|---|---|---|
| A. Alleen BSN, salaris en verzuim | Kleinste spike, letterlijk het issue | De verzuimduur blijft te herleiden tot een naam |
| B. A, plus personeelsnummer en namen | Verzuim en salaris hangen niet meer direct aan een persoon, en koppelingen blijven werken | Meer kolommen, ook `leidinggevende_id` en `contract_id` |
| C. A, maar verzuim weglaten | Geen gezondheidsgegevens in O, T en A | Verzuimrapportage is daar niet te testen |

De maintainer koos aanpak B op 2026-12-24.

### 4.2 Overige keuzes van de maintainer

De maintainer nam op 2026-12-24 ook deze voorstellen over:

- een eigen Compose-project dat functies uit `projects/hr` importeert, in plaats van een kleine nagebouwde keten of een uitbreiding van de demo;
- een fictief salaris binnen de schaal en verschoven verzuimdatums, in plaats van klassen, versleuteling of weglaten;
- alleen de batchroute;
- een tweede OpenBao als kluis van de klant, in plaats van een gesimuleerde HSM of de KMS van OVHcloud.

Het moment van pseudonimiseren heeft de maintainer uitdrukkelijk opengelaten (§8).

## 5. Behandeling per kolom

### 5.1 Regels

Elke bronkolom krijgt één behandeling in een vaste tabel in de code.
Een kolom zonder behandeling stopt de laadbeurt, zodat een nieuwe bronkolom niet ongemerkt leesbaar in Bronze komt.

| Tabel | Kolom | Behandeling |
|---|---|---|
| `employee` | `employee_id` | HMAC, domein `persnr` |
| `employee` | `bsn` (nieuw) | HMAC, domein `bsn` |
| `employee` | `voornaam`, `tussenvoegsel`, `achternaam` | Fictieve naam |
| `employee` | `status`, `mutatiedatum` | Ongewijzigd |
| `organisation_unit` | `leidinggevende_id` | HMAC, domein `persnr` |
| `organisation_unit` | overige kolommen | Ongewijzigd |
| `contract` | `contract_id` | HMAC van het deel vóór het streepje, domein `persnr`, met het volgnummer erachter |
| `contract` | `employee_id` | HMAC, domein `persnr` |
| `contract` | `salaris` (nieuw) | Fictief bedrag binnen de schaal |
| `contract` | `schaal` (nieuw) en overige kolommen | Ongewijzigd |
| `verzuim` (nieuw) | `verzuim_id` | HMAC, domein `verzuim` |
| `verzuim` | `bsn` | HMAC, domein `bsn` |
| `verzuim` | `startdatum`, `einddatum`, `mutatiedatum` | Verschoven per persoon |
| `verzuim` | `reden` | Weggelaten |

De tabel `verzuim` verwijst alleen met een BSN naar de persoon.
Daarmee toetst de spike of een koppeling op het pseudoniem van de BSN werkt.

### 5.2 HMAC

- Vóór de HMAC gaan spaties aan het begin en eind weg, en krijgt een BSN voorloopnullen tot negen cijfers. Zonder die stap geven `012345678` en `12345678` twee pseudoniemen voor dezelfde persoon.
- Een lege waarde blijft leeg, zodat de regels in Silver op ontbrekende waarden blijven werken.
- De invoer is `<domein>:<waarde>`, zodat gelijke waarden in twee domeinen verschillende pseudoniemen krijgen.
- Het pseudoniem is het domein met de eerste 128 bits van de HMAC-SHA256 in hexadecimalen, zoals `bsn_3f…`. *(eigen keuze)*
- De pipeline vraagt altijd een vaste sleutelversie. Een nieuwe versie vraagt een volledige herlaadbeurt. *(eigen keuze)*
- Elke omgeving krijgt in een echte inrichting een eigen sleutel, zodat O en T niet aan elkaar te koppelen zijn. De spike bouwt één omgeving en legt dit punt vast in het advies. *(eigen keuze)*

### 5.3 Namen, salaris en verzuim

Deze waarden zijn afgeleid van een HMAC, dus een volgende laadbeurt geeft hetzelfde resultaat.
Elke afleiding heeft een eigen domein: `naam`, `salaris` en `verschuiving`.
De uitvoer van die HMAC's wordt nergens opgeslagen of gelogd.
Een verschuiving die uit het opgeslagen BSN-pseudoniem volgt, is namelijk door elke lezer van de tabel terug te rekenen.

- **Namen** komen uit een vaste lijst die geen naam uit de bron bevat. De keuze hangt af van het personeelsnummer en de opgeschoonde bronnaam, zodat een naamswijziging in de bron zichtbaar blijft als een andere fictieve naam.
- **Salaris** wordt een bedrag in hele euro's tussen het minimum en maximum van de schaal. De keuze hangt af van het contractnummer en het bronbedrag, zodat een salariswijziging zichtbaar blijft. De schaal blijft leesbaar en geeft dus een grove indicatie van het salaris.
- **Verzuim** schuift per persoon een vast aantal hele weken op, 4 tot 26 weken naar voren of naar achteren. Duur, weekdag en volgorde per persoon blijven kloppen. Seizoenspatronen en de ligging binnen het contract kloppen niet meer.

`mutatiedatum` van verzuim schuift mee, omdat die datum anders de echte ziekmelding verraadt.
De incrementele cursor van dlt moet wel op de oorspronkelijke datum blijven werken, anders slaat een volgende laadbeurt rijen over of laadt hij ze dubbel.
dlt voert de cursor standaard uit ná een bewerking met `add_map`, en `insert_at` bepaalt de volgorde (docs, [cursor](https://dlthub.com/docs/general-usage/incremental/cursor)).
De spike zet de bewerking daarom achter de cursor. Of dat werkt, is niet geverifieerd.
Lukt het niet, dan houdt de spike de cursor buiten de geladen rij bij en noemt het verslag dat als kosten.
De toestand van dlt bevat in beide gevallen de nieuwste echte `mutatiedatum`, en mogelijk ook hashes van bronrijen. De spike legt vast wat er precies in staat.
Uitkomst: met de standaardinstelling van dlt stond er een hash zonder sleutel in die een echt personeelsnummer teruggaf, en met `range_start="open"` bevat de toestand geen hash meer.
Die ene datum per tabel is een aanvaarde rest en telt niet als leesbare bronwaarde in §10.

### 5.4 Synthetische bron

- De bron start met `seed.generate.generate` en `seed.source.load`, waarna de spike de kolommen en de tabel uit §5.1 toevoegt.
- Elke BSN zakt voor de elfproef, zodat geen enkel nummer van een echt persoon kan zijn.
- Elk bronsalaris eindigt op 37 cent. Een fictief salaris heeft geen centen, zodat de zoektest beide uit elkaar houdt.
- Elke voornaam, achternaam en verzuimreden wordt vervangen door een verzonnen, uniek woord dat nergens anders in de bron, de namenlijst of de code voorkomt. Echte namen zoals `Bas` en `Post` geven valse treffers in de zoektest. Een deel van de namen houdt spaties of hoofdletters, zoals in de demo.
- Een deel van de verzuimrijen heeft een BSN met spaties of zonder voorloopnul.
- De bron bevat afgekeurde rijen, want `generate` levert er geen: de drie contracten uit `seed.bad_rows.BAD_CONTRACTS` met een ingevuld salaris en een schaal, een medewerker met een onbekende status, en een verzuimrij met een einddatum vóór de startdatum. De spike voegt deze rijen zelf toe en roept `seed.source.inject_bad` niet aan, omdat die functie de contractnummers logt (code, `projects/hr/src/seed/source.py:153`).
- De schalen zijn verzonnen en verwijzen niet naar een cao.

## 6. Opzet

De spike staat in `spikes/openbao-pseudonimisering/`, met Compose-project `srdp-openbao-spike`.
Op die plek controleert `tests/deploy/test_pinning.py` elke image op een digest.
Het project publiceert geen poorten.

```text
klantkluis (OpenBao) --ontsluit--> kluis (OpenBao, transit)
                                      ^
                                      | HMAC in batches
hr-source (Postgres) -> runner: dlt --+--> Bronze -> Silver -> Gold -> ODS -> data-API
```

| Dienst | Inrichting |
|---|---|
| `hr-source` | Postgres met de synthetische bron |
| `lake-db` | Postgres met de DuckLake-catalogus en de ODS, elk in een eigen database |
| `klantkluis` | OpenBao met eigen opslag en één transit-sleutel voor het ontsluiten |
| `kluis` | OpenBao met `seal "transit"` naar `klantkluis`, de sleutel `hr-pseudoniem` van type `hmac` en een auditlog |
| `runner` | Python met `projects/hr/src` alleen-lezen op het `PYTHONPATH`, naar het voorbeeld van `spikes/flink-iceberg/compose.yml` |

### 6.1 Rechten in OpenBao

- De pipeline krijgt een token met alleen `update` op `transit/hmac/hr-pseudoniem`.
- `kluis` krijgt een los, periodiek token van `klantkluis` met `update` op `encrypt` en `decrypt` van de ontsluitsleutel. Het token heeft daarnaast het standaardbeleid `default` van OpenBao (gemeten). Dat beleid geeft het recht `auth/token/renew-self`, waarmee een token zichzelf kan vernieuwen (docs, [broncode van OpenBao 2.7.4](https://github.com/openbao/openbao/blob/v2.7.4/internal/vault/policy/policy_store.go)).
- Het beheertoken van elke kluis dient alleen voor de inrichting en voor de testen in §7.

### 6.2 De keten

De runner laadt twee keer, elk in een eigen catalogus en een eigen ODS-database:

1. `bron` laadt zonder bewerking en staat voor productie.
2. `pseudo` laadt met de behandeling uit §5 en staat voor O, T of A.

Elke laadbeurt krijgt ook een eigen pipelinenaam en een eigen werkmap voor dlt, omdat de cursor daarin staat en `make_pipeline` één vaste naam gebruikt (code, `projects/hr/src/etl/ingest.py:147`).
Vóór elke gemeten volledige laadbeurt zijn de catalogus, de ODS en de werkmap leeg.

Beide laadbeurten gebruiken `ducklake_destination`, `clean_persons`, `clean_organisations`, `clean_employments`, `build_organisations`, `build_contracts`, `build_employees` en `project` uit `projects/hr`.
Die functies laten nieuwe kolommen weg, omdat ze vaste kolommen kiezen.
De spike voegt BSN, schaal, salaris en verzuim daarom zelf toe aan Silver, Gold en de ODS.
Zonder die stap zou een test op Gold altijd slagen, ook zonder pseudonimisering.

De Silver-stap van de spike schoont een BSN in beide laadbeurten op dezelfde manier op als §5.2: spaties weg en voorloopnullen erbij.
Zo koppelt ook `bron` de vervuilde BSN's, en is de vergelijking in §7 eerlijk.
Op een pseudoniem heeft die stap geen effect.
Silver keurt een verzuimrij af bij een onbekende BSN of bij een einddatum vóór de startdatum.

De data-API is een kleine FastAPI-app in de spike.
Die leest de ODS met `OdsReader` en geeft personen en verzuim terug, met de extra velden.
De app heeft geen login, omdat ze alleen binnen het Compose-netwerk bereikbaar is.

### 6.3 Gedrag bij fouten

- Is OpenBao verzegeld of onbereikbaar, of bevat een resultaat een fout, dan stopt de laadbeurt voordat er een rij in Bronze staat.
- Een foutmelding noemt de tabel, de kolom en het aantal waarden, en nooit de waarde zelf.

## 7. Bewijs per criterium

| Criterium uit #380 | Bewijs |
|---|---|
| Niet leesbaar in Bronze, Silver, Gold, de ODS en de API | Zoektest na laadbeurt `pseudo` |
| Zelfde BSN, zelfde pseudoniem | Verzuim koppelt via het BSN-pseudoniem aan evenveel personen als in `bron` en als de generator heeft aangemaakt, ook voor BSN's met spaties of zonder voorloopnul, en ook na een tweede laadbeurt |
| Behandeling van salaris en verzuim | §5.3, met het verschil in gemiddeld salaris per schaal en de gelijke verzuimduur per persoon |
| HMAC in OpenBao, sleutel niet uit te lezen | Het pipelinetoken krijgt een HMAC, en krijgt een weigering op `export`, `backup`, het lezen en het wijzigen van de sleutel. De auditlog toont de HMAC-aanroepen |
| Doorlooptijd | Mediaan van drie volledige laadbeurten, voor `bron` en `pseudo`, per laag |
| BYOK | De testen hieronder |
| Verslag met advies | `docs/research/2026-12-24-pseudonimisering-openbao.md` |

**Zoektest.**
De test zoekt elke BSN, elk personeelsnummer, elke voornaam en achternaam, elk bronsalaris en elke verzuimreden uit de bron.
Een treffer is per soort waarde vastgelegd:

| Waarde | Treffer |
|---|---|
| Voornaam, achternaam, reden | Het woord komt ergens in de tekst voor, ongeacht hoofdletters |
| BSN, met en zonder voorloopnul, en personeelsnummer | Er staat geen cijfer direct naast het getal, en het is geen deel van een decimaal getal: geen punt met aan de andere kant nog een cijfer. `100042-1`, `100042.` aan het eind van een zin en `100042,100043` zijn dus treffers, en de microseconden in `12:00:01.100042` niet |
| Salaris | Het bedrag met 37 cent, met een punt of een komma |
| Verzuimdatums | Per verzuimrij is de start- of einddatum gelijk aan die van de bronrij. De test koppelt de rijen met het pseudoniem uit OpenBao |

Vóór het zoeken haalt de test volledige pseudoniemen en de hashes `hmac-sha256:<hex>` van de auditlog uit de tekst, omdat daar toevallig een personeelsnummer in kan staan.
Het tussenvoegsel zoekt hij niet, omdat `de` en `van` overal voorkomen. Een offline test toetst dat het vervangen wordt.

De test doorzoekt deze plekken:

| Plek | Bijzonderheid |
|---|---|
| Bronze, Silver, Gold en de ODS | Elke kolom van elke tabel |
| De quarantaine per tabel | De afgekeurde rijen uit §5.4 |
| De antwoorden van de API | Alle pagina's |
| De catalogus van DuckLake | Ook de kolomstatistieken |
| De werkmap van dlt | Achtergebleven bestanden zijn Parquet en worden eerst gelezen als tabel |
| De toestand van dlt | Staat gecomprimeerd in Bronze en wordt eerst uitgepakt |
| De logs van de runner en OpenBao | Ook de auditlog |

Dezelfde zoektest moet na laadbeurt `bron` op elke plek wél waarden vinden.
Twee plekken horen ook dan leeg te zijn: de toestand van dlt, op de cursordatum na, en de logs.
Daar plant de test zelf een bronwaarde in een kopie en controleert hij dat de zoektest die vindt.
Vindt de test op een plek niets terwijl dat wel moet, dan is de test zelf stuk en telt de uitslag niet.

**Vergelijking met de bron.**
`pseudo` geeft per laag evenveel rijen als `bron`, evenveel afgekeurde rijen per regel, en dezelfde fte en aantallen personen per hoofdafdeling.
Elk verschil komt met oorzaak in het verslag.

**BYOK.**
De spike legt vast wat er gebeurt in deze gevallen:

1. `kluis` herstart terwijl `klantkluis` bereikbaar is, en ontsluit zichzelf.
2. `kluis` herstart terwijl `klantkluis` uit staat, en de laadbeurt stopt volgens §6.3.
3. De klant trekt het token in terwijl `kluis` draait. De spike meet of HMAC's blijven werken, want de sleutel zit dan mogelijk nog in het geheugen. Daarna herstart `kluis`, en de spike meet of die verzegeld blijft.
4. Het beheertoken van `kluis` probeert de sleutel alsnog exporteerbaar te maken. De spike legt vast of dat lukt.

Intrekken telt als aantoonbaar als `kluis` na de herstart in geval 3 verzegeld blijft. *(eigen keuze na spec-review, r1-f8)*
Werken HMAC's tot die herstart door, dan noemt het verslag dat als beperking, met de eis dat de klant ook een herstart kan afdwingen.
Geval 4 bepaalt of het verslag mag schrijven dat de sleutel de kluis nooit verlaat.

**Metingen.**

- Het aantal HMAC's per seconde, bij batches van 100, 1.000 en 5.000 waarden, over 100.000 waarden.
- De geschatte tijd om alle geldige BSN's en alle personeelsnummers van zes cijfers te proberen, berekend uit die snelheid.
- Het deel van de medewerkers dat uniek is op afdeling, fte en startdatum.
- Het deel van de medewerkers dat leiding geeft aan een afdeling. De naam van de afdeling blijft leesbaar, dus wie weet wie de leiding heeft, kent ook het pseudoniem van die persoon.

De HR-bron heeft 200 medewerkers (code, `projects/hr/src/seed/generate.py:17`).
De laadtijd zegt daarom weinig over een echte instelling, en het verslag rekent met de snelheid per HMAC.

**Testen in de repo.**
`tests/spikes/test_openbao_pseudonimisering.py` toetst offline de behandeling per kolom, de weigering van een onbekende kolom, het foutgedrag, de zoektest op een nagemaakt lek en de vorm van het Compose-bestand.
De criteria die een draaiende OpenBao vragen, toetst `just spike-openbao-run`.
Dat recept stopt met een foutcode als een test uit deze paragraaf faalt.

## 8. Open: het moment van pseudonimiseren

De spike pseudonimiseert in de dlt-stap vóór Bronze, omdat #380 daarom vraagt en omdat de quarantaine anders bronwaarden bevat (§3.1).
Dat is een werkhypothese voor deze spike.
De maintainer wil het juiste moment later in een eigen spike uitzoeken. Dat is #421.
Het advies van deze spike legt het moment daarom niet vast.

Deze momenten komen in aanmerking:

| Moment | Wat het verslag van deze spike erover aanlevert |
|---|---|
| In of bij de bron, vóór de extractie | Niets, valt buiten deze spike |
| In Kafka Connect, voor de CDC-route | Een beschrijving van het gat in de topics (§3.2) |
| In dlt, vóór Bronze | Alle metingen van deze spike |
| Tussen Bronze en Silver, met beperkte toegang tot Bronze | De plekken waar bronwaarden staan na laadbeurt `bron` |
| Bij de kopie van P naar O, T en A | De laadtijd per laag |
| Bij het lezen, via de bemiddelde route | Niets. ADR 0008 houdt maskeren als open vraag, en ADR 0009 meldt dat DuckDB, DuckLake en de opslag er geen eigen middel voor hebben |

De spike legt drie nadelen van het vroege moment vast, als invoer voor het vervolg:

- De pipeline van O, T en A leest zelf uit de echte bron en heeft de leesbare waarden dus in het geheugen.
- Kwaliteitsfouten in namen, zoals hoofdletters en spaties, zijn in O, T en A niet meer te testen.
- Na rotatie van de sleutel is een volledige herlaadbeurt nodig, omdat Bronze alleen toevoegt (code, `docs/reference/hr-model.md:441`).

## 9. Recepten, secrets en opruimen

- `just spike-openbao-run` start vanuit lege volumes, richt beide kluizen in, laadt twee keer, draait de testen uit §7 en logt per uitkomst een regel `RESULT`.
- `just spike-openbao-down` verwijdert de containers, de volumes en het geheimbestand.
- De secrets staan in `~/.config/platform/openbao-spike.secrets`, met modus 600. Dat geldt ook voor de tokens en de ontsluitsleutel die OpenBao bij de inrichting teruggeeft.
- Geen token of sleutel komt in een log, ook niet in een regel `RESULT`.

## 10. Oplevering

- De code in `spikes/openbao-pseudonimisering/`, de recepten en de testen.
- Het verslag met versies, wat werkt, wat een omweg vraagt, wat faalt en het advies.
- Een nieuwe rij over pseudonimisering in `docs/reference/keuzes-nu-en-later.md`, met een link naar het verslag.
- De nieuwe bestanden in `DEMO-CHANGES.md`.
- Een comment met de uitkomsten uit §8 op #421, over het moment van pseudonimiseren.

Het advies volgt deze regel *(eigen keuze)*:

- **Bouwen** als alle testen uit §7 slagen en de klant de toegang aantoonbaar kan intrekken.
- **Aanpassen** als de zoektest slaagt, maar BYOK, de koppelingen of de laadtijd een omweg vragen. Het verslag noemt die omweg.
- **Niet doen** als de zoektest uit §7 bronwaarden vindt, of als koppelingen breken zonder oplossing.

## 11. Risico's

| Risico | Aanpak |
|---|---|
| De spike groeit uit tot een inrichting | Geen Dagster, login of TLS, en stoppen bij het advies |
| De zoektest mist een plek | De verplichte vondst in laadbeurt `bron`, of van een geplante waarde, per plek |
| Waarden gaan zonder TLS van de runner naar OpenBao | Alleen binnen het eigen Compose-netwerk en met synthetische gegevens. Het verslag noemt TLS als eis voor een echte inrichting |
| De tweede OpenBao draait op dezelfde machine als de eerste | Het verslag zegt dat de spike de werking toetst, en niet de scheiding tussen klant en leverancier |

## 12. Keuzes voor de bouwer

- De indeling van de runner in bestanden, en de grootte van een batch op basis van de meting.
- De manier waarop dlt een batch rijen bewerkt, binnen §5.3 en §6.3.
- De inhoud van de namenlijst en de verzonnen schalen.
- De opslagvorm van beide kluizen, zolang `klantkluis` een herstart overleeft.
