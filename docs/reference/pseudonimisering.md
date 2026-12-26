# Pseudonimisering

Pseudonimisering is niet gebouwd.
De demo laadt geen BSN, salaris of verzuim, en personeelsnummers en namen staan leesbaar in het lake.
De bouw staat in [#474](https://github.com/ceferonl/polder/issues/474).
Dit document beschrijft het advies voor die bouw en wat twee spikes daarover hebben gemeten.

De spikes [#380](https://github.com/ceferonl/polder/issues/380) en [#421](https://github.com/ceferonl/polder/issues/421) draaiden op 24 en 25 december 2026, los van de demo.
Ze gebruikten synthetische data van 200 medewerkers, en voegden BSN, schaal, salaris en verzuim zelf toe.

Gepseudonimiseerde gegevens blijven persoonsgegevens onder de AVG.

In dit document is batch de route zonder Debezium, waarin dlt de bron leest.
CDC is de route met Debezium, waarin wijzigingen via Kafka binnenkomen.
De kluis is de OpenBao met de HMAC-sleutel.
De klantkluis is een tweede OpenBao, in beheer bij de instelling.

## De techniek

Een pseudoniem is een vaste vervanger van een nummer.
De spikes berekenen het met HMAC-SHA256 in de transit-engine van OpenBao.
De pipeline stuurt waarden naar de kluis en krijgt de uitkomst terug, zonder de sleutel te kunnen lezen.

- De invoer is `<domein>:<opgeschoonde waarde>`, zodat gelijke waarden in twee domeinen verschillende pseudoniemen krijgen.
- Het pseudoniem is `<domein>_<hex>`, met de eerste 128 bits van de HMAC in 32 hexadecimale tekens.
- De domeinen zijn `persnr`, `bsn`, `contract` en `verzuim`. Het advies hieronder gebruikt `bsn` niet, omdat de BSN daar alleen in de koppeltabel staat.
- Vóór de HMAC gaan spaties aan het begin en eind weg, en krijgt een BSN voorloopnullen tot negen cijfers.
- Een lege waarde blijft leeg, zodat de regels voor ontbrekende waarden blijven werken.
- De pipeline vraagt altijd een vaste sleutelversie, omdat een nieuwe versie andere pseudoniemen geeft.

De klantkluis bevat de sleutel waarmee de kluis na een start opengaat.
Trekt de instelling die toegang in, dan komt de kluis na een herstart niet meer open.
De instelling beheert zo de toegang tot de HMAC-sleutel, die OpenBao zelf heeft gemaakt.

Een willekeurige sleutel die alleen in de sleuteltabel staat, is een alternatief zonder kluis.
Niemand kan die sleutel berekenen.
Gaat de tabel verloren, dan is ook de koppeling met eerdere pseudoniemen weg, dus de tabel heeft een back-up nodig.
Dit alternatief is niet getest, en de keuze hoort bij de bouw.

Het bestaande `personId` is geen pseudoniem.
Het volgt met `uuid5` uit het personeelsnummer en een vaste waarde in `projects/hr/src/hr_model/rules.py`, dus iedereen met de code kan het narekenen.
Het pseudoniem heet daarom `person_key`, zodat niemand het met `personId` verwart.

## Behandeling per veld

Deze tabel is het advies voor de bouw, en volgt uit de splitsing in de volgende paragraaf.
De catalogus `werk` met Brons, Silver en quarantaine bevat alle waarden leesbaar en staat daarom niet in de tabel.

| Gegeven | Behandeling | Catalogus |
|---|---|---|
| Personeelsnummer | Een pseudoniem in domein `persnr`. Het echte nummer staat in een afgeschermde koppeltabel | Pseudoniem in `gold`, nummer in `identity` |
| Leidinggevende | Het pseudoniem van die persoon, als `manager_person_key` | `gold` |
| Contractnummer | Een eigen pseudoniem in domein `contract`, omdat het nummer het personeelsnummer bevat. Het echte nummer staat in de koppeltabel | Pseudoniem in `gold`, nummer in `identity` |
| Naam en BSN | Onveranderd, en buiten `werk` en de ODS alleen in de koppeltabel | `identity` |
| Schaal en salaris | Onveranderd, in een aparte tabel met een eigen leesrecht | `sensitive` |
| Verzuim, met datums en reden | Onveranderd, in een aparte tabel met een eigen leesrecht. Het verzuimnummer krijgt een pseudoniem in domein `verzuim` | `sensitive`, met het echte verzuimnummer in `identity` |
| Afdeling, fte, status en contractdatums | Onveranderd | `gold` |

Een kolom zonder behandeling stopt de run, in het advies en in de variant hieronder.
Een nieuwe bronkolom komt zo niet ongemerkt leesbaar bij een analist.

### Geteste variant in dlt, afgewezen

Spike #380 bewerkte de rijen in dlt, vóór Brons, als kopie van productie voor een testomgeving.
De fictieve namen, het fictieve salaris, het verschoven verzuim en de weggelaten reden horen alleen bij die variant.
In productie geven ze verkeerde cijfers.

| Gegeven | Behandeling | Wat niet meer klopt |
|---|---|---|
| BSN, personeelsnummer, leidinggevende en verzuimnummer | Pseudoniem uit een HMAC | De echte waarde en controles op de vorm |
| Contractnummer | Pseudoniem van het personeelsnummer met het volgnummer erachter | De echte waarde |
| Voornaam, tussenvoegsel en achternaam | Fictieve naam uit een vaste lijst | Kwaliteitsfouten zoals spaties en hoofdletters, en de uniekheid van namen |
| Salaris | Fictief bedrag in hele euro's binnen de schaal | Het bedrag, elke som of gemiddelde, en of een wijziging een verhoging was |
| Verzuimdatums | Per persoon 4 tot 26 hele weken verschoven, naar voren of naar achteren | Seizoenspatronen, en de ligging binnen het contract |
| Verzuimreden | Weggelaten | Rapportage over redenen |
| Afdeling, schaal, fte, status, contractdatums en de `mutatiedatum` buiten verzuim | Ongewijzigd | Niets |

## Splitsing van de canonieke laag

Het advies voor batch en CDC is gelijk.
Maak de sleutels in Silver, en splits daarna Gold over catalogi met elk een eigen leesrecht.
In dit ontwerp leest een analist pseudoniemen, en koppelt alleen de ODS-taak de echte nummers terug.
De spike testte de splitsing en de inhoud van de ODS voor beide routes, met nagemaakte berichten voor CDC.
Van de lezers is alleen de analist getest, en de verdeling over de andere lezers is het ontwerp.

```text
Brons -> Silver -> sleuteltabellen (HMAC)
            |            |
            +-----> Gold in het geheugen -> splitsen
                                              |-> gold       analist, Platinum
                                              |-> identity   alleen de ODS-taak
                                              '-> sensitive  alleen wie het nodig heeft

gold + identity + sensitive -> ODS-taak -> ODS -> API en koppelingen
```

Brons, Silver, de sleuteltabellen en de quarantaine staan in een vierde catalogus, `werk`.
Elke catalogus heeft een eigen database, een eigen leesrol en een eigen map met databestanden.

| Catalogus | Tabel | Kolommen |
|---|---|---|
| `gold` | `hr_employee` | `person_key`, `manager_person_key`, status, hoofdafdeling, eerste en laatste datum, geldigheid als datum |
| `gold` | `hr_contract` | `contract_key`, `person_key` en de overige kolommen van nu, zonder `contract_id` en `employee_id`, geldigheid als datum |
| `gold` | `hr_organisation` | De kolommen van nu, met `manager_person_key` in plaats van `manager_employee_id` |
| `gold` | `fte_per_ou` (Platinum) | Ongewijzigd |
| `identity` | `hr_employee_identity` | `person_key`, `employee_id`, `bsn`, de vier naamkolommen, exacte geldigheid |
| `identity` | `hr_contract_identity` | `contract_key`, `contract_id`, exacte geldigheid |
| `identity` | `hr_absence_identity` | `absence_key`, `absence_id`, exacte geldigheid |
| `sensitive` | `hr_contract_salary` | `contract_key`, `scale`, `salary`, geldigheid als datum |
| `sensitive` | `hr_absence` | `absence_key`, `person_key`, `start_date`, `end_date`, `reason`, geldigheid als datum |

Exacte geldigheid is `modified_at`, `valid_from`, `valid_to` en `is_current`.
Geldigheid als datum laat `modified_at` weg en rondt `valid_from` en `valid_to` af op een datum.
Salaris en identiteit staan apart, zodat iemand twee rechten nodig heeft om een salaris aan een naam te koppelen.

Deze regels houden de splitsing veilig:

- De splitsing komt na het rekenen, omdat de keuze van hoofdafdeling en leidinggevende de echte nummers gebruikt.
- De ongesplitste Gold staat alleen in het geheugen.
- Een onbekende kolom of een nummer zonder sleutel stopt de run. De melding noemt tabel, kolom en aantal, en geen waarde.
- Een actuele verzuimrij met een andere BSN dan de medewerker stopt de run. Corrigeert de bron de BSN van een medewerker, dan stopt dus elke bouwbeurt tot de verzuimrijen volgen.
- Elke tabel met een eigen sleutel is daarop gesorteerd, omdat de volgorde van personeelsnummers anders verraadt welke rij bij wie hoort.
- De geldigheid van personen, contracten en verzuim is buiten `identity` afgerond op een datum. Een afdeling houdt de exacte geldigheid.

De ODS-taak leest `gold`, `identity` en `sensitive` en schrijft de echte nummers terug.
Een actuele rij zonder tegenhanger stopt de taak voordat ze iets schrijft.
De leidinggevende zoekt de taak op in alle versies van `hr_employee_identity`, omdat een verwijderde medewerker nog leidinggevende van een afdeling kan zijn.
De ODS bevat geen pseudoniem, zodat een afnemer van de API niet rechtstreeks met Gold kan koppelen.

In een keten zonder Platinum is Silver de canonieke laag, en zit de splitsing bij het schrijven van Silver.
Die indeling is niet getest.

## Metingen

De spikes draaiden met OpenBao 2.7.4, PostgreSQL 18.6, dlt 1.33.0 en DuckDB 2.0.0.
De percentages en tijden komen van een kleine synthetische set en kunnen bij een echte instelling anders zijn.

| Meting | Waarde |
|---|---|
| Bronwaarden in de gesplitste Gold | 0, in tabellen, databestanden en catalogus, voor batch en CDC |
| ODS uit de gesplitste Gold, vergeleken met de ongesplitste | Gelijk, voor batch en CDC |
| Actieve medewerkers die Gold plus ODS één op één koppelt | 98,9 procent met afdeling, fte en eerste startdatum. Met de datums waarop contracten geldig werden erbij is dat 100 procent bij batch en 98,9 procent bij CDC. Het tweede getal van CDC zegt niets over datums, omdat alle nagemaakte snapshotrijen één tijdstip delen |
| Actieve medewerkers die een afdeling leiden | 11,3 procent |
| Alle geldige BSN's proberen met het HMAC-recht | 28 tot 29 minuten met één client, berekend uit 52.229 tot 53.795 HMAC's per seconde |
| Alle personeelsnummers van zes cijfers proberen | Ongeveer 17 seconden, berekend uit dezelfde snelheid |
| Volledige laadbeurt, met en zonder bewerking in dlt | Mediaan 2,0 tot 2,6 seconden in de eerste twee runs |
| Extra tijd door de splitsing | Ongeveer 1,2 tot 1,8 seconden per bouwbeurt, geschat |
| Rotatie bij batch | 200 personen en 212 contracten kregen een nieuw pseudoniem zonder nieuwe laadbeurt, en 412 oude pseudoniemen stonden nog in snapshots tot het opruimen |

De snelheid van 52.229 tot 53.795 geldt bij 5.000 waarden per aanroep, met een verhoogde grens in OpenBao.
Met 100 waarden per aanroep past een aanvaller onder de standaardgrens, en dan kosten alle BSN's 42 tot 47 minuten.

## Afgewezen plekken

| Plek | Reden | Getest |
|---|---|---|
| In Kafka Connect | De berichtsleutel blijft leesbaar, en bevat bij medewerkers en contracten het personeelsnummer. De echte nummers zijn na Kafka weg, dus de ODS kan ze niet terugkoppelen. Batch gebruikt geen Kafka Connect | Nee, uit documentatie en broncode van Debezium |
| In dlt, vóór Brons | De ODS en de API bevatten dan alleen pseudoniemen, dus een koppeling op personeelsnummer met een ander systeem breekt. Bij CDC blijven ook de topics leesbaar | Alleen voor batch |
| Een analytische kopie van Gold | Alle gegevens van Gold staan dubbel, en de herleidbare Gold houdt naam, salaris en verzuim bij elkaar | Nee |
| Pas in Platinum | Een analist die Gold leest, ziet alles. Elke vraag per persoon vraagt een eigen tabel in Platinum | Nee |
| Bij het lezen | Een directe verbinding met het lake omzeilt de view. Dit vraagt een bemiddelde route voor elke lezer, en die is niet gebouwd ([ADR 0009](../adr/0009-data-plane-credential-materialization.md)) | Nee |

## Voorwaarden

Deze voorwaarden gelden voor de bouw en voor het gebruik daarna.

1. **Niemand leest zowel Gold als de ODS.** Leg dit vast bij het toekennen van rollen en controleer het periodiek, want de techniek dwingt het niet af.
2. **Elke catalogus heeft eigen rechten, ook in de opslag.** Een leesrol per database is te weinig als één S3-sleutel alle bestanden opent.
3. **De gepseudonimiseerde tabellen houden toegangsbeheer.** Een functionaris gegevensbescherming beoordeelt per tabel de BIV, de indeling op beschikbaarheid, integriteit en vertrouwelijkheid.
4. **Alleen de taak die de sleuteltabellen vult, mag HMAC's laten berekenen.** Dat recht is even gevoelig als de sleutel, en gaat nooit naar een lezer van Gold.
5. **De instelling kan een herstart van de kluis afdwingen.** Leg vast wie de herstart uitvoert, binnen welke tijd, en hoe de instelling dat controleert.
6. **Het beheer van de kluis is een aparte rol.** De auditlog staat buiten het bereik van de beheerder, en een wijziging of export van de sleutel geeft een melding.
7. **Alle verkeer met de kluizen loopt via TLS.** De pipeline stuurt leesbare waarden naar OpenBao.
8. **De kluis heeft een herstartbeleid en bewaking.**
9. **Elke omgeving heeft een eigen sleutel.** Met een gedeelde sleutel zijn omgevingen aan elkaar te koppelen.
10. **De Kafka-topics zijn afgeschermd en hebben een bewaartermijn.** Alleen de connector en de lezer die Brons vult, kunnen erbij. Met een termijn is Brons niet meer volledig uit de topics te herbouwen en heeft een back-up nodig.
11. **Oude snapshots verlopen en hun bestanden zijn gewist.** Pas daarna is een rotatie klaar. Verhoog dan ook de laagste toegestane sleutelversie.

Twee voorwaarden gelden alleen bij pseudonimiseren in dlt:

- Rotatie is gepland als volledige nieuwe laadbeurt.
- De toestand van dlt is afgeschermd voor lezers van Brons.

## Valkuilen

- De catalogus van DuckLake bewaart per kolom de laagste en hoogste waarde. Een splitsing binnen één catalogus lekt daardoor bronwaarden.
- dlt bewaart met de standaardinstelling een hash zonder sleutel van bronrijen. Daaruit kwam in 1,0 seconde een echt personeelsnummer terug. `range_start="open"` voorkomt de hash. De nieuwste echte `mutatiedatum` blijft in de toestand staan. Verzuim schuift in die variant hele weken op, en met die datum waren in de spike de echte verzuimdatums van één persoon terug te rekenen.
- Direct na het intrekken van het token waarmee de kluis zich bij de klantkluis ontsluit, gaf de kluis nog HMAC's. Pas na een herstart stopte dat.
- De beheerder van de kluis kan de sleutel exporteerbaar maken, en dat is niet terug te draaien.
- De kluis stopt als hij start terwijl de klantkluis nog verzegeld is. Zonder herstartbeleid blijft hij dan gestopt.
- De topics `hr-cdc.public.*` hebben `retention.ms=-1` en bewaren leesbare waarden (`deploy/docker/kafka-init.sh`).
- Het exacte `modified_at` is een verborgen sleutel, want het was in de demobron uniek per medewerker en per contract. Dat geldt ook voor `max_modified_at` in een goud-event. Afronden op een datum verkleint het risico en neemt het niet weg, want de datum was nog uniek voor 149 van de 200 medewerkers.
- OpenBao meldt een fout in één waarde van een lijst bij het resultaat van die waarde. De pipeline moet dus elk resultaat controleren.
- De exacte `mutatiedatum` van verzuim staat in `hr_absence_identity`. In een echte bron ligt die vaak op de dag van de ziekmelding, en dan verraadt ze de begindatum. Wie ook `sensitive` leest, vindt daar het pseudoniem van de persoon.
- De naam van een afdeling staat naast het pseudoniem van de leidinggevende. Wie weet wie een afdeling leidt, kent daarmee het pseudoniem van die persoon.
- Een run die tussen twee catalogi stopt, kan delen uit verschillende runs koppelen. De bouw heeft een gedeeld run-id nodig.

## Niet getest

- Een HSM, en de KMS van een cloud.
- Een eigen HMAC-sleutel van de instelling.
- TLS tussen de pipeline en de kluizen.
- Hoge beschikbaarheid, back-up en herstel van OpenBao.
- Kafka zelf, met de rechten op de topics en de connector.
- De scheiding tussen de lezers van `identity` en `sensitive`, want hun leesrollen deelden een wachtwoord.
- Een HMAC-recht dat alleen de sleuteltaak heeft, want één runner deed al het werk.
- Rechten op S3, want de databestanden stonden in lokale mappen.
- Rotatie bij CDC.
- De splitsing op Iceberg.
- De volumes van een echte instelling.

## O, T en A

Productie levert geen gegevens aan de ontwikkel-, test- en acceptatieomgeving, dus daar valt niets te pseudonimiseren.
O en T gebruiken een kleine synthetische bron.
A gebruikt simulatiedata die er realistisch uitziet, en die staat nog open in [#430](https://github.com/ceferonl/polder/issues/430).
Vraagt een instelling toch om echte patronen in A, dan krijgt A een extract dat vóór de bron van A al gepseudonimiseerd is.
Dat is niet getest.

## Herhalen

De code staat in `spikes/openbao-pseudonimisering/`, als los Compose-project zonder gepubliceerde poorten.

| Recept | Wat het doet |
|---|---|
| `just spike-openbao-run` | Test de HMAC, de variant in dlt en de klantkluis |
| `just spike-pseudo-split-run` | Test de splitsing voor batch en CDC |
| `just spike-openbao-down` | Verwijdert de containers, de volumes, de logs en de secrets van de spike |

De eerste twee recepten beginnen met lege volumes, loggen per uitkomst een regel `RESULT` en stoppen met een foutcode als een test faalt.
