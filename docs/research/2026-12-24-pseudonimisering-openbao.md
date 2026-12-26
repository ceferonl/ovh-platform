# OpenBao pseudonimiseert HR-gegevens zonder dat koppelingen breken, en de klant sluit de kluis pas met een herstart

Het advies is bouwen, met de voorwaarden aan het einde van deze notitie.
Het advies geldt voor de techniek, namelijk een HMAC uit OpenBao met een kluis die opengaat met een sleutel van de klant.
Het advies gaat niet over het gebruik van deze kolombehandeling in productie.
Geen enkele omgeving heeft de techniek vandaag nodig, want O, T en A draaien volgens [#421](https://github.com/ceferonl/polder/issues/421) op simulatiedata en krijgen geen gegevens uit productie.

In een keten met synthetische HR-gegevens stond na de bewerking geen BSN, personeelsnummer, naam, salarisbedrag of verzuimreden meer leesbaar op de doorzochte plekken.
De toestand van dlt in Bronze bevat wel de nieuwste echte wijzigingsdatum per tabel, en daarmee waren de verzuimdatums van één persoon terug te rekenen.
Dezelfde BSN kreeg steeds hetzelfde pseudoniem, dus verzuim bleef aan de juiste persoon gekoppeld.
De pipeline laat de pseudoniemen berekenen in OpenBao en kan de sleutel zelf niet lezen of wijzigen.
Een klant kan met een eigen sleutel bepalen of OpenBao na een herstart nog opengaat.
Trekt de klant die toegang in, dan werkt OpenBao door tot de volgende herstart.
De beheerder van OpenBao kan de sleutel alsnog exporteerbaar maken, dus deze opzet garandeert niet dat de sleutel de kluis nooit verlaat.
De gegevens blijven na de bewerking persoonsgegevens.

Deze notitie hoort bij #380 en bij de rij "Pseudonimisering" in [keuzes nu en later](../reference/keuzes-nu-en-later.md).
De vraag en de acceptatiecriteria van de spike staan in [issue #380](https://github.com/ceferonl/polder/issues/380).
De uitkomsten komen uit twee runs van `just spike-openbao-run` op 24 december 2026.
Beide runs eindigden met exitcode 0 en gaven 118 regels `RESULT`, namelijk 100 keer `ok`, 18 keer `measured` en geen enkele keer `fails`.
De regels van de runs verschillen alleen in de laadtijden, de snelheid van de HMAC's en het verschil in gemiddeld salaris.
De logs tonen nog een verschil, namelijk in de manier waarop de kluis na een storing terugkwam.
Uitkomsten die niet uit deze regels komen, heten hieronder een losse controle, een telling of een eerdere run.

Een derde run volgde na de merge met `main`, omdat #382 de toegang tot DuckLake had veranderd.
Die run draaide op commit `9b84bf81` en gaf weer 100 keer `ok`, 18 keer `measured` en geen enkele keer `fails`.
De tabellen hieronder tonen de eerste twee runs.
De derde run was trager, met een mediaan van 3,4 seconden voor `bron` en 3,1 seconden voor `pseudo`, en 25.465 HMAC's per seconde bij 100 waarden per aanroep.
Tijdens de derde run draaide op dezelfde machine ook een typecontrole van de hele repo.

## Begrippen

| Begrip | Betekenis in deze notitie |
|---|---|
| Pseudoniem | Een vaste vervanger van een waarde, zoals `bsn_` met 32 tekens in plaats van een BSN |
| HMAC | Een berekening die van een waarde en een geheime sleutel altijd dezelfde uitkomst maakt. Zonder de sleutel is de uitkomst niet na te rekenen |
| OpenBao | Een open-source kluis voor sleutels en wachtwoorden. Het onderdeel `transit` rekent met een sleutel zonder die aan de aanroeper te geven |
| Verzegeld | De toestand waarin OpenBao zijn eigen opslag niet kan lezen en geen aanroepen verwerkt |
| BYOK | Bring your own key. In deze spike beheert de klant de sleutel waarmee de kluis opengaat |
| O, T en A | De ontwikkel-, test- en acceptatieomgeving |
| Bronze, Silver, Gold en ODS | De lagen van het platform: ruwe rijen, opgeschoonde rijen, rijen voor gebruik, en een PostgreSQL-kopie van Gold voor de API |
| Quarantaine | De tabellen met rijen die Silver heeft afgekeurd |
| dlt | De Python-bibliotheek die de bron leest en naar Bronze schrijft |

## Uitkomst per criterium van #380

| Criterium | Uitkomst |
|---|---|
| BSN, salaris en verzuim zijn niet leesbaar in Bronze, Silver, Gold, de ODS en de data-API | Gehaald. De zoektest vond niets, en dezelfde test vond in de onbewerkte laadbeurt wel waarden op al die plekken. Eén rest is aanvaard: de toestand van dlt in Bronze bevat de nieuwste echte wijzigingsdatum, zie [wat dlt onthoudt](#wat-dlt-onthoudt) |
| Dezelfde BSN krijgt steeds hetzelfde pseudoniem | Gehaald over drie volledige laadbeurten en een laadbeurt met wijzigingen. Alle 121 geldige verzuimrijen koppelen aan 68 personen, net als in de bron |
| De behandeling van salaris en verzuim ligt vast | Gehaald. Een salaris wordt een fictief bedrag binnen de schaal, en verzuim schuift per persoon een vast aantal weken |
| OpenBao berekent de HMAC en de pipeline kan de sleutel niet uitlezen | Gehaald. Het token van de pipeline krijgt HTTP 200 op de HMAC. Het krijgt HTTP 403 op vijf andere acties, namelijk de sleutel exporteren, een back-up maken, de sleutelgegevens lezen, de instellingen wijzigen en de sleutel roteren |
| De doorlooptijd van een volledige laadbeurt | Een mediaan tussen 2,0 en 2,6 seconden voor 200 medewerkers, met en zonder pseudonimisering |
| Verzegelen met een klantsleutel | Werkt met OpenBao 2.7.4 onder rootless Podman. Intrekken werkt pas na een herstart van de kluis |
| Verslag met een advies | Deze notitie, met het advies "bouwen, met voorwaarden" |

## Versies en omgeving

| Onderdeel | Versie of waarde | Digest |
|---|---|---|
| Kluizen | OpenBao v2.7.4 (`dhi.io/openbao`) | `sha256:f2dc643f7f80a7583f5ccf48680c4b70e5d6b79c483ac6ec91f1282939e421d5` |
| Bron, catalogus en ODS | PostgreSQL 18.6 (`postgres:18-alpine`) | `sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873` |
| Runner | Python 3.13.11 (`ghcr.io/astral-sh/uv:0.9-python3.13-bookworm-slim`) | `sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca` |
| Bibliotheken | dlt 1.33.0, DuckDB 2.0.0 met de extensie `ducklake`, httpx 0.28.1 en Polars 2.1.0 | niet van toepassing |
| Runtime | rootless Podman 5.8.4 met Docker Compose v5.8.1 | niet van toepassing |
| Machine | de Beelink, met een AMD Ryzen AI Max+ 395, 32 threads en 124 GiB geheugen, Fedora 44 en kernel 7.3.9 | niet van toepassing |
| Runs | op commit `65c743c7`, om 21:29 UTC in 221 seconden en om 21:33 UTC in 236 seconden, elk vanuit lege volumes | niet van toepassing |

Op dezelfde machine draaiden tijdens de runs ook andere containers en testen.

## Opzet

De spike is een los Compose-project `srdp-openbao-spike` in `spikes/openbao-pseudonimisering/`.
Het project publiceert geen poorten en raakt de demo-stack niet.

```text
klantkluis (OpenBao) --ontsluit--> kluis (OpenBao met de HMAC-sleutel)
                                      ^
                                      | HMAC's in batches
hr-source (PostgreSQL) -> dlt --------+--> Bronze -> Silver -> Gold -> ODS -> data-API
```

`klantkluis` stelt de kluis van de klant voor.
`kluis` bevat de sleutel `hr-pseudoniem` van het type `hmac`, die OpenBao zelf heeft gemaakt.
De klant levert die HMAC-sleutel dus niet aan, en beheert alleen de sleutel waarmee `kluis` opengaat.

De spike laadt dezelfde bron op twee manieren.
De laadbeurt `bron` bewerkt niets en staat voor productie.
De laadbeurt `pseudo` pseudonimiseert in dlt, vóór Bronze, en staat voor O, T of A.
Beide gebruiken de functies uit `projects/hr` voor Silver, Gold en de ODS.
De spike voegt daar BSN, schaal, salaris en verzuim aan toe, omdat de demo die gegevens niet heeft.

De bron is synthetisch.
Ze bevat 200 gewone medewerkers, en elke BSN zakt voor de elfproef en kan dus van niemand zijn.
Volgens een telling met de code van de bron hebben 17 van de 121 eerste verzuimrijen een BSN met spaties of zonder voorloopnul.
Vijf rijen bevatten een fout, zodat ook de quarantaine is getest.

## Behandeling per kolom

Elke bronkolom heeft een vaste behandeling in de code.
Een kolom zonder behandeling stopt de laadbeurt, zodat een nieuwe bronkolom niet ongemerkt leesbaar in Bronze komt.

| Gegeven | Behandeling | Wat blijft kloppen | Wat niet meer klopt |
|---|---|---|---|
| BSN, personeelsnummer, leidinggevende en verzuimnummer | Pseudoniem uit een HMAC | Koppelingen tussen tabellen | De echte waarde en controles op de vorm |
| Contractnummer | Pseudoniem van het personeelsnummer met het volgnummer erachter | De koppeling met de persoon en de volgorde van contracten | De echte waarde |
| Voornaam, tussenvoegsel en achternaam | Fictieve naam uit een vaste lijst | Een naamswijziging geeft meestal een andere naam | Kwaliteitsfouten zoals spaties en hoofdletters, en de uniekheid van namen |
| Salaris | Fictief bedrag in hele euro's tussen het minimum en maximum van de schaal | De schaal, en de orde van grootte van het bedrag | Het bedrag, elke som of gemiddelde, en of een wijziging een verhoging of verlaging was |
| Verzuimdatums | Per persoon 4 tot 26 hele weken verschoven, naar voren of naar achteren | Duur, weekdag en volgorde per persoon | Seizoenspatronen, en de ligging binnen het contract |
| Verzuimreden | Weggelaten | Niets | Rapportage over redenen |
| Afdeling, schaal, fte, status, contractdatums en de `mutatiedatum` buiten verzuim | Ongewijzigd | Alles | Niets |

Een HMAC over een salarisbedrag zou een tekst geven waarmee niet te rekenen is.
Daarom gebruikt de spike de HMAC alleen om een fictief bedrag te kiezen.
Het gemiddelde salaris per schaal week in run 1 tussen -1,7 en 3,4 procent af van de bron, en in run 2 tussen -1,3 en 2,5 procent.
Het verschil wisselt omdat elke run een nieuwe sleutel maakt.
De gegevens zijn dus geschikt om berekeningen en schermen te testen, en ongeschikt voor een echte salarisrapportage.

De duur van alle 121 verzuimrijen bleef in dagen gelijk.
De verschuiving is per persoon vast.
Wie van één persoon één echte ziektedatum kent, kan daarmee ook de andere datums van die persoon terugrekenen.

De laadbeurt `pseudo` gaf per laag evenveel rijen als `bron`, evenveel afgekeurde rijen per regel, en per hoofdafdeling evenveel personen en fte.

## Bewijs dat niets leesbaar blijft

De zoektest zoekt elke BSN, elk personeelsnummer, elke voornaam en achternaam, elk salarisbedrag en elke verzuimreden uit de bron.
De tabel toont hoeveel verschillende waarden de test vond, met gelijke aantallen in beide runs.

| Plek | Namen in `bron` | Redenen | BSN's | Personeelsnummers | Salarissen | Verzuimrijen met een echte datum | Gevonden in `pseudo` |
|---|---|---|---|---|---|---|---|
| Bronze | 403 | 122 | 201 | 201 | 213 | 122 van 122 | niets |
| Silver | 403 | 122 | 201 | 201 | 213 | 122 van 122 | niets |
| Gold | 401 | 121 | 200 | 200 | 211 | 121 van 121 | niets |
| Quarantaine | 2 | 1 | 2 | 4 | 3 | 1 van 1 | niets |
| ODS | 400 | 121 | 200 | 200 | 210 | 121 van 121 | niets |
| Data-API | 400 | 121 | 200 | 200 | 210 | 121 van 121 | niets |
| Catalogus van DuckLake | 10 | 4 | 7 | 10 | 6 | niet apart getoetst | niets |
| Werkmap van dlt | 403 | 122 | 201 | 201 | 213 | 122 van 122 | niets |

Twee plekken vallen op.
De catalogus bevat bronwaarden zonder dat iemand een tabel opent.
De werkmap van dlt bewaart ook na een geslaagde laadbeurt alle rijen.

De toestand van dlt, de log van de runner en de logs van OpenBao bevatten in beide laadbeurten geen bronwaarden.
Op elke plek die schoon moet zijn, plant de test daarna zelf waarden in een kopie van de tekst.
Hij vond die geplante waarden overal, dus een lege uitkomst komt niet door een kapotte test.
In de acht plekken van de tabel moest `pseudo` bovendien een volledig pseudoniem bevatten, en dat was zo.

### Wijzigingsdatums van verzuim

Een echte `mutatiedatum` verraadt een ziekmelding ook als de begindatum verschoven is.
De test vergelijkt daarom elke `mutatiedatum`, `modified_at`, `valid_from` en `valid_to` van een verzuimrij met de bronrij.

| Plek | Waarden gelijk aan de bron in `bron` | In `pseudo` |
|---|---|---|
| Bronze | 122 van 122 | 0 van 122 |
| Silver | 122 van 122 | 0 van 122 |
| Gold | 242 van 242 | 0 van 242 |
| Quarantaine | 1 van 1 | 0 van 1 |
| ODS | 121 van 121 | 0 van 121 |
| Werkmap van dlt | 122 van 122 | 0 van 122 |

De data-API geeft deze kolommen niet terug.
De kolom `valid_to` was in beide runs leeg, omdat geen enkele verzuimrij een tweede versie kreeg.

### Bewijs dat de toetsen een lek vinden

Vóór de twee runs is het recept gedraaid met een opzettelijk lek, op dezelfde commit.
In die run bleef de BSN in `employee` onbewerkt.
Het recept stopte met exitcode 1 en gaf 20 regels met `fails`.
Acht daarvan melden BSN's, namelijk één voor elke plek van de eerste tabel.
De andere regels komen doordat het verzuim niet meer aan een persoon koppelde.

### Grenzen van de zoektest

- Hij leest de tabellen in hun huidige versie. De Parquet-bestanden van oudere snapshots van DuckLake in `/lake` zijn niet doorzocht.
- Hij zoekt geen `tussenvoegsel`, omdat woorden als `de` en `van` overal voorkomen. Een offline test toont dat de bewerking het vervangt.
- Hij herkent een salaris alleen met de 37 cent van de bron. Een afgerond bedrag mist hij.
- Hij mist een BSN die als decimaal getal is opgeslagen, zoals `12345678.0`.
- Hij mist waarden met URL-codering en bedragen met een scheidingsteken voor duizendtallen.
- Hij vergelijkt de datums in de catalogus van DuckLake niet met de bron.
- Hij zoekt leesbare waarden. Van afgeleide waarden kent hij er twee, namelijk het `personId` van de demo en de hashes in de toestand van dlt.

### Het `personId` van de demo

De demo berekent `personId` met `uuid5` uit het personeelsnummer en een vaste waarde die in de code staat.
Wie die vaste waarde kent, kan alle personeelsnummers proberen en zo het nummer bij een `personId` vinden.
Het `personId` van de demo is dus zelf geen pseudoniem.

De runs zoeken op elke plek naar het `personId` van elk echt nummer.
In `bron` stonden er 200 in Silver en 2 in de catalogus van DuckLake, en op de andere plekken geen.
In `pseudo` stond er nergens een.
Silver en de catalogus bevatten daar 200 en 2 `personId`'s die uit een pseudoniem komen.
Dit geldt alleen als het personeelsnummer vóór Silver al vervangen is.

## Koppelingen

De tabel met verzuim verwijst alleen met een BSN naar de persoon.
De generator maakte verzuim voor 68 personen.
In `bron` en in `pseudo` koppelde Gold het verzuim aan 68 personen, en geen enkele rij bleef zonder persoon.
Dat geldt ook voor BSN's met spaties of zonder voorloopnul, omdat de bewerking de BSN vóór de HMAC opschoont.

Drie volledige laadbeurten gaven dezelfde 121 paren van verzuimnummer en BSN.
Een laadbeurt na een wijziging voegde precies één medewerker, één contract en één verzuimrij toe.
De laadbeurt daarna voegde niets toe.
De verschuiving van de datums verstoort het incrementeel laden dus niet, omdat dlt op de echte `mutatiedatum` vergelijkt voordat de spike de rij bewerkt.

### Wat dlt onthoudt

dlt bewaart per tabel de nieuwste `mutatiedatum`, om te weten waar een volgende laadbeurt begint.
Die toestand staat in de werkmap van dlt en in Bronze, in de tabel `_dlt_pipeline_state`.
Wie Bronze mag lezen, kan de toestand dus ook lezen.

#### Een hash gaf een echt personeelsnummer terug

Met de standaardinstelling bewaart dlt ook een hash van elke bronrij met de nieuwste datum.
Volgens de [documentatie van dlt](https://dlthub.com/docs/general-usage/incremental/cursor) dient zo'n hash om dubbele rijen te herkennen.
dlt berekent de hash zonder sleutel, over de rij van vóór de bewerking.

In `organisation_unit` blijft elke kolom leesbaar, behalve `leidinggevende_id`.
Een lezer van Bronze kan daarom elk mogelijk nummer in die rij invullen tot de hash klopt.
Een losse controle deed dat op een run met de standaardinstelling.
Alle 900.000 nummers proberen kostte 1,0 seconde in gewone Python en gaf het juiste personeelsnummer van één leidinggevende.
Daar was geen sleutel en geen recht op HMAC's voor nodig, en OpenBao ziet er niets van.

De eindreview vond dit lek nadat alle toetsen van de spike groen waren.
De zoektest zocht naar leesbare waarden en herkende een hash niet als lek.

De cursor staat nu op `range_start="open"`, en dan bewaart dlt geen hash.
De controlefase keurt een run voortaan af als een toestand in Bronze of in de werkmap een hash bevat.
Met de standaardinstelling telde die toets 10 hashes en gaf hij `fails`, en in de twee runs telde hij er 0.
Een rij die later binnenkomt met precies de nieuwste `mutatiedatum`, slaat dlt nu over.
Voor de spike verandert dat niets, omdat de query alleen rijen met een latere datum leest.

#### De nieuwste echte datum blijft staan

De toestand van `pseudo` bevat per tabel nog de nieuwste echte `mutatiedatum`, en na een volgende laadbeurt ook de vorige.
Bronze bewaart elke versie van de toestand.
Er komt dus een echte datum bij met elke laadbeurt die nieuwe rijen vindt.
De spec aanvaardt de nieuwste datum per tabel als rest.

Bij verzuim weegt die rest zwaarder dan één datum.
Verzuim schuift hele weken op, dus de weekdag en het tijdstip van `mutatiedatum` blijven gelijk.
Een losse controle op de gegevens van run 2 zocht de rij die bij de echte datum past.
In de eerste laadbeurt paste één van de 121 rijen, omdat die rij in de synthetische bron een eigen tijdstip heeft.
Dat gaf de verschuiving van die persoon, en daarmee de echte datums van de twee andere verzuimrijen van die persoon.
Bevat een laadbeurt maar één verzuimrij, dan is de verschuiving van die persoon altijd bekend.

Wie deze behandeling gebruikt, moet de toestand van dlt daarom afschermen van lezers van Bronze of de cursor van verzuim elders bewaren.
Geen van beide is getest.

## Rechten in OpenBao

| Actie met het token van de pipeline | Antwoord |
|---|---|
| HMAC berekenen | HTTP 200 |
| Sleutel exporteren | HTTP 403 |
| Back-up van de sleutel maken | HTTP 403 |
| Sleutelgegevens lezen | HTTP 403 |
| Instellingen van de sleutel wijzigen | HTTP 403 |
| Sleutel roteren | HTTP 403 |

Het beheertoken kreeg HTTP 200 op het lezen van dezelfde sleutel, en later ook op het wijzigen van de instellingen en het exporteren.
Die weigeringen komen dus niet door een verkeerd pad.
Voor de back-up en het roteren is zo'n controle met het beheertoken niet gedaan.
De auditlog van OpenBao telde na de laadbeurten 24 HMAC-aanroepen en geen leesbare invoer.
OpenBao schrijft de invoer als `hmac-sha256:` met een hash.
Deze toets dekt alleen de laadbeurten en niet de aanroepen van de latere metingen.

Is `kluis` niet bereikbaar, dan stopt de laadbeurt met een fout en staat er geen enkele brontabel in Bronze.
De foutmelding noemt de tabel, de kolom en het aantal waarden, en noemt geen waarde.

## Klantsleutel (BYOK)

| Geval | Uitkomst in beide runs |
|---|---|
| `kluis` herstart en `klantkluis` is open | `kluis` ontsluit zichzelf en geeft HMAC's |
| `kluis` herstart en `klantkluis` staat uit | Er zijn geen HMAC's, en een laadbeurt stopt voordat er rijen in Bronze staan |
| `klantkluis` komt terug en wordt ontsloten | `kluis` geeft weer HMAC's. In run 1 ging hij vanzelf open, en in run 2 was een nieuwe start nodig |
| De klant trekt het token in terwijl `kluis` draait | HMAC's werken direct na het intrekken nog |
| `kluis` herstart na het intrekken | `kluis` stopt met exitcode 1 en geeft geen HMAC's |
| De beheerder van `kluis` zet `exportable` aan | Dat lukt, en daarna lukt ook het exporteren van de sleutel |

### Intrekken werkt pas na een herstart

De meting direct na het intrekken is één aanroep, en die slaagde.
Hoe lang `kluis` zonder herstart doorwerkt, is niet gemeten.
Na de herstart gaf `kluis` gedurende de 15 seconden van de meting geen HMAC.
`klantkluis` was toen open en weigerde het ingetrokken token met HTTP 403, terwijl hetzelfde token vóór het intrekken werkte.
Het intrekken is dus de oorzaak.
`kluis` draait daarna niet in verzegelde toestand door, want het proces stopt.

### Een verzegelde `klantkluis` stopt `kluis`

`kluis` komt niet in elke situatie vanzelf terug, en de twee runs verschilden daarin.
In beide runs herstartte `kluis` terwijl `klantkluis` uit stond.
Daarna startte `klantkluis`, bleef ongeveer 4 seconden verzegeld en ging toen open.

- **Run 1.** `kluis` bleef wachten en ging 1,3 seconden na `klantkluis` open. Docker Compose meldde dat `kluis` al draaide, dus er was geen nieuwe start.
- **Run 2.** `kluis` riep `klantkluis` aan terwijl die nog verzegeld was. Hij kreeg HTTP 503 met de melding `Vault is sealed` en stopte, 0,3 seconden voordat `klantkluis` openging. Het token was toen nog geldig.

Het recept voert na het ontsluiten zelf `up -d kluis` uit, en dat startte `kluis` in run 2 opnieuw.
De regel `hersteld` was in beide runs `ok` en toont dus alleen dat `kluis` na die stap weer werkt.
Het moment waarop `kluis` de klantkluis aanroept, lijkt dus te bepalen of hij vanzelf terugkomt.
Een echte inrichting heeft een herstartbeleid en bewaking op `kluis` nodig.

### De beheerder kan de sleutel naar buiten halen

De sleutel was bij het begin niet exporteerbaar.
Het beheertoken van `kluis` zette `exportable` aan en exporteerde daarna de sleutel, allebei met HTTP 200.
Terugzetten gaf ook HTTP 200, maar de sleutel bleef exporteerbaar.
De [documentatie](https://github.com/openbao/openbao/blob/v2.7.4/website/content/docs/api/secret/transit.mdx) zegt dat ook, want de instelling is na het aanzetten niet meer uit te zetten.
De uitspraak "de sleutel verlaat de kluis niet" geldt dus voor de pipeline.
Voor de beheerder geldt ze niet.

### Het token waarmee `kluis` opengaat

`kluis` gebruikt een eigen token bij `klantkluis`.
Dat token heeft de beleidsregels `seal` en `default`.
`seal` geeft alleen het recht om met de ontsluitsleutel te versleutelen en te ontsleutelen.
`default` is het standaardbeleid van OpenBao, en dat geeft een token onder meer het recht zichzelf te vernieuwen ([bron](https://github.com/openbao/openbao/blob/v2.7.4/internal/vault/policy/policy_store.go)).
Dat recht is hier van belang, omdat het token een periode van 24 uur heeft.
Het vernieuwen zelf viel buiten de duur van de runs.

## Wat een pseudoniem niet oplost

De gegevens in `pseudo` blijven persoonsgegevens onder de [AVG](https://eur-lex.europa.eu/eli/reg/2016/679/oj), zoals overweging 26 zegt over gepseudonimiseerde gegevens.
De omgeving heeft dus nog steeds toegangsbeheer nodig.
De spike heeft vier manieren om een persoon of een echte waarde terug te vinden bekeken.

### Wat een hulpmiddel zelf bewaart

De bewerking maakt de rijen onherkenbaar, en het laadprogramma bewaart daarnaast eigen gegevens over de bronrijen.
Bij dlt was dat een hash zonder sleutel die een echt personeelsnummer teruggaf, en de nieuwste echte datum.
De paragraaf [Wat dlt onthoudt](#wat-dlt-onthoudt) beschrijft beide.
Elke plek in de keten vraagt dus een controle op wat het gebruikte hulpmiddel over de ruwe rijen opslaat.

### Alle nummers proberen

Wie HMAC's mag laten berekenen en de pseudoniemen kan lezen, kan elk mogelijk nummer proberen.
De elfproef laat 90.909.091 geldige BSN's over, en er zijn 900.000 personeelsnummers van zes cijfers.

| Waarden per aanroep | HMAC's per seconde, run 1 | HMAC's per seconde, run 2 |
|---|---|---|
| 100 | 32.500 | 36.152 |
| 1.000 | 42.617 | 44.536 |
| 5.000 | 53.795 | 52.229 |

Met de hoogste snelheid zijn alle BSN's in 28 tot 29 minuten geprobeerd, namelijk 1.689,9 seconden in run 1 en 1.740,6 seconden in run 2.
Alle personeelsnummers kosten ongeveer 17 seconden, namelijk 16,7 en 17,2.
Deze tijden zijn berekend uit de snelheid, want de spike heeft de aanval niet uitgevoerd.
Ze gelden voor één client die steeds één aanroep tegelijk doet.
Meer aanroepen tegelijk kunnen sneller zijn, en dat is niet gemeten.

OpenBao staat standaard hooguit 1.000 JSON-teksten per aanroep toe ([bron](https://github.com/openbao/openbao/blob/v2.7.4/website/content/docs/configuration/listener/tcp.mdx)).
Elke waarde telt voor twee, dus een aanroep bevat standaard hooguit 499 waarden.
De metingen met 1.000 en 5.000 waarden konden daarom alleen met de verhoogde grens `max_request_json_strings = 12000` in `kluis/config.hcl`.
De standaardgrens houdt deze aanval niet tegen.
Met 100 waarden per aanroep blijft een aanvaller daaronder, en dan kosten alle BSN's 42 tot 47 minuten met één client.
Een limiet op het aantal aanroepen per seconde is niet getest.
Het recht om HMAC's te berekenen is dus even gevoelig als de sleutel.

### Leesbare kolommen combineren

Van de 186 actieve medewerkers is 98,9 procent uniek op de combinatie van afdeling, fte en startdatum.
Wie die drie gegevens van een collega kent, vindt dus bijna altijd het pseudoniem.
Het percentage komt van een kleine synthetische instelling en kan bij een echte instelling anders zijn.

### Leidinggevenden

Van de actieve medewerkers geeft 11,3 procent leiding aan een afdeling.
De naam van de afdeling blijft leesbaar.
Wie weet wie een afdeling leidt, kent dus ook het pseudoniem van die persoon.

## Doorlooptijd

De tabel toont de mediaan van drie volledige laadbeurten in seconden.
Het totaal is de mediaan van de drie totalen, en wijkt daarom iets af van de som van de lagen.

| Laag | `bron`, run 1 | `pseudo`, run 1 | `bron`, run 2 | `pseudo`, run 2 |
|---|---|---|---|---|
| Bronze, in `pseudo` met de HMAC's | 1,069 | 0,915 | 1,053 | 0,902 |
| Silver, met de quarantaine | 0,975 | 0,977 | 1,061 | 0,815 |
| Gold | 0,338 | 0,327 | 0,329 | 0,284 |
| ODS | 0,061 | 0,058 | 0,056 | 0,040 |
| **Totaal** | **2,584** | **2,374** | **2,499** | **2,000** |

De totalen van de twaalf losse laadbeurten in beide runs lopen uiteen van 1,892 tot 3,374 seconden.
Die spreiding is groter dan het verschil tussen `bron` en `pseudo`.
Het totaal van `pseudo` was in beide runs zelfs lager, terwijl die laadbeurt meer werk doet.
De meting toont dus geen vertraging en sluit een kleine vertraging ook niet uit.

Voor een echte instelling zegt de snelheid per HMAC meer.
Een telling met de code van de spike geeft 1.525 HMAC's voor een volledige laadbeurt met 201 medewerkers, dus ongeveer 8 per medewerker.
Het volgende voorbeeld gebruikt twee aannames, namelijk 5.000 medewerkers en gemiddeld 20 versies per medewerker in de historie.

1. Dat zijn 5.000 × 20 × 8 = 800.000 HMAC's.
2. Met de laagst gemeten snelheid van 32.500 per seconde duurt dat ongeveer 25 seconden.

De berekening telt alleen de aanroepen naar OpenBao.
Ze telt de verwerking van de rijen in Python, een netwerk tussen twee machines en TLS niet mee.
De verwachting is dat de HMAC's een volledige laadbeurt niet bepalen, en een meting met echte volumes moet dat bevestigen.

## Wat de spike vooraf had gemeten

Vóór de bouw zijn enkele eigenschappen van OpenBao en dlt gemeten in een wegwerpproject.
De twee runs geven daarover dit beeld.

| Vooraf gemeten | In de spike |
|---|---|
| De opslag `raft` werkt voor beide kluizen | Bevestigd |
| Een recht op het pad zonder algoritme is genoeg voor de HMAC | Bevestigd |
| Na het intrekken werken HMAC's door, en na een herstart stopt `kluis` met exitcode 1 | Bevestigd |
| `kluis` ontsluit zichzelf zodra `klantkluis` weer open is | Bevestigd in run 1. In run 2 stopte `kluis` op een verzegelde `klantkluis` |
| De beheerder kan `exportable` aanzetten en niet terugzetten | Bevestigd |
| De auditlog toont de invoer alleen als hash | Bevestigd |
| De bewerking werkt achter de cursor van dlt, en de toestand bevat de echte datum en een hash | Bevestigd. De hash is daarna weggehaald met een andere instelling |
| Een aanroep bevat standaard hooguit 499 waarden, want OpenBao telt 1.000 JSON-teksten en elke waarde telt voor twee | Niet herhaald, want de spike draait met een verhoogde grens |
| Snelheid bij 100 waarden per aanroep van ongeveer 17.000 per seconde | Niet bevestigd, want de runs geven 32.500 en 36.152 |

Naast de grens van 499 waarden heeft de spike twee eigenschappen overgenomen zonder ze te herhalen.
OpenBao 2.7.4 weigerde vooraf de opslag `file`, en het pad met een algoritme erachter gaf HTTP 403 met het recht van de pipeline.

## Gevolgen voor de rest van het platform

- **CDC.** Het platform leest wijzigingen ook uit Kafka, met Debezium. Een bewerking in dlt komt pas na Kafka, dus de waarden in de Kafka-topics blijven leesbaar. De spike heeft deze route niet gebouwd.
- **Rotatie.** De pipeline vraagt een vaste versie van de sleutel. Een nieuwe versie geeft voor dezelfde BSN een ander pseudoniem. Omdat Bronze alleen rijen toevoegt, vraagt rotatie dan een volledige nieuwe laadbeurt.
- **Omgevingen.** Met dezelfde sleutel in O en T zijn de gegevens van beide omgevingen aan elkaar te koppelen. Elke omgeving heeft daarom een eigen sleutel nodig. De spike bouwde één omgeving.
- **Bewerken vóór Bronze.** De pipeline leest dan zelf uit de echte bron en heeft de leesbare waarden in het geheugen. Fouten in namen, zoals hoofdletters en spaties, zijn daarna in het platform niet meer te testen.

## Niet getest

- Een HSM, en de KMS van OVHcloud.
- Import van een eigen HMAC-sleutel van de klant.
- De CDC-route via Kafka.
- TLS tussen de runner en de kluizen, want de spike gebruikt HTTP binnen het eigen Compose-netwerk.
- Hoge beschikbaarheid, back-up en herstel van OpenBao.
- De scheiding tussen klant en leverancier, want beide kluizen draaien op dezelfde machine.
- Rotatie van de sleutel en de laadbeurt die daarop volgt.
- Een klant die op afstand een herstart of verzegeling van `kluis` afdwingt.
- Het vernieuwen van het token waarmee `kluis` opengaat.
- Het aanzetten van `allow_plaintext_backup` door de beheerder.
- Of de auditlog een wijziging of export van de sleutel door de beheerder toont.
- Een beheerder van `kluis` die de verzegeling met de herstelsleutel overzet naar een andere sleutel dan die van de klant. Dat zou de klantsleutel buiten spel kunnen zetten.
- Meer HMAC-aanroepen tegelijk, en een limiet op het aantal aanroepen per seconde.
- Een nieuwe verzuimrij voor een persoon die in een eerdere laadbeurt al verzuim had. De ene nieuwe rij in de runs hoorde bij een persoon zonder eerder verzuim.
- Het afschermen van de toestand van dlt voor lezers van Bronze.
- Volumes van een echte instelling, en de grootte van de auditlog daarbij.
- De Parquet-bestanden van oudere snapshots.

## Advies

Bouw de pseudonimisering met een HMAC-sleutel in OpenBao, onder de voorwaarden hieronder.

### Hoe het advies tot stand komt

De spec legde de regel vooraf vast.

| Advies | Regel |
|---|---|
| Bouwen | Alle testen slagen, en de klant kan de toegang aantoonbaar intrekken |
| Aanpassen | De zoektest slaagt, en BYOK, de koppelingen of de laadtijd vragen een omweg |
| Niet doen | De zoektest vindt bronwaarden, of koppelingen breken zonder oplossing |

Alle testen slaagden in beide runs.
Volgens de spec is intrekken aantoonbaar als `kluis` na de herstart verzegeld blijft.
Letterlijk verzegeld was `kluis` in geen van beide runs, want het proces stopte.
Het plan van de spike leest "verzegeld" als "geeft geen HMAC meer, verzegeld of gestopt".
Met die lezing geeft de regel "bouwen".

Een lezer kan hier anders over oordelen.
Wie vindt dat intrekken meteen moet werken, ziet de verplichte herstart als een omweg en komt uit op "aanpassen".
De techniek blijft dan gelijk, en de eerste voorwaarde wordt een eis vooraf.

### Voorwaarden

1. **De klant kan een herstart van de kluis afdwingen.** Zonder herstart heeft intrekken geen direct effect. Leg vast wie de herstart uitvoert, binnen welke tijd, en hoe de klant dat controleert.
2. **Alleen de pipeline mag HMAC's laten berekenen.** Behandel dat recht even streng als de sleutel zelf. Geef het nooit aan iemand die de gepseudonimiseerde gegevens leest.
3. **Het beheer van de kluis is een aparte rol.** De beheerder kan de sleutel exporteerbaar maken. Bewaar de auditlog buiten het bereik van die beheerder, en laat een wijziging of export van de sleutel een melding geven.
4. **Alle verkeer met de kluizen loopt via TLS.** De leesbare BSN's gaan van de pipeline naar OpenBao.
5. **Elke omgeving heeft een eigen sleutel.**
6. **`kluis` heeft een herstartbeleid en bewaking.** Anders blijft hij gestopt na een start tegen een verzegelde klantkluis.
7. **De gepseudonimiseerde omgeving houdt toegangsbeheer.** De gegevens zijn persoonsgegevens, en bijna elke actieve medewerker in de spike was met drie leesbare kolommen aan te wijzen.
8. **Rotatie is gepland als volledige nieuwe laadbeurt.**
9. **De toestand van dlt is afgeschermd voor lezers van Bronze.** Die toestand bevat de nieuwste echte wijzigingsdatum per tabel. Deze voorwaarde geldt als dlt de gegevens pseudonimiseert.

### Wat dit advies openlaat

Het advies zegt niet op welk moment in de keten de pseudonimisering hoort.
De spike deed het in dlt vóór Bronze, als werkhypothese.
[De spike van #421](2026-12-24-pseudonimisering-moment.md) zocht het moment daarna uit, en adviseert pseudoniemen in Silver en een splitsing van de canonieke laag.
Issue #421 zegt ook dat O, T en A op simulatiedata draaien en geen gegevens uit productie krijgen.
Zolang dat zo is, hebben die omgevingen deze pseudonimisering niet nodig.

Het advies keurt de kolombehandeling van de spike niet goed voor productie.
Een fictief salaris en verschoven verzuim zijn bedoeld om te testen, en geven in productie verkeerde cijfers.
Ook de echte datum in de toestand van dlt vraagt dan eerst een oplossing.
De uitkomsten over OpenBao, de klantsleutel en het terugvinden van personen gelden ook voor een andere plek in de keten.

Deze uitkomsten zouden het advies veranderen.

- De klant kan in de praktijk geen herstart afdwingen.
- Een instelling eist dat ook de beheerder de sleutel nooit kan exporteren. Een HSM is dan de eerste optie om te onderzoeken.
- Een meting met echte volumes of met de kluis op een andere machine geeft een onaanvaardbare laadtijd.
- De zoektest vindt in een latere versie bronwaarden.

## Bestanden en secrets

| Wat | Waar |
|---|---|
| Compose en instellingen van de kluizen | `spikes/openbao-pseudonimisering/compose.yml`, `spikes/openbao-pseudonimisering/kluis/config.hcl` en `spikes/openbao-pseudonimisering/klantkluis/config.hcl` |
| Startpunt van de runner, met alle fasen | `spikes/openbao-pseudonimisering/runner/spike.py` |
| Instellingen, en de opslag per laadbeurt | `spikes/openbao-pseudonimisering/runner/ps_settings.py` |
| Synthetische bron, en de te zoeken waarden | `spikes/openbao-pseudonimisering/runner/ps_source.py` |
| Behandeling per kolom | `spikes/openbao-pseudonimisering/runner/ps_treatment.py` |
| HMAC's in batches uit OpenBao | `spikes/openbao-pseudonimisering/runner/ps_bao.py` |
| Laden naar Bronze met dlt, met de cursor | `spikes/openbao-pseudonimisering/runner/ps_ingest.py` |
| Silver, quarantaine, Gold en rijen voor de ODS | `spikes/openbao-pseudonimisering/runner/ps_chain.py` |
| Een hele laadbeurt, met de laadtijden | `spikes/openbao-pseudonimisering/runner/ps_load.py` |
| Data-API op de ODS | `spikes/openbao-pseudonimisering/runner/ps_api.py` |
| Zoeken naar waarden, datums en `personId`'s in tekst | `spikes/openbao-pseudonimisering/runner/ps_scan.py` |
| Lezen van alle doorzochte plekken | `spikes/openbao-pseudonimisering/runner/ps_places.py` |
| Oordeel per plek, vergelijking van de laadbeurten, rechten en auditlog | `spikes/openbao-pseudonimisering/runner/ps_checks.py` |
| Snelheid en herkenbaarheid | `spikes/openbao-pseudonimisering/runner/ps_measure.py` |
| Inrichting van beide kluizen | `spikes/openbao-pseudonimisering/runner/ps_vault.py` |
| Klantsleutel sluiten en intrekken | `spikes/openbao-pseudonimisering/runner/ps_byok.py` |
| Regels `RESULT` | `spikes/openbao-pseudonimisering/runner/ps_results.py` |
| Recepten | `just spike-openbao-run` en `just spike-openbao-down`, met het hulprecept `_spike-openbao-secret` |
| Tests | `tests/spikes/test_openbao_pseudonimisering.py` |

De secrets staan in `~/.config/platform/openbao-spike.secrets`, met mode 600.
Het recept maakt het bestand aan als het ontbreekt, en `just spike-openbao-down` verwijdert het.
Elke run maakt nieuwe tokens en sleutels voor beide kluizen.

| Sleutel | Waarvoor |
|---|---|
| `OPENBAO_SPIKE_PG_PASSWORD` | gebruiker `hr` van de bron en gebruiker `spike` van de catalogus en de ODS |
| `OPENBAO_SPIKE_KLANT_TOKEN` | beheertoken van `klantkluis` |
| `OPENBAO_SPIKE_KLANT_UNSEAL_KEY` | sleutel waarmee `klantkluis` opengaat |
| `OPENBAO_SPIKE_SEAL_TOKEN`, `OPENBAO_SPIKE_SEAL_ACCESSOR` | token waarmee `kluis` zich bij `klantkluis` ontsluit, en de verwijzing om het in te trekken |
| `OPENBAO_SPIKE_KLUIS_TOKEN` | beheertoken van `kluis` |
| `OPENBAO_SPIKE_KLUIS_RECOVERY_KEY` | herstelsleutel van `kluis`. Geen fase leest hem, dus de runner krijgt hem niet |
| `OPENBAO_SPIKE_PIPELINE_TOKEN` | token van de pipeline, met alleen het recht op de HMAC |

## Reproduceren

1. Draai `just spike-openbao-run`.
2. Lees de regels `RESULT` en de regel `STATE` met de toestand van `kluis`.
3. Controleer dat het recept eindigt met exitcode 0.
4. Draai `just spike-openbao-down` om de containers, de volumes, de logs en het secretsbestand te verwijderen.

Elke run begint met `down -v --remove-orphans`.
