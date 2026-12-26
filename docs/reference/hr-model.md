# HR-model voor het platform

Dit bestand is een uittreksel van het HR-gold-model in de ceda-plus-notities.
Het bevat alleen wat de bouw van brons, zilver en goud stuurt (spec:82).
Een spec-regel staat als `spec:<regel>` en verwijst naar `docs/specs/2026-12-19-pad-a-srdp-hhs-hr-design.md`.
Een verwijzing als "HR-gold-model §4.1" noemt een sectie van het HR-gold-model.
Waar de spec en het HR-gold-model verschillen, geldt de spec.
Dat staat dan bij de regel.
De namen zijn v6-namen (`email`, `activeEnrolment`, `Organisation`, spec:23).
De OEAPI-vorm van de uitvoer staat in `oeapi-mapping.md`.
Een kolomnaam die de spec nog niet vastlegt, staat als "volgt in P<n>", met het pakketnummer uit spec §7 (spec:143-172).

## Lagen

De laagnamen en de tabelnamen volgen B6 (spec:24).
Een tabel heet `hr_<entiteit>` in het schema van de laag, bijvoorbeeld `gold.hr_contract`.
De assetsleutel `["gold", "hr", "contract"]` van het HR-gold-model §1 wijkt daarvan af.
De spec gebruikt `["bronze", "hr_<entiteit>"]` (spec:101), dus de tabelnaam staat in de sleutel.
Elke laag gebruikt de tabelnamen `hr_<entiteit>` (spec:24).
Brons en quarantaine gebruiken de bronentiteit, zilver gebruikt `hr_person`, `hr_employment` en `hr_organisation`, en goud gebruikt `hr_employee`, `hr_contract` en `hr_organisation`.

| Laag | Inhoud | Bron |
|:---|:---|:---|
| `bronze` | Bronrecords zoals geleverd, append-only, met laadtijdstip en run-id. Dlt schrijft de laag, de IO-manager niet. | spec:85, B9 (spec:27) |
| `silver` | Getypeerd en geschoond, één rij per bronrecordversie. OEAPI-namen voor persoon en organisatie, eigen klasse `hr_employment` voor het dienstverband. | spec:86 |
| `gold` | Canoniek HR-model met HORA-termen, afleidingen en historie (SCD2). Eén ODCS-contract per tabel. | spec:87 |
| `platinum` | Dataproduct per vraag: actieve medewerkers en fte per organisatieonderdeel op een peildatum. | spec:88 |
| `quarantine` | Rijen waarvan de laatste versie is afgekeurd (`superseded = false`), met de regel en de run-id. | spec:92 |

De Nederlandse term en de definitie van een kolom staan in het ODCS-contract en niet in de kolomnaam (HR-gold-model §1).
Kolommen in goud krijgen Engelse snake_case (HR-gold-model §1).
Zilver, goud en platinum worden bij elke run volledig opnieuw berekend uit alle versies in brons (spec:90).

De Gold-ODS bewaart de huidige stand van goud in PostgreSQL.
De database heet `ods` en de tabellen heten `hr_organisation`, `hr_contract` en `hr_employee`.
De tabellen hebben dezelfde kolommen als goud, zonder de validiteitskolommen van de historie.
De asset `gold_ods` schrijft de drie tabellen in één transactie met de rol `ods_writer`.
De asset heeft een eigen IO-manager `gold_ods_postgres`, die niets opslaat en niets laadt.
De check `ods_matches_gold` vergelijkt per tabel het aantal rijen en een checksum met de huidige rijen in goud.
De OEAPI-router leest uit de ODS met de alleen-lezen rol `ods_reader` en niet meer uit DuckLake.

## Entiteiten

De bron heeft drie tabellen met elk een `mutatiedatum` als `timestamptz` (spec:84).
Het HR-gold-model §4.1 tot en met §4.3 koppelt elk bronveld aan zilver en goud.
De goudkolommen komen uit die secties.
Een zilverkolom in de tabellen hieronder draagt de OEAPI v6-naam (spec:86).
Persoon en organisatie houden de camelCase-namen van OEAPI v6, zoals `givenName` en `organisationId`.
Het dienstverband heeft geen OEAPI-object en gebruikt snake_case, zoals `employment_id` en `person_id`.
`primaryCode` is een struct met de velden `codeType` en `code`.
`otherCodes` is een lijst van zulke structs.
`ext` is een struct.
Bij een organisatieonderdeel heeft hij het veld `manager_person_id`.
`manager_person_id` bevat de medewerkercode uit `leidinggevende_id`.
`name` is een gewone string.
P11 bouwt de taallijst (`LanguageTypedString`) die OEAPI v6 voor `name` eist.

### EMPLOYEE (HORA: Medewerker)

Bron voor dit onderdeel is HR-gold-model §4.1 en spec:87.
Zilver is `silver.hr_person`, goud is `gold.hr_employee`.

| Bronveld | Zilver | Goud | Regel |
|:---|:---|:---|:---|
| `employee_id` | `primaryCode` en `personId` (een vaste uuid, afgeleid van het personeelsnummer, spec:23) | `employee_id` | Uniek en verplicht. Het is de businesssleutel. |
| `voornaam` | `givenName` | `given_name` | Spaties weg. Alleen een naam geheel in hoofdletters krijgt titlecase. Andere schrijfwijzen blijven staan. |
| `tussenvoegsel` | `surnamePrefix` | `surname_prefix` | Kleine letters. |
| `achternaam` | `surname` | `surname` | Verplicht. Alleen een naam geheel in hoofdletters krijgt titlecase. Andere schrijfwijzen blijven staan. |
| afgeleid | `displayName` | `display_name` | Voornaam, tussenvoegsel en achternaam achter elkaar. |
| `status` (`A`, `U`, `T`) | `employee_status_source` | `employment_status`, `employment_status_source` | `employment_status` is afgeleid uit de contracten op de huidige datum, `employment_status_source` bewaart de bronstatus. Een afwijking geeft een waarschuwing en geen quarantaine. |
| geen | geen | `primary_org_unit_id` | De eenheid van het actieve contract met de hoogste fte. Bij gelijke fte het vroegst gestarte, en daarna het laagste `contract_id`. |
| geen | geen | `manager_employee_id` | De leidinggevende van `primary_org_unit_id`. Is de medewerker daar zelf leidinggevende, dan die van de bovenliggende eenheid. |
| geen | geen | `first_start_date`, `last_end_date` | `first_start_date` is de vroegste startdatum. `last_end_date` is leeg als een huidig contract geen einddatum heeft, en anders de laatste einddatum. |
| `mutatiedatum` | `modified_at` | `modified_at`, `valid_from`, `valid_to`, `is_current` | Watermark voor het incrementeel laden. SCD2 in goud. |

Zilver zet `affiliations` altijd op `["employee"]` (HR-gold-model §3, `oeapi-mapping.md`).
`hr_employee.modified_at` is het maximum over de eigen versie en de versies van de contracten, in UTC (spec:87).
De goudkolommen komen uit HR-gold-model §4.1 en zijn met P7 vastgelegd in het ODCS-contract `projects/hr/contracts/hr_employee.yaml`.
`hr_employee.modified_at` heeft op elke rij van een medewerker dezelfde waarde.
De statuswaarden zijn `A` (actief contract op de peildatum), `T` (het huidige contract begint na de peildatum) en `U` (alle andere gevallen).
De check `employment_status_matches_source` op `gold.hr_employee` heeft de severity `WARN`.
De check telt de huidige rijen waarvan `employment_status` afwijkt van `employment_status_source` en schrijft dat aantal als metadata `mismatched`.
De check blokkeert niets.
De afleidingen `employment_status`, `primary_org_unit_id`, `manager_employee_id`, `first_start_date` en `last_end_date` staan alleen op de huidige rij.
Op een historierij zijn ze leeg.
De peildatum is de datum van de run in UTC.

Verschil met het HR-gold-model.
Het model zet `primaryCode` op codeType `x-employee_number` en noemt de status en de datums "niet passend" voor OEAPI (HR-gold-model §3).
De spec gebruikt codeType `identifier` voor `primaryCode` en vult `activeEnrolment` met `false` (spec:23).
Volg de spec.

### CONTRACT (HORA: Dienstbetrekking)

Bron voor dit onderdeel is HR-gold-model §4.2 en spec:87.
Zilver is `silver.hr_employment`, een eigen klasse (spec:86).
OEAPI heeft geen object voor het dienstverband (spec:23, HR-gold-model §3).
Goud is `gold.hr_contract`.

| Bronveld | Zilver | Goud | Regel |
|:---|:---|:---|:---|
| `contract_id` | `employment_id` | `contract_id` | Uniek. Vorm `<employee_id>-<volgnummer>`. |
| `employee_id` | `person_id` | `employee_id` | Verplicht. Moet voorkomen in `hr_person`, met een geldige versie op de `mutatiedatum` van het contract. |
| `org_unit_id` | `organisation_id` | `org_unit_id` | De eenheid moet op de `mutatiedatum` van het contract van het type `department` zijn. |
| `kostenplaats` | `cost_centre_code` | `cost_centre_code` | Moet op de `mutatiedatum` van het contract bij een bestaand organisatieonderdeel horen. Leeg betekent de kostenplaats van de eenheid (spec:87). Goud vult dat in met de kostenplaats uit de huidige versie van de eenheid. |
| `contracttype` (`V`, `T`, `vast`, `tijdelijk`) | `employment_type` | `contract_type` | Waarden `permanent` of `temporary_fixed`. Bij `temporary_fixed` is een einddatum verplicht. |
| `fte` | `fte` | `fte` | Verplicht, met 0 < fte ≤ 1,2. Dit is de contractuele fte. |
| geen | `fte_total` | `fte_total` | In de demo gelijk aan `fte` (spec:87). |
| geen | `employer_id` | `employer_id`, `employer_name` | Eén werkgever, `employer_id` is `DH` en `employer_name` is "Demo Hogeschool". Beide zijn vaste waarden (spec:87). |
| `startdatum` | `start_date` | `start_date` | Verplicht. |
| `einddatum` | `end_date` | `end_date` | Leeg of ≥ `start_date`. De einddatum telt mee. |
| `mutatiedatum` | `modified_at` | `modified_at`, `valid_from`, `valid_to`, `is_current` | SCD2 in goud. |

Goud slaat geen actief-vlag op, want actief hangt af van de peildatum (HR-gold-model §4.2).
De codes `permanent` en `temporary_fixed` komen uit HR Open 4.5 `workTermTypeCode` (HR-gold-model §4.2).
Het label in het ODCS-contract is "vast (onbepaalde tijd)" of "tijdelijk (bepaalde tijd)" (HR-gold-model §4.2).
De bron heeft per contract één rij met de huidige fte, afdeling en kostenplaats.
HR2Day heeft meer periode-records per contract (zie "HR2Day als bron").
De demo bouwt `gold.hr_contract_period` niet, want de spec noemt die tabel niet (spec:87, HR-gold-model §4.2).

### ORGANISATION_UNIT (HORA: Organisatieonderdeel)

Bron voor dit onderdeel is HR-gold-model §4.3 en spec:86.
Zilver is `silver.hr_organisation`, goud is `gold.hr_organisation`.

| Bronveld | Zilver | Goud | Regel |
|:---|:---|:---|:---|
| `org_unit_id` | `organisationId` en `primaryCode` | `org_unit_id` | Uniek. `organisationId` is een vaste uuid, afgeleid van de code (`oeapi-mapping.md`). |
| `naam` | `name` | `name` | Verplicht. |
| `afkorting` | `shortName` | `short_name` | Optioneel. |
| `parent_id` | `parentId` | `parent_org_unit_id` | Precies één eenheid zonder parent. Geen cycli. Zilver toetst met `parent_unknown` of de parent een geldige eenheid is. Goud toetst de boomregels met de check `organisation_tree_is_valid`. `parentId` is een vaste uuid, afgeleid van de code (`oeapi-mapping.md`). |
| `type` | `organisationType` | `org_unit_type`, `hierarchy_level` | `hierarchy_level` is 0 voor `root`, 1 voor `faculty` en 2 voor `department`. |
| `kostenplaats` | `otherCodes` | `cost_centre_code` | Uniek per eenheid. De spec noemt `otherCodes` voor zilver (spec:86). |
| `leidinggevende_id` | `ext`, veld `manager_person_id` | `manager_employee_id` | Moet voorkomen in `hr_person`. |
| geen | geen | `path` | Afgeleid uit de huidige versies van de eenheden. De keten van `short_name` van boven naar beneden, met `/` ertussen, bijvoorbeeld `DH/TEC/ICT`. Bij een lege `short_name` komt `org_unit_id` in de plaats. Staat op elke rij. |
| `mutatiedatum` | `modified_at` | `modified_at`, `valid_from`, `valid_to`, `is_current` | SCD2 in goud. |

Verschil met het HR-gold-model.
Het model noemt de codeType van de kostenplaats `x-kostenplaats` en de `organisation_type`-waarden `root`, `faculty` en `department` (HR-gold-model §4.3).
`oeapi-mapping.md` kiest `x-cost_centre` als demokeuze, omdat de codeType-lijst geen kostenplaatswaarde kent.
Volg `oeapi-mapping.md` voor de codeType en `oeapi-v6/source/enumerations/organisationType.yaml` voor de typewaarden.

### Platinum

Bron voor dit onderdeel is HR-gold-model §4.4 en spec:88.
Het HR-gold-model noemt de tabel `platinum.hr_headcount_fte_per_org_unit`.
De spec noemt het product `fte_per_ou` (spec:88, :94, :138).
Volg de spec voor de naam.
De tabel heet `platinum.fte_per_ou`.
De asset neemt de datum van vandaag in UTC als `reference_date`, net als de status in goud.

| Kolom | Definitie |
|:---|:---|
| `reference_date` | De peildatum is de datum van vandaag in UTC. |
| `org_unit_id`, `org_unit_name`, `hierarchy_level`, `parent_org_unit_id` | Uit `gold.hr_organisation`, de huidige versie. |
| `active_employees` | Het aantal verschillende `employee_id`'s met minstens één actief contract in deze eenheid of daaronder. |
| `total_fte` | De som van de `fte` over de actieve contracten in deze eenheid of daaronder. |

Een medewerker telt per eenheid één keer.
Op een hoger niveau telt het model verschillende personen.
Daardoor is de som van de afdelingen niet het totaal van de faculteit.
Bij fte is het totaal wel de som (HR-gold-model §4.4).
Het HR-gold-model noemt ook de optionele kolommen `active_employees_permanent` en `fte_permanent`.
De demo bouwt die kolommen niet.

Het HR-rapport en het Streamlit-dashboard lezen `platinum.fte_per_ou` (#145).
De totalen komen uit de wortelrij van de organisatie.
De vorige stand komt uit DuckLake time travel.
Het rapport zoekt de nieuwste eerdere snapshot van de tabel waarin `active_employees` of `total_fte` afwijkt, ten hoogste 144 versies terug.
Het kijkt alleen naar snapshots sinds het laatste aanmaken van het schema `platinum`, dus na `seed reset` begint het rapport schoon.
Platinum bewaart zelf geen historie, dus er komt geen extra tabel of asset voor de vorige stand.
Het [onderhoud van DuckLake](../06-deployment.md#ducklake-maintenance) bewaart de laatste 145 versies van `platinum.fte_per_ou`.
De vorige stand overleeft daardoor een opruiming.

## Historie en actief

Goud bewaart historie als SCD2 met `valid_from` en `valid_to` (spec:87).
De historie volgt uit de versies in brons.
Geen asset leest zijn eigen eerdere output (spec:90).
Goud bouwt SCD2 alleen uit geldige versies (spec:91).

Het interval is halfopen.
`valid_from` is de `modified_at` van de versie.
`valid_to` is de `valid_from` van de volgende geldige versie van dezelfde sleutel, en leeg bij de laatste.
`is_current` is waar als `valid_to` leeg is.
Twee versies met dezelfde sleutel en dezelfde `modified_at` worden één rij.
`path` en de terugval op de kostenplaats komen uit de huidige versie van de eenheid, op elke rij.
De leidinggevende van een medewerker is die van de primaire eenheid.
Is de medewerker daar zelf leidinggevende, dan is het de leidinggevende van de bovenliggende eenheid, een niveau omhoog.
De ODCS-contracten (versie 3.2.0) staan in `projects/hr/contracts/`, één per goudtabel.

Een contract is actief op een peildatum als aan drie voorwaarden voldaan is (HR-gold-model §4.4).

1. `start_date` ≤ peildatum.
2. `end_date` is leeg of ≥ peildatum.
3. `fte` > 0.

De einddatum telt mee (`>=`), omdat HR2Day "tot en met" bedoelt (HR-gold-model §4.4).
De regel staat in de functie `is_active` in `hr_model/rules.py`, met de peildatum als parameter (spec:89).
Goud (status) en platinum roepen allebei die functie aan (spec:89).
De regel staat op één plaats, zodat goud en platinum niet uiteenlopen (spec:89).

### Pad D: CDC tot en met Gold

In pad D is `modified_at` het tijdstip van de wijziging in de bron.
Een UPDATE die `mutatiedatum` laat staan, geeft dus toch een nieuwe versie.
`valid_to` is het vroegste van de `valid_from` van de volgende geldige versie en het tijdstip van een DELETE.
Een sleutel zonder volgende versie en zonder DELETE blijft actueel.
`hr_employee.modified_at` neemt ook de `valid_to` van de contractversies mee, zodat een verwijderd contract de medewerker als gewijzigd toont.

| Gebeurtenis | Gevolg in Gold |
|:---|:---|
| UPDATE zonder nieuwe `mutatiedatum` | De vorige versie sluit, en er komt een nieuwe actuele versie. |
| DELETE | De actuele versie krijgt `valid_to` met het tijdstip van de DELETE, en de sleutel heeft geen actuele rij meer. |
| INSERT van dezelfde sleutel na een DELETE | Er komt een nieuwe actuele versie, en de historie toont het gat. |
| Ongeldige UPDATE | De laatste geldige versie blijft actueel. |
| Ongeldige UPDATE, daarna DELETE | De laatste geldige versie sluit op het tijdstip van de DELETE. |

De Silver-tabellen van pad D hebben geen kolomlineage, omdat `modified_at` uit het tijdstip van het event komt.
`quarantine.hr_employment` heeft in pad D ook geen kolomlineage, omdat de tabel twee bovenliggende tabellen heeft, namelijk `silver.hr_employment_rejected` en `silver.hr_employment_unlinked`.
`passthrough_lineage` in `src/srdp/lineage/columns.py` kent maar één bovenliggende tabel.

Pad D toetst de verwijzingen tussen contract, medewerker en eenheid in `silver.hr_employment_linked` en `silver.hr_employment_unlinked`.
Elke run beoordeelt alle versies opnieuw tegen de actuele stand.
De regels gelden in deze volgorde.

| Regel | Geschonden als |
|:---|:---|
| `person_unknown` | de medewerker geen enkele geldige versie heeft |
| `person_deleted` | de medewerker nu verwijderd is |
| `organisation_not_department` | de eenheid geen geldige versie heeft, of op het tijdstip van de contractversie geen afdeling is |
| `organisation_deleted` | de eenheid nu verwijderd is |
| `cost_centre_unknown` | een gevulde kostenplaats op dat tijdstip bij geen eenheid hoort |

Een contractversie van vóór de DELETE van haar medewerker of eenheid blijft als historie in Gold, en Gold sluit haar af op dat tijdstip.
Tegelijk staat het contract in `quarantine.hr_employment`, omdat de bron het nog steeds levert.
Een contractversie van na die DELETE komt niet in Gold.
Komt de medewerker of eenheid terug, dan verlaat het contract de quarantaine.
Een DELETE van de eenheid achter een afwijkende kostenplaats sluit het contract niet.

## Validatie en quarantaine

Bron voor dit onderdeel is HR-gold-model §5.

Van brons naar zilver gelden drie soorten controles.

- Datatypes, verplichte velden en codelijsten (`status`, `contracttype`).
- Standaardisatie van spaties, van namen geheel in hoofdletters en van `V` en `vast` naar `permanent`.
- Met echte HR2Day-data filtert zilver ook records met `IsDeleted = 1`.
  In brons blijven die staan voor de audit.

Een record dat een harde regel schendt, gaat naar `quarantine.hr_<entiteit>`.
Harde regels zijn de volgende.

- Een verplicht veld ontbreekt.
- De einddatum ligt vóór de startdatum.
- De kostenplaats is onbekend.
- De fte valt buiten het bereik.
- Een verwijzing klopt niet.

De rest van de keten loopt door (spec:122).
Een asset check met de severity `WARN` meldt het aantal (spec:103).
De alinea "Quarantaine (P6)" hieronder beschrijft de check.
Elke quarantainetabel bevat de afgekeurde rij, de regel en de run-id (spec:92).

De spec verfijnt het HR-gold-model op twee punten.
Zilver valideert elke bronversie, maar alleen de laatste versie per bedrijfssleutel bepaalt of een record nu is afgekeurd (spec:91).
De quarantainetabel wordt bij elke run opnieuw berekend en toont wat nu is afgekeurd (spec:92).
Een afgekeurde versie met een latere versie staat alleen in `silver.hr_<entiteit>_rejected`.
Herstel gebeurt in de bron en komt via de gewone run binnen.
Er is geen replay-job (spec:103).
Het HR-gold-model §6.4 spreekt van een "merge" in zilver.
De spec rekent zilver bij elke run opnieuw uit (spec:90), dus er is geen merge.

Regels in zilver (P5).

`etl/silver.py` evalueert de regels hieronder per bronversie, op de geschoonde waarden.
Een regel geeft de rij een afkeurreden.
Schendt een rij meer regels, dan krijgt ze de naam van de eerste regel in de volgorde van de tabel.
Een regel die door een lege waarde geen uitkomst geeft, telt als niet geschonden.

| Entiteit | Regels in volgorde |
|:---|:---|
| `hr_person` | `employee_id_missing`, `surname_missing`, `status_unknown` |
| `hr_organisation` | `org_unit_id_missing`, `name_missing`, `type_unknown`, `cost_centre_missing`, `parent_unknown`, `manager_unknown` |
| `hr_employment` | `contract_id_missing`, `person_unknown`, `organisation_not_department`, `contract_type_unknown`, `fte_missing`, `fte_out_of_range`, `start_date_missing`, `end_before_start`, `end_date_missing`, `cost_centre_unknown` |

De regels gaan zo om met lege waarden.

- Een lege of alleen-spaties-waarde wordt na het schonen `null`.
- Een lege `status` geeft `status_unknown`.
- Een lege `parent_id` is toegestaan, want zo is de topeenheid gemarkeerd.
- Een lege `leidinggevende_id` geeft `manager_unknown`, want het model eist een leidinggevende uit `hr_person`.
- Een lege `kostenplaats` bij een contract is geldig, en goud valt terug op de kostenplaats van de afdeling.
- Een lege `fte` geeft alleen `fte_missing`.
  `fte_out_of_range` beoordeelt dan niets.
- Een lege `einddatum` is geldig, behalve bij `temporary_fixed` (`end_date_missing`).

Zilver kiest de laatste versie per bedrijfssleutel op de geschoonde sleutel.
De volgorde is de hoogste `mutatiedatum`, dan de hoogste `_dlt_load_id`, dan de hoogste `_dlt_id`.
De `_dlt_load_id` breekt een gelijke stand tussen twee versies met dezelfde `mutatiedatum`.
Een rij met een lege bedrijfssleutel wordt altijd afgekeurd, want geen latere versie kan haar vervangen.
`silver.hr_person`, `silver.hr_organisation` en `silver.hr_employment` bewaren daarvoor de laadkolommen `_dlt_load_id` en `_dlt_id` uit brons, achteraan.
Geldige versies met dezelfde `mutatiedatum` krijgen in zilver en in goud dezelfde volgorde, namelijk `modified_at`, `_dlt_load_id` en `_dlt_id`.
Goud kiest zo dezelfde eenheidsversie als waaraan zilver het contract toetste.

Zilver toetst elke contractversie aan de referentie die gold op haar eigen `mutatiedatum`.
Een geldige versie van een persoon of eenheid geldt van haar eigen `mutatiedatum` (inclusief) tot de `mutatiedatum` van de volgende geldige versie (exclusief).
Dat is hetzelfde halfopen interval als de SCD2 in goud.
De eerste geldige versie geldt ook voor alle tijdstippen ervoor, want de bron heeft geen ontstaansdatum en een contract mag ouder zijn dan de laatste wijziging van zijn afdeling.
Een ongeldige versie beëindigt het interval van de vorige geldige versie niet.
De laatste geldige versie blijft de referentie tot er een nieuwe geldige versie komt, en de fout staat in de quarantaine van de persoon of eenheid zelf.
Heeft een persoon of eenheid helemaal geen geldige versie, dan geeft de contractversie `person_unknown` of `organisation_not_department`.
Zodra de eerste geldige versie binnenkomt, wordt die contractversie bij de volgende run geldig.
De regels `organisation_not_department` en `cost_centre_unknown` kijken naar de eenheidsversie op die `mutatiedatum`.
De regel `person_unknown` vraagt alleen dat de persoon een geldige versie heeft.

Een latere wijziging van de referentie verandert het oordeel over een oudere contractversie niet.
Dat heeft twee gevolgen.

- Een ongewijzigd contract gaat niet naar quarantaine als zijn afdeling later een faculteit wordt of een andere kostenplaats krijgt.
- Een contractversie die op haar eigen datum fout was, blijft afgekeurd als alleen de afdeling later herstelt.
  Herstel vraagt dan een nieuwe versie van het contract in de bron.

Goud en platinum rekenen voor alles wat de huidige situatie beschrijft met de laatste stand, zoals de terugval op de kostenplaats, de leidinggevende en de fte per eenheid.
`hr_employment.person_id` en `organisation_id` bevatten dezelfde uuid's als `personId` en `organisationId`.

`silver.hr_<entiteit>_rejected` bevat elke versie die een regel schendt.
De rij staat erin zoals brons haar leverde, met de ongeschoonde waarden en alle bronkolommen, plus de kolommen `rejection_rule` en `superseded`.
De kolom `superseded` is waar als de sleutel een latere versie heeft.
Een rij zonder sleutel heeft altijd `superseded = false`.
Geldig plus afgekeurd bevat zo elke bronsrij precies één keer.
De asset schrijft het aantal rijen met `superseded = false` als metadata `rejected` bij de afgekeurde output.
De metadata `superseded` telt de andere afgekeurde rijen.

De regel `parent_unknown` toetst de `parent_id` van een rij tegen de `org_unit_id`s van de versies die alle andere regels doorstaan.
De regel draait één keer en werkt niet door in de boom.
Een kind van een eenheid waarvan geen versie de andere regels doorstaat, wordt afgekeurd.
Faalt een eenheid alleen op `parent_unknown`, dan blijven haar kinderen geldig.
Een kleinkind toetst tegen dezelfde lijst van vóór die afkeuring en blijft geldig.
Een doorwerkende regel zou goud leeg maken bij één fout in de topeenheid.
Dat botst met pad A §5, waarin ongeldige bronrijen de keten niet stoppen.
Zilver houdt alle geldige versies van een eenheid, dus een foute nieuwe versie laat de oude versie geldig en de kinderen blijven staan.
Alleen een nieuwe tak waarvan de top nooit een versie had die de andere regels doorstaat, laat een verwijzing naar een ontbrekende eenheid over.
Dat geval is smal en zichtbaar in de quarantaine.

Goud is het canonieke model en toetst de boom als geheel.
De asset check `organisation_tree_is_valid` op `gold.hr_organisation` slaagt bij precies één eenheid zonder `parent_org_unit_id` en zonder cyclus.
De check heeft ernst `ERROR` en is niet blokkerend, zodat ongeldige bronrijen de keten niet stoppen.
De metadata `root_count` geeft het aantal eenheden zonder parent.
De metadata `cycle_units` geeft de eenheden in een cyclus, gescheiden door `, `.
Een eenheid waarvan de parent niet in zilver staat, krijgt in goud een lege `parent_org_unit_id` en telt mee als extra top.

Quarantaine (P6).

`etl/quarantine.py` maakt per entiteit (`person`, `organisation` en `employment`) de asset `quarantine.hr_<entiteit>` met `make_quarantine_asset` uit `src/srdp/quarantine.py`.
De asset leest `silver.hr_<entiteit>_rejected`, houdt alleen de rijen met `superseded = false`, laat die kolom weg en voegt de kolom `run_id` toe met de Dagster-run-id.
De IO-manager vervangt de tabel bij elke materialisatie.
De check `no_rejected_rows` heeft de severity `WARN` en faalt zodra de tabel rijen heeft.
De check blokkeert niets.
De asset `quarantine.hr_<entiteit>` en de check schrijven allebei het aantal rijen als metadata `rejected`.

Goud krijgt een ODCS-contract per tabel (`hr_employee`, `hr_contract`, `hr_organisation`) met `apiVersion: v3.2.0` (HR-gold-model §5, spec:87).
De contracten staan in `projects/hr/contracts/`.
Het contract gebruikt per tabel deze velden (HR-gold-model §5).

- `businessName` met de Nederlandse HORA-term, bijvoorbeeld "Dienstbetrekking".
- `synonyms` met `locale: nl`.
- `authoritativeDefinitions` met `url` en `type`.
- `classification` met de BIV als vrije tekst.
- `enum` met `value` en `label`.
- `relationships` met `to`.
- `quality` met `type: sql` en `query`, bijvoorbeeld `end_date >= start_date` en `fte` tussen 0 en 1,2.
- `transformSourceObjects` en `transformLogic` voor de herkomst per veld.

De BIV per goudtabel staat hieronder (HR-gold-model §5).
Het is de BIV van het HORA-object.
Bij verschil geldt de strengste.

| Tabel | HORA-object | BIV |
|:---|:---|:---|
| `gold.hr_employee` | Medewerker | m·h·h |
| `gold.hr_contract` | Dienstbetrekking | l·m·m |
| `gold.hr_organisation` | Organisatieonderdeel en Kostenplaats | l·m·l |

De CloudEvent `hr.gold.<entiteit>.updated` uit HR-gold-model §5 hoort bij de stretch S1 (spec:172).
De basisbouw maakt dat event niet.

## HR2Day als bron

De demobron is een relationele Postgres-database met fictieve data en geen HR2Day-API (HR-gold-model §4, spec:84).
De bronvelden in de demo volgen HR2Day.
Daardoor vervangt een volgende fase alleen de mapping van brons naar zilver (HR-gold-model §4).
Dit onderdeel vat samen wat de HR-gold-model §2.4 over HR2Day zegt.
Het bevat alleen feiten uit publiek toegankelijke documentatie.

**Wat HR2Day is.**
HR2Day is een Salesforce-platformapplicatie (HR-gold-model §2.4, [hr2day.com](https://www.hr2day.com/)).
Het eigen datamodel heet `hr2d__...` en gebruikt Salesforce-velden met dat voorvoegsel.

**Hoe de data beschikbaar is.**
De ontwikkelaarsdocumentatie staat op [HR2day Developer](https://hr2day-6087.my.site.com/hr2daydeveloper/s/).
Die site laadt alleen met JavaScript (HR-gold-model §2.4).
De documentatie zegt dat alle Salesforce REST-API-functionaliteit beschikbaar is voor het HR2day-datamodel.
Ophalen gaat met SOQL op `/services/data/vNN.0/query`, met OAuth2 client credentials op het MyDomain van de klant (HR-gold-model §2.4).
Een event-API geeft een bericht bij elke insert, update of delete van `employee`, `arbeidsrelatie` of `department`.
Een wijziging aan een afdeling geeft geen bericht voor de arbeidsrelatie.
Het afdelingsbericht is daarvoor apart.
De "HR Open Standard API" is een inkomende bulkstroom en dus niet geschikt om data op te halen.
De demo gebruikt geen van deze routes, want de bron is Postgres (spec:84).

**Generieke velden.**
Elk record heeft `CreatedDate` en `LastModifiedDate` in UTC.
Connectoren gebruiken ook `SystemModstamp` en `IsDeleted` (HR-gold-model §2.4).
De demo gebruikt `mutatiedatum` als watermark en laat die overeenkomen met `LastModifiedDate` (HR-gold-model §4.1).

**Arbeidsrelatie in drie niveaus** (HR-gold-model §2.4, officiële pagina over het datamodel).

1. De arbeidsrelatie heeft `hr2d__Volgnummer__c`, `Aanvang_arbrel__c` en `Einde_arbrel__c`.
   Wie na een onderbreking terugkomt, krijgt een nieuwe arbeidsrelatie.
2. Het contract binnen de arbeidsrelatie heeft `Contract_Volgnr__c`, `Contract_Aanvang__c` en `Contract_Einde__c`.
3. Het periode-record heeft `Geldig_van__c` en `Geldig_tot__c`.
   Hier betekent "tot" ook "tot en met".
   De records sluiten zonder gat en zonder overlap op elkaar aan.
   De laatste heeft een lege `Geldig_tot__c`.

Afdeling, kostenplaats, functie, deeltijdfactor en `UrenWeek__c` kunnen per periode verschillen.

**Velden per object** (HR-gold-model §2.4, nagekeken in [lib-go-hr2day](https://github.com/leapforce-dev/lib-go-hr2day) en [helloid-conn-prov-source-hr2day](https://github.com/tools4everbv/helloid-conn-prov-source-hr2day)).

| Object | Velden |
|:---|:---|
| employee | `EmplNr__c`, `FirstName__c`, `Prefix__c`, `Surname__c`, `Initials__c`, `HireDate__c`, `TerminationDate__c`, `DepartmentToday__c`, `JobToday__c`, `ArbeidsrelatieToday__c` |
| arbeidsrelatie | `Employee__c`, `Functie__c`, `Department__c`, `CostCenter__c`, `DeeltijdFactor__c`, `UrenWeek__c`, `Location__c` |
| department | `Description__c`, `Manager__c`, `ParentDept__c` |

De demo laadt het personeelsnummer, de naamdelen, de datums, de afdeling, de kostenplaats en de deeltijdfactor.
De demo laadt geen BSN, e-mailadres, salaris of schaal.
Het HR-gold-model §6 noemt de uitgangspunten "geen BSN, geboortedatum, adres of e-mailadres".

**Hoe HR2Day op brons landt.**
De demobron heeft drie tabellen met namen uit het usecase-document.
De inhoud volgt HR2Day (HR-gold-model §4).
Dlt leest ze incrementeel op `mutatiedatum` en schrijft ze append-only naar `bronze.hr_<entiteit>` (spec:101, B9).

| Demobron | HR2Day-object | Veldkoppeling |
|:---|:---|:---|
| `EMPLOYEE` | `employee` | `employee_id` = `EmplNr__c`, `voornaam` = `FirstName__c`, `tussenvoegsel` = `Prefix__c`, `achternaam` = `Surname__c` |
| `CONTRACT` | `arbeidsrelatie` met periode-record | `startdatum` = `Contract_Aanvang__c`, `einddatum` = `Contract_Einde__c`, `fte` = `DeeltijdFactor__c`, `kostenplaats` = `CostCenter__c`, `org_unit_id` = `Department__c` |
| `ORGANISATION_UNIT` | `department` | `naam` = `Description__c`, `parent_id` = `ParentDept__c`, `leidinggevende_id` = `Manager__c` |

De bron `CONTRACT` heeft één rij per contract met de huidige waarden.
HR2Day heeft per contract meer periode-records.
Met echte HR2Day-data wordt `silver.hr_employment` dan één rij per periode-record (HR-gold-model §4.2).
De demo bouwt dat model niet.
De demo kan wel zeggen dat het model daarop is voorbereid.

**Contracttype.**
HR2Day heeft hiervoor geen gedocumenteerd veld (HR-gold-model §2.4).
De werkbare regel is dat een lege `Contract_Einde__c` vast betekent en anders tijdelijk.
De Go-library kent `hr2d__Contract_bep_tijd__c`, maar de waarden zijn onbekend.

## Fictieve dataset

Bron voor dit onderdeel is HR-gold-model §6.
De data is fictief en bevat geen echte personen (spec:46).
De instelling heet "Demo Hogeschool" met afkorting `DH`.
Er komen geen echte namen van onderdelen van een instelling in.

| Onderdeel | Vorm en omvang |
|:---|:---|
| Organisatie | 21 eenheden. Eén `root` (`DH`), vijf `faculty` en vijftien `department`. Elke faculteit heeft drie afdelingen. Elke eenheid heeft een unieke kostenplaats van vier cijfers. Elke eenheid heeft ook een leidinggevende uit EMPLOYEE. |
| Medewerkers | 200 rijen. De bronstatus is 186 keer `A`, 9 keer `U` en 5 keer `T`. Ongeveer 15 procent heeft een tussenvoegsel. Acht namen hebben extra spaties of hoofdletters. Zilver schoont die op. |
| Contracten | 215 rijen, waarvan 212 geldig en 3 voor quarantaine. Ongeveer 70 procent vast en 30 procent tijdelijk. Elk tijdelijk contract heeft een einddatum. |
| Fte | 1,0 (40 procent), 0,8 (25), 0,6 (15), 0,5 (10), 0,4 of 0,2 (10). Het totaal op de referentiedatum is ongeveer 150 fte. |
| Randgeval | Twee tijdelijke contracten eindigen precies op de referentiedatum. Ze tellen als actief door de inclusieve regel. |
| Quarantaine | Drie extra contracten van bestaande medewerkers met elk een andere fout: een lege `fte`, een einddatum vóór de startdatum en een onbekende kostenplaats. |

De namen komen uit Faker met locale `nl_NL` en een vaste seed (HR-gold-model §6).
De seed-generator is vast en reproduceerbaar (spec:100).
Pakket P3 bouwt de generator en beheert daarmee deze waarden (spec:159).
Alle getallen in dit onderdeel gelden alleen met die waarden.

| Waarde | Inhoud | Bron |
|:---|:---|:---|
| Seed | `20270118` | HR-gold-model §6 |
| Referentiedatum | 4 januari 2027 | HR-gold-model §6 |
| Personeelsnummers | `employee_id` 100001 tot en met 100200 | HR-gold-model §6.2 |
| Contracten per medewerker | 188 medewerkers met één contract. 6 met twee gelijktijdige contracten in twee afdelingen van dezelfde faculteit. 6 met twee opeenvolgende contracten, eerst tijdelijk en dan vast. | HR-gold-model §6.3 |
| Kostenplaats van een contract | Bij 90 procent gelijk aan die van de afdeling, bij 10 procent een andere bestaande kostenplaats. | HR-gold-model §6.3 |
| Quarantainerijen | `100017-9` (lege `fte`), `100063-9` (einddatum 1 maart 2026 vóór startdatum 1 september 2026) en `100121-9` (kostenplaats `9999`). | HR-gold-model §6.3 |
| Toekomstige medewerkers | De vijf medewerkers met status `T` starten op 1 februari 2027. | HR-gold-model §6.2, §6.3 |
| `mutatiedatum` | Tussen 1 januari 2025 en 30 november 2026 in UTC, zodat een wijziging tijdens de demo altijd later is en de incrementele laadbeurt haar vindt. | `projects/hr/src/seed/generate.py` |

De stand op de referentiedatum hangt van die datum af (HR-gold-model §6.3).
Er zijn dan 186 actieve medewerkers en ongeveer 150 fte.
Twee tijdelijke contracten eindigen precies op de referentiedatum.
Die tellen als actief door de inclusieve regel.
Een exclusieve regel geeft 184 in plaats van 186.
De zes medewerkers met twee gelijktijdige contracten laten de telregel zien (zie "Platinum").
Het testscript legt de precieze getallen vast (HR-gold-model §6.3).

De demomutatie verhoogt contract `100042-1` van 0,6 naar 1,0 fte (HR-gold-model §6.4).
Het gaat om een medewerker in `TEC-ICT` met een vast contract.
Het commando is `seed mutate-fte` (spec:100).
Na de run staan in goud de oude en de nieuwe versie (spec:94).
`TEC-ICT`, `TEC` en `DH` stijgen dan met 0,4 fte (HR-gold-model §6.4).
Het aantal medewerkers blijft gelijk.

Over de schaal.
Het HR-gold-model noemt 200 medewerkers.
De spec noemt 2.000 medewerkers alleen bij de herberekening, als opmerking dat die goedkoop is (spec:90).
Dat getal is geen standaard voor de seed.
`seed init` heeft geen parameter voor het aantal, omdat de vaste getallen hierboven alleen bij 200 medewerkers gelden.
Een grotere set krijgt een eigen issue als hij nodig is.

De seed-generator staat in `projects/hr/src/seed/`.
Start de stack op de Mac met `just platform-up` en draai daarna `just hr-seed <command>`.
Start de stack op de Beelink met `just beelink-up` en draai daarna `just beelink-run hr-seed <command>`.
De drie quarantainerijen staan in `seed/bad_rows.py`.

| Commando | Doet | Faalt als |
|:---|:---|:---|
| `reset` | wist de dlt-state, de vijf lakeschema's en de drie brontabellen, in die volgorde | nooit door de toestand van de bron |
| `init` | maakt de tabellen en laadt 21, 200 en 212 rijen in één transactie | een brontabel al rijen heeft |
| `init-if-empty` | doet `init` alleen op een lege bron | nooit door de toestand van de bron |
| `mutate-fte` | zet `100042-1` van 0,6 op 1,0 fte | het contract ontbreekt of de fte geen 0,6 is |
| `inject-bad` | voegt de drie foute contracten toe | een van de drie al bestaat |
| `fix-bad` | herstelt de drie contracten | een van de drie niet meer in de foute staat is |
| `cdc-demo` | voegt een medewerker toe, wijzigt en verwijdert die | `init` niet gedraaid heeft of medewerker `999001` al bestaat |
| `cdc-update` | wijzigt de achternaam van `100050` in `Verbeek` en laat `mutatiedatum` staan | de medewerker ontbreekt of die naam al heeft |
| `cdc-toggle` | wisselt die achternaam tussen `Hofstra` en `Postma` en laat `mutatiedatum` staan | de medewerker ontbreekt |
| `cdc-delete` | verwijdert `100050` en laat contract `100050-1` staan | de medewerker of het contract ontbreekt |
| `cdc-reset` | verwijdert de tabellen `bronze.hr_cdc_*` van de route met Debezium en hun dlt-state, zonder de bron te raken, zodat de volgende run bij de eerste offset begint | nooit door de toestand van de bron |
| `cdc-publication` | geeft de CDC-rol leesrecht en publiceert de drie tabellen | de rol of een brontabel ontbreekt |

`reset` wist eerst het lake en dan de bron, zodat een halve reset nooit een lege bron naast een gevuld brons laat staan.
De commando's `mutate-fte`, `inject-bad` en `fix-bad` zetten `mutatiedatum` op `now()`.
Een commando dat een brontabel nodig heeft, faalt ook als `init` die tabel niet heeft gemaakt.

## Open punten

Deze punten uit HR-gold-model §7 raken de bouw nog.

- **Contracttype in HR2Day.** Het veld is niet gedocumenteerd.
  De regel "lege `Contract_Einde__c` is vast" is een afleiding.
  Een `describe` op `hr2d__Arbeidsrelatie__c` in een echte HR2Day-omgeving beantwoordt dit.
  Dat hoort bij een volgende fase en niet bij de demo.
- **Vast en tijdelijk in looncomponenten.** Bij HR2Day zit dit onderscheid ook in de looncomponenten.
  Een vast contract kan dus een tijdelijk deel fte hebben.
  De demo heeft geen looncomponenten.
- **Apex REST-endpoints.** Of de HelloID-endpoints officieel zijn, is niet bekend.
  SOQL is de gedocumenteerde route.
- **Validatie van de BIV.** Een FG of privacy officer heeft de BIV-waarden niet gevalideerd.
