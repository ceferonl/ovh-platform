# Randgevallen in zilver (#74)

Datum: 22 december 2026.
Issue: #74.
Hoort bij: [pad A](2026-12-19-pad-a-srdp-hhs-hr-design.md), §3 Datamodel, §4 Componenten en §5 Foutafhandeling.
Regelnummers gelden voor commit `71a71fd`.
`silver.py`, `gold.py`, `platinum.py` en `quarantine.py` staan in `projects/hhs-hr/src/etl/`.
De testbestanden staan in `tests/projects/hhs_hr/etl/`.

## 1. Doel

Zilver geeft op vier randgevallen een verkeerde, toevallige of onzichtbare uitkomst.
Deze spec legt per randgeval het gewenste gedrag vast.
De seed en de seed-commando's raken geen van de vier, dus de demo-uitkomsten blijven gelijk.

## 2. Uitgangspunt

De maintainer besloot op 22 december 2026 over punt 1.
Zilver toetst elke contractversie aan de referentie (persoon en organisatieonderdeel) die gold op haar eigen `mutatiedatum`.
Deze spec werkt dat besluit uit en heropent het niet.

## 3. Huidig gedrag

Een proefje met de seed en de huidige functies laat de fouten zien.
Contract `100042-1` heeft daarin een oude versie met kostenplaats `4110`.
Afdeling `TEC-ICT` wisselt op 10 december naar kostenplaats `4999`, en het contract volgt op 11 december.

| Situatie | Uitkomst nu | Oorzaak |
|:---|:---|:---|
| De afdeling wisselt van kostenplaats en het contract volgt. | Van de twee contractversies is er één geldig en geen enkele afgekeurd. De oude versie is uit goud verdwenen. | `clean_employments` toetst aan de laatste eenheidsversie (`silver.py:244`, `:253`), en `split_latest` keurt alleen de laatste contractversie zichtbaar af (`silver.py:83-84`). |
| De afdeling wisselt van kostenplaats en het contract verandert niet. | Het ongewijzigde contract wordt `cost_centre_unknown`. | Dezelfde toets aan de laatste stand. |
| Twee geldige eenheidsversies hebben dezelfde `mutatiedatum`. | De uitkomst hangt af van de rijvolgorde. Omkeren van de bronsrijen verandert het aantal geldige contractversies van 1 naar 0. | `latest_versions` sorteert alleen op `modified_at` (`silver.py:244`), en de zilverkolommen bevatten geen laadkolom (`silver.py:209-227`). |
| Een naam heeft hoofdletters of een klein tussenvoegsel in het midden. | "McDonald" wordt "Mcdonald" en "Jansen-de Vries" wordt "Jansen-De Vries". | `to_titlecase` draait op elke naam (`silver.py:136`, `:138`). |

## 4. Ontwerp

### 4.1 De referentie op de eigen `mutatiedatum`

Elke geldige eenheidsversie krijgt een halfopen geldigheidsinterval, met dezelfde definitie als in goud.
Het begin is de eigen `modified_at` en telt mee.
Het einde is de `modified_at` van de volgende geldige versie en telt niet mee.
De eerste geldige versie geldt ook voor alle tijdstippen ervoor.

Een contractversie op tijdstip `t` gebruikt de eenheidsversies waarvan het interval `t` bevat.
De regels in `clean_employments` (`silver.py:263-279`) houden hun naam en volgorde en krijgen deze betekenis.

| Regel | Geschonden als |
|:---|:---|
| `person_unknown` | de persoon geen enkele geldige versie heeft. |
| `organisation_not_department` | de eenheid geen geldige versie heeft, of haar versie op `t` niet het type `department` heeft. |
| `cost_centre_unknown` | de kostenplaats gevuld is en geen enkele eenheidsversie op `t` die kostenplaats draagt. |

De persoonsregel heeft geen interval nodig.
Zilver toetst bij een persoon alleen het bestaan en geen kenmerk.
Omdat de eerste geldige versie ook voor eerdere tijdstippen geldt, heeft elke persoon met een geldige versie op elk tijdstip een referentie.
De uitkomst van `person_unknown` is daardoor gelijk aan de huidige, en de aanroep van `latest_versions` op `silver.py:243` vervalt.

**Nog geen geldige referentie op die datum.**
De eerste geldige versie geldt met terugwerkende kracht.
De `mutatiedatum` is het tijdstip van de laatste wijziging en zegt niets over het ontstaan van de rij.
De bron heeft geen ontstaansdatum (`projects/hhs-hr/src/seed/source.py:20-50`), en de eerste load levert alleen de stand van dat moment.
Een contract dat ouder is dan de laatste wijziging van zijn afdeling is dus normaal.

De seed bevestigt dat, omdat hij elke `mutatiedatum` onafhankelijk trekt (`projects/hhs-hr/src/seed/generate.py:133-136`, `:145`, `:174`, `:277`).
Van de 212 contracten zijn er 132 ouder dan hun afdeling, 89 ouder dan hun medewerker en 133 ouder dan de eenheid van hun kostenplaats.
Een strenge regel zou 145 van de 212 geldige contracten afkeuren.
In de seed vallen geen `mutatiedatum` van een contract en die van zijn afdeling of medewerker samen.
Gelijke tijdstippen kunnen buiten de seed voorkomen, en dan geldt de eenheidsversie van dat tijdstip al.

Heeft een eenheid of persoon helemaal geen geldige versie, dan keurt zilver de contractversie af met `organisation_not_department` of `person_unknown`.
Zodra de eerste geldige versie binnenkomt, worden die contractversies bij de volgende run vanzelf geldig.

**De referentie was er wel en wordt later ongeldig.**
Een ongeldige versie beëindigt het interval van de vorige geldige versie niet.
De laatste geldige versie blijft de referentie tot er een nieuwe geldige versie is.
Dat is hetzelfde gedrag als goud, dat alleen op geldige versies bouwt (pad A §3).
De fout is zichtbaar bij de persoon of eenheid zelf, in haar eigen quarantainetabel.

**De referentie wijzigt later.**
Een latere wijziging van type of kostenplaats verandert het oordeel over een oudere contractversie niet.
Dat heeft twee gevolgen, die `docs/reference/hr-model.md` moet noemen.

- Een ongewijzigd contract gaat niet meer naar quarantaine als zijn afdeling later een faculteit wordt of een andere kostenplaats krijgt.
- Een contractversie die op haar eigen datum fout was, blijft afgekeurd als alleen de afdeling later herstelt. Herstel vraagt dan een nieuwe versie van het contract in de bron.

### 4.2 Bouwstenen

`add_validity` staat nu in `gold.py:65-82` en levert precies deze intervallen.
De functie verhuist naar `silver.py`, naast `latest_versions`, en goud importeert haar daarvandaan.
Zo hebben zilver en goud één definitie van geldigheid.
Goud importeert al uit zilver (`gold.py:11`), dus er ontstaat geen kringverwijzing.

`clean_employments` berekent de intervallen één keer met `add_validity(organisations, "organisationId")` en maakt `valid_from` van de eerste versie per eenheid leeg.
Eén hulpfunctie koppelt de contractversies op code aan de intervallen en geeft per bronsrij of er een treffer is.
`clean_employments` gebruikt die functie twee keer, voor de afdelingen en voor de kostenplaatsen.
De koppeling mag de rijen niet vermenigvuldigen, dus de uitkomst is een booleaanse kolom per `_dlt_id`.

### 4.3 Tie-break bij een gelijke `mutatiedatum`

`silver.hr_person`, `silver.hr_organisation` en `silver.hr_employment` krijgen achteraan de kolommen `_dlt_load_id` en `_dlt_id` uit brons.
De volgorde van geldige versies wordt `modified_at`, dan `_dlt_load_id`, dan `_dlt_id`.
Dat is dezelfde volgorde als `VERSION_ORDER` voor bronsversies (`silver.py:13`).
Bij een gelijke `mutatiedatum` wint dus de laatst geladen versie.

`add_validity` sorteert eerst op deze volgorde en houdt daarna per sleutel en `modified_at` de laatste rij.
Nu houdt de functie de laatste rij in aanleveringsvolgorde (`gold.py:77`).
De twee aanroepen van `latest_versions` in goud gebruiken dezelfde volgorde (`gold.py:99`, `:184`).
Zonder die stap kan goud een andere eenheidsversie kiezen dan de versie waaraan zilver het contract toetste.
De builders in goud nemen de twee kolommen mee tot en met `add_validity`.
De goudkolommen en de ODCS-kolomlijsten veranderen niet.

### 4.4 Elke versie in precies één uitvoer

Na 4.1 verdwijnt er nog één soort rij zonder spoor.
Dat is een versie die op haar eigen datum fout was en waar een latere versie op volgde.
`split_latest` laat die rij uit beide uitvoeren weg (`silver.py:80-84`).

`silver.hr_<entiteit>_rejected` bevat voortaan elke versie die een regel schendt.
Een nieuwe booleaanse kolom `superseded` is waar als de sleutel een latere versie heeft in `VERSION_ORDER`.
Een rij zonder sleutel heeft altijd `superseded = false`, want geen latere versie kan haar vervangen.
Het aantal rijen in de geldige plus de afgekeurde uitvoer is daarmee gelijk aan het aantal bronsrijen.

De quarantaine verandert niet van betekenis.
Pad A §3 laat alleen de laatste versie bepalen of een record nu is afgekeurd.
De quarantaine-asset houdt daarom alleen de rijen met `superseded = false` en laat de kolom weg, voordat ze `run_id` toevoegt (`quarantine.py:68`).
Na `fix-bad` is `quarantine.hr_employment` dus leeg en slaagt de check, terwijl `silver.hr_employment_rejected` de drie oude foute versies met `superseded = true` bewaart.

De metadata `rejected` van de zilver-asset (`silver.py:325`) telt alleen de rijen met `superseded = false`, zodat het getal gelijk blijft aan dat van de quarantaine.
De metadata `superseded` telt de andere afgekeurde rijen.

De splitsing is gedeeld (`silver.py:120`), dus dit geldt voor personen, eenheden en contracten.

### 4.5 Titlecase

Zilver zet een voornaam of achternaam alleen om als de geschoonde waarde gelijk is aan haar eigen hoofdlettervorm.
Elke andere waarde blijft staan zoals de bron haar schreef, op de spaties aan de randen na.

| Bron | Zilver |
|:---|:---|
| `McDonald` | `McDonald` |
| `Jansen-de Vries` | `Jansen-de Vries` |
| `'t Hart` | `'t Hart` |
| `GERVAIS` | `Gervais` |
| `O'NEILL` | `O'Neill` |
| `JANSEN-DE VRIES` | `Jansen-De Vries` |
| `anna` | `anna` |

De uitkomsten komen uit een proefje met de Polars-versie uit `uv.lock`.
Bij `JANSEN-DE VRIES` is de oorspronkelijke schrijfwijze niet meer af te leiden, en zilver krijgt geen lijst met tussenvoegsels.
Het veld `tussenvoegsel` houdt zijn eigen regel met kleine letters (`silver.py:137`).
Een voornaam in kleine letters krijgt geen hoofdletter meer, anders dan nu.
In de seed verandert geen enkele naam door deze regel.

### 4.6 `parent_unknown` gaat naar de boomregels

Deze spec wijzigt `parent_unknown` niet.
De regel blijft elke `org_unit_id` uit brons accepteren (`silver.py:191`, `:199`).
De strengere regel hoort in een later issue, samen met "precies één eenheid zonder parent" en "geen cycli".

De reden is dat de strengere regel doorwerkt in de hele boom.
Een eenheid die `parent_unknown` krijgt, is zelf geen geldige parent meer voor haar kinderen.
In een proefje met een lege kostenplaats bij `DH` houdt de doorwerkende regel 0 van de 21 eenheden en 0 van de 212 contracten over.
Nu blijven in dat geval 20 eenheden en 210 contracten geldig.
Eén foute bronrij zou goud dan leegmaken, terwijl pad A §5 zegt dat ongeldige bronrijen de keten niet stoppen.
Een regel zonder doorwerking laat bij de kleinkinderen alsnog een verwijzing naar een ontbrekende eenheid staan.
De keuze tussen die twee vraagt een ontwerp voor de hele boom.

Tot dat issue klaar is, geldt het volgende bij een parent zonder geldige versie.

- De parent zelf staat in `quarantine.hr_organisation` en de check meldt `WARN`.
- Goud geeft de kinderen een lege `parent_org_unit_id`, omdat de join op geldige eenheden niets vindt (`gold.py:145-149`).
- Platinum heeft geen rij voor de parent, dus het totaal van dat niveau ontbreekt.

De situatie vraagt een eenheid die nooit een geldige versie had.
De seed heeft die niet, want alle 21 eenheden zijn geldig.

De uitvoerder maakt het vervolgissue "Zilver: boomregels voor organisatieonderdelen" en zet de reden hierboven in een comment op #74.
Het vierde acceptatiecriterium staat die route toe.

## 5. Effect op goud en platinum

| Onderdeel | Effect |
|:---|:---|
| SCD2 van contracten | Een oude contractversie die op haar eigen datum geldig was, blijft in `gold.hr_contract` staan en sluit aan op de volgende versie. In het proefje van §3 geeft goud nu één rij en in het nieuwe ontwerp twee, met `4110` en `4999`. |
| Kostenplaats zonder waarde | Ongewijzigd. Goud vult een lege kostenplaats uit de huidige versie van de eenheid, op elke rij (`gold.py:184-196`, `docs/reference/hr-model.md:170`). Een ongewijzigd contract zonder kostenplaats volgt zo de huidige kostenplaats van zijn afdeling. Rekenen met de `mutatiedatum` van het contract zou de huidige rij een verouderde kostenplaats geven. |
| Leidinggevende en primaire eenheid | Ongewijzigd. Beide staan alleen op de huidige rij en horen bij de huidige stand (`gold.py:261`, `:317`). |
| Contract bij een eenheid die geen afdeling meer is | Nieuw mogelijk op de huidige rij. `org_unit_id` wijst dan naar een bestaande eenheid met een ander type. |
| `platinum.fte_per_ou` | De code verandert niet. Platinum telt huidige contracten en rolt op via de huidige eenheden, ongeacht het type (`platinum.py:59-69`). Een contract uit de vorige rij telt mee bij die eenheid en haar bovenliggende eenheden. |

Goud en platinum blijven dus met de laatste stand rekenen voor alles wat de huidige situatie beschrijft.
Alleen het oordeel of een contractversie geldig is, kijkt naar haar eigen datum.

## 6. Wijzigingen per bestand

| Bestand | Wijziging |
|:---|:---|
| `silver.py` | Intervallen en de twee regels (4.1, 4.2), laadkolommen (4.3), `superseded` en metadata (4.4), naamregel (4.5). |
| `gold.py` | `add_validity` importeren, laadkolommen meenemen en de volledige volgorde gebruiken (4.3). |
| `quarantine.py` | Alleen rijen met `superseded = false`, zonder die kolom (4.4). |
| `projects/hhs-hr/contracts/hr_contract.yaml:54` | De omschrijving van `org_unit_id` zegt dat de eenheid op de wijzigingstijd van de versie het type `department` had. |
| `docs/reference/hr-model.md` | Regel 58 volgt de naamregel. Regels 95 tot en met 97 volgen 4.1. Regels 247 tot en met 251 beschrijven de gekozen semantiek met terugwerkende eerste versie, en het open punt vervalt. Regels 254 tot en met 256 en 263 volgen 4.4. Regel 258 noemt het vervolgissue. De laadkolommen in zilver en de tie-break staan erbij. |

`platinum.py`, `rules.py`, `ingest.py` en de seed veranderen niet.
Er is geen migratie, want elke run berekent zilver, goud en platinum opnieuw uit brons (pad A §3).

## 7. Tests

### 7.1 Acceptatiecriteria

| Criterium van #74 | Bewijs |
|:---|:---|
| De gekozen semantiek staat in het issue of de PR, en `hr-model.md` heeft geen open punt meer. | Het besluit staat in het comment op #74. De reviewer leest de regels in `hr-model.md` na. `test_contract_uses_unit_of_own_date` in `test_silver.py` bewijst het gedrag: beide contractversies uit §3 zijn geldig. |
| "McDonald" en "Jansen-de Vries" blijven gelijk en "GERVAIS" wordt "Gervais". | `test_only_upper_case_names_are_titled` in `test_silver.py`, via `clean_persons`. |
| Twee geldige eenheidsversies met dezelfde `mutatiedatum` geven deterministisch dezelfde referentie. | `test_unit_tie_uses_latest_load` in `test_silver.py`. De test draait de eenheden in beide rijvolgordes en verwacht de kostenplaats van de hoogste `_dlt_load_id`. |
| Een parent zonder geldige versie geeft `parent_unknown`, of het issue noemt waarom dat later komt. | Geen test. Het comment op #74 noemt de reden uit 4.6 en verwijst naar het vervolgissue. |

### 7.2 Overige nieuwe tests

| Test | Bewijst |
|:---|:---|
| `test_first_unit_version_reaches_back` (`test_silver.py`) | Een contractversie van vóór de eerste eenheidsversie is geldig. |
| `test_unit_change_applies_from_its_date` (`test_silver.py`) | Wordt de afdeling een faculteit, dan is een contractversie van daarvoor geldig en een versie op of na dat tijdstip `organisation_not_department`. |
| `test_invalid_unit_version_keeps_reference` (`test_silver.py`) | Een latere ongeldige eenheidsversie verandert het oordeel over contracten niet. |
| `test_unit_without_valid_version_rejects` (`test_silver.py`) | Een contract bij een eenheid zonder geldige versie wordt afgekeurd. |
| `test_every_version_has_one_output` (`test_silver.py`) | Geldig plus afgekeurd bevat elke `_dlt_id` uit brons precies één keer, met een vervangen foute versie in de invoer. |
| `test_history_survives_unit_change` (`test_gold.py`) | `build_contracts` geeft twee aansluitende rijen voor het geval uit §3. |
| `test_gold_tie_uses_latest_load` (`test_gold.py`) | De huidige eenheidsrij en de terugval op de kostenplaats volgen de hoogste `_dlt_load_id`, in beide rijvolgordes. |
| `test_quarantine_skips_superseded` (`test_quarantine.py`) | De quarantaine bevat alleen rijen met `superseded = false` en heeft die kolom niet. |

De geldige uitvoer bevat voor `test_every_version_has_one_output` de kolom `_dlt_id`, dankzij 4.3.

### 7.3 Bestaande tests

De aantallen van de seed blijven 212 contracten, 200 medewerkers en 21 eenheden, zonder afgekeurde rijen.
Ook de 215 geldige contracten na `fix-bad` blijven gelijk.

Een prototype van 4.1 tot en met 4.5, zonder de wijziging in `quarantine.py`, draaide tegen de bestaande tests in een tijdelijke map.
Twaalf tests vragen een aanpassing, en geen daarvan door een ander aantal geldige rijen.

- Zes tests vergelijken de zilverkolommen en krijgen de twee laadkolommen erbij: de seed- en leeg-testen per entiteit in `test_silver.py`. De leeg-testen van eenheden en contracten krijgen ook `superseded` in hun afgekeurde kolommen.
- `test_rejected_keeps_raw_bronze_row` en `test_rejected_contract_keeps_raw_values` krijgen de kolom `superseded` erbij.
- `test_later_valid_version_clears_rejection` en `test_fixed_contracts_replace_injected` verwachten nu geen afgekeurde rijen en verwachten straks alleen rijen met `superseded = true`.
- `test_validity_links_versions` en `test_validity_drops_duplicate_versions` krijgen laadkolommen in hun invoer.

Een dertiende test vraagt Docker en is alleen op de code beoordeeld.
`test_fix_bad_empties_rejected` (`test_silver_assets.py:43-53`) verwacht 0 rijen in `silver.hr_employment_rejected` en moet straks 0 rijen met `superseded = false` en 3 met `superseded = true` verwachten.

Zonder wijzigingen slaagden op deze Mac 134 tests uit `tests/projects/hhs_hr/etl` en `tests/projects/hhs_hr/contracts`.
Eén test faalde al op `71a71fd`: `test_sensor_logs_succeeded_run` in `test_orchestration.py`, die buiten dit issue valt.
De 18 tests die Docker nodig hebben zijn overgeslagen, dus de keten tegen Postgres en DuckLake is niet bewezen.
De uitvoerder laat die tests in CI draaien.

## 8. Zelf gekozen

| # | Keuze | Reden |
|:---|:---|:---|
| Z1 | De eerste geldige versie van een eenheid geldt ook voor eerdere tijdstippen. | De bron kent geen ontstaansdatum, en een strenge regel keurt 145 van de 212 seedcontracten af. |
| Z2 | Een ongeldige eenheidsversie beëindigt de vorige geldige versie niet. | Goud rekent al zo, en de fout staat al in de quarantaine van de eenheid. |
| Z3 | De tie-break gebruikt `_dlt_load_id` en `_dlt_id` als extra zilverkolommen. | De leesvolgorde uit DuckLake is geen afspraak, en deze volgorde bestaat al voor brons. |
| Z4 | Goud gebruikt dezelfde tie-break. | Anders kiest goud mogelijk een andere eenheidsversie dan zilver. |
| Z5 | Alle foute versies staan in `silver.hr_<entiteit>_rejected`, met `superseded`. De quarantaine blijft gelijk. | Zo heeft elke rij een spoor en blijft stap 4 van het demoscript kloppen. |
| Z6 | De terugval op de kostenplaats, de leidinggevende en platinum blijven op de huidige stand. | Zij beschrijven de huidige situatie, en P7 legde dat vast in `hr-model.md`. |
| Z7 | Zilver herstelt geen tussenvoegsels in namen die geheel in hoofdletters staan. | Het issue vraagt het niet, en een lijst met tussenvoegsels blijft gokwerk. |
| Z8 | `parent_unknown` gaat naar een issue met de boomregels. | Eén fout in de topeenheid zou anders goud leegmaken. |

## 9. Buiten scope

- De boomregels zelf, dus één topeenheid, geen cycli en geen parent zonder geldige versie.
- Goudkolommen die per tijdvak met de eenheidsversie van dat tijdvak rekenen.
- Een replay van afgekeurde rijen, want herstel loopt via de bron (pad A §4).

## 10. Open vragen

Geen.
