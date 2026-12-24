# OpenMetadata en DataHub voor data stewards op de keten van hhs-hr

OpenMetadata 2.1.2 en DataHub v1.10.0 laten een data steward via SSO met Zitadel een tabel van `hhs-hr` vinden, beschrijven, een eigenaar geven en aan een glossary-term koppelen, zonder Dagster te openen.
In beide catalogi bleven die beschrijving, eigenaar en term van `gold.hr_employee` staan na een nieuwe ingestion.
Bij DataHub schreef die ingestion geen veld dat overlapt met de bewerking van de steward.
Geen van beide catalogi neemt de rollen uit Zitadel over, dus de spike zette de rollen met de hand.
In OpenMetadata mag elke nieuwe gebruiker standaard beschrijvingen wijzigen, ook de lezer, tot de beheerder de standaardrol van het team `Organization` weghaalt.
In DataHub weigert de catalogus standaard een gewijzigde beschrijving van een nieuwe gebruiker.
De datacontracten en de asset checks van `hhs-hr` komen in geen van beide catalogi aan.
OpenMetadata 2.1.2 weigert onze ODCS-contracten van versie v3.2.0, en DataHub heeft geen import voor ODCS.
DataHub gebruikte ongeveer 5,3 GiB in vijf diensten, OpenMetadata ongeveer 3,6 GiB in twee diensten.
Beide hebben de licentie Apache-2.0 en een Amerikaanse leverancier.
Het advies is OpenMetadata te houden als datacatalogus voor #31 en #117.

Deze notitie hoort bij #168 en bij de rij "Datacatalogus" in [keuzes nu en later](../reference/keuzes-nu-en-later.md).
De laatste runs zijn gedaan op 24 december 2026 op de lokale machine (de Beelink), elk vanaf een verse installatie van de spike-stack, op commit `df1b19b`.
De uitkomsten komen uit de regels `RESULT` van die twee runs, `just spike-catalog-run openmetadata` en `just spike-catalog-run datahub`.
Eerdere ontwikkelruns van dezelfde nacht staan alleen in de bevindingen, en de tekst zegt dan dat het om een eerdere run gaat.
De keten draait alleen op synthetische data.

## Versies en omgeving

| Onderdeel | Versie of waarde |
|---|---|
| OpenMetadata | 2.1.2 (`GET /api/v1/system/version`), image `openmetadata/server:2.1.2` op digest, met een eenmalige container `openmetadata-migrate` uit hetzelfde image |
| Zoekindex van OpenMetadata | Elasticsearch 9.3.0 |
| Database van OpenMetadata | PostgreSQL 18 (`postgres:18-alpine`), de database van de spike |
| DataHub | v1.10.0 (`appConfig.appVersion`), images `acryldata/datahub-gms`, `datahub-frontend-react` en `datahub-upgrade` van v1.10.0 op digest |
| Diensten van DataHub | OpenSearch 3.7.0, Kafka `confluentinc/cp-kafka` 8.2.2 en MySQL 8.2 |
| Dagster-plugin van DataHub | `acryl-datahub-dagster-plugin` 1.9.0.7 met `acryl-datahub` 1.9.0.7, want op PyPI bestond geen plugin van 1.10.0 |
| OIDC-provider | Zitadel v4.11.1 (`ghcr.io/zitadel/zitadel`), met één project, een steward-rol, een leesrol en een beheerder |
| Dagster | 1.13.20 uit `uv.lock`, ook na de installatie van de plugin |
| Database van Zitadel en Dagster | PostgreSQL 18 (`postgres:18-alpine`) |
| Runtime | rootless Podman via `DOCKER_HOST`, Fedora 44, 124,9 GiB geheugen, Compose-project `srdp-catalog-spike` |

De run van OpenMetadata liep van 02:05:41Z tot 02:09:17Z en eindigde met code 0.
De run van DataHub liep van 02:09:22Z tot 02:15:02Z en eindigde ook met code 0.
Voor elke run verwijderde `just spike-catalog-down` alle containers, volumes en het secrets-bestand van de vorige run.
Het recept zelf begint ook met `down -v --remove-orphans`, en de logs tonen elk volume als `Created`.

## Opzet

De spike is een los Compose-project in `spikes/datacatalogus/`.
Het project publiceert geen poorten en raakt de demo-stack niet.
Het recept `just spike-catalog-run <catalogus>` start Zitadel en de catalogus, richt een OIDC-client in en logt de drie gebruikers `catalog-admin`, `steward` en `reader` zonder browser in via de echte OIDC-flow.
Daarna draait Dagster de keten van `hhs-hr` met de contracten als beschrijving op de asset specs.

De ingestion verschilt per catalogus.

- Bij OpenMetadata zet `om_ingest` na elke run de tabellen in de catalogus met de functies van `etl.openmetadata_setup`, en een sensor stuurt OpenLineage naar OpenMetadata met de functies van `etl.openmetadata`.
  Beide gebruiken het token van de `ingestion-bot`.
  Elke ingestion stuurt een eigen beschrijving `Description from ingestion run <run id>` mee, zodat de tweede ingestion concurreert met de beschrijving van de steward.
- Bij DataHub stuurt de sensor van `acryl-datahub-dagster-plugin` na elke run de assets, met een access token van de root-gebruiker.

Na de eerste run probeert de lezer een beschrijving te wijzigen, voordat er iets aan de rollen verandert.
Dan zet de spike de rollen, en wijzigt de steward de beschrijving, de eigenaar en de term van `gold.hr_employee`.
Daarna verandert `seed mutate-fte` een FTE-waarde in de bron, draait de keten opnieuw en volgt de tweede ingestion.
Aan het eind vergelijkt de runner de stand van de tabel met de stand van voor de tweede ingestion, schrijft hij de export en toont het recept `docker stats --no-stream`.

De spike heeft geen Marquez.
`MARQUEZ_URL` staat op `http://marquez.invalid`, dus de foutregels van de lineage-sensor van Marquez in de logs zijn verwacht.
De spike bouwt geen eigen runtime-image, dus de regel over images op `dhi.io` geldt hier niet.

De statussen in de tabellen komen letterlijk uit de regels `RESULT`.
`werkt met omweg` betekent dat het lukte met een omweg die de detailtekst noemt.

## Vraag 1. Tabel vinden, beschrijven, eigenaar en glossary-term

| Stap | OpenMetadata 2.1.2 | DataHub v1.10.0 |
|---|---|---|
| Tabel vinden (`wait for table`) | werkt, `gold.hr_employee` op naam | werkt met omweg, `gold.hr_employee` via de zoek-API, met een eigen converter in de plugin (zie vraag 3) |
| Glossary-term aanmaken (`ensure glossary term`) | werkt met omweg, steward HTTP 403 en catalog-admin HTTP 201 | werkt, HTTP 200 |
| Beschrijving, eigenaar en term zetten (`edit table steward`) | werkt, HTTP 200 | werkt, HTTP 200 |
| Teruglezen (`read back`) | werkt, beschrijving, eigenaar `steward` en term `HR.Medewerker` | werkt, beschrijving, eigenaar `steward` en term `HR.Medewerker` |

In OpenMetadata zette de spike de rol DataSteward met de hand op de steward.
De `werkt` voor `wait for table` in OpenMetadata rust op de eigen ingestion van de spike.
Die ingestion logt met het token van de ingestion-bot in, omdat de admin-login van `hhs-hr` onder SSO niet werkt.
Ze slaat ook de PUT van de OpenLineage-instellingen over, omdat OpenMetadata die weigert.
Dat zijn dezelfde soort omwegen als de eigen converter van DataHub.
In DataHub zette de spike de rol Editor met de hand op de steward.
De detailtekst van beide runs zegt dat ook (`steward role ... set by hand`).
De rol DataSteward van OpenMetadata mag geen glossary of term aanmaken, dus de beheerder maakte de term aan en daarna koppelde de steward hem.
De rol Editor van DataHub mag de glossary-node en de term zelf aanmaken.

De spike werkte via de API, met de sessie die de steward uit zijn SSO-login kreeg.
In OpenMetadata zocht de steward de tabel op zijn volledige naam en in DataHub via de zoek-API.
De zoekfunctie en de schermen van de UI zijn niet getest.

## Vraag 2. Inloggen via Zitadel en rollen

| Stap | OpenMetadata 2.1.2 | DataHub v1.10.0 |
|---|---|---|
| Login `catalog-admin`, `steward`, `reader` | werkt, `whoami` geeft de lokale naam | werkt, `whoami` geeft de lokale naam |
| Lezer wijzigt een beschrijving vóór elke rolwijziging (`edit table reader default`) | faalt, HTTP 200, verwacht 401 of 403 | werkt, geweigerd met HTTP 403 |
| Rol steward en rol lezer | werkt met omweg, rol met de hand, omdat OpenMetadata alleen een lijst-claim `roles` leest; standaardrol DataConsumer weggehaald bij het team `Organization` | werkt met omweg, rol met de hand, omdat DataHub geen OIDC-claim aan een rol koppelt; geen groepen uit de rollen-claim van Zitadel |
| Lezer wijzigt een beschrijving na de rollen (`edit table reader`) | werkt met omweg, HTTP 403 pas na de omweg | werkt met omweg, HTTP 403 pas na de omweg |

Beide catalogi maken een gebruiker aan bij de eerste login.
OpenMetadata doet dat met self-signup, en `AUTHORIZER_ADMIN_PRINCIPALS` maakt `catalog-admin` beheerder.
DataHub doet dat met JIT-provisioning, en neemt met `AUTH_OIDC_USER_NAME_CLAIM_REGEX` het deel van het e-mailadres vóór de `@` als naam.

Een login zonder browser moet bij de catalogus beginnen.
OpenMetadata start op `/api/v1/auth/login`, wisselt de code zelf in en geeft het ID-token van Zitadel aan de browser in een URL-fragment.
Een login die bij Zitadel begint, eindigt in OpenMetadata op `/signin`.
DataHub start op `/authenticate?redirect_uri=/`, wisselt de code zelf in en zet een sessiecookie.

De rollen uit Zitadel komen in geen van beide catalogi aan.
Zitadel stuurt de projectrollen als map in de claim `urn:zitadel:iam:org:project:roles`.
Volgens de documentatie leest OpenMetadata alleen de vaste claim `roles` als lijst, dus zou `AUTHORIZER_USE_ROLES_FROM_PROVIDER` niet helpen.
De spike heeft die instelling niet gezet en dit niet getest.
Volgens de documentatie koppelt DataHub OSS geen OIDC-claim aan een rol.
Ook dat heeft de spike niet getest.
DataHub kan wel groepen maken uit een lijst-claim.
In de laatste run stond `AUTH_OIDC_GROUPS_CLAIM` op de rollen-claim van Zitadel.
De regels `role steward` en `role reader` melden voor beide gebruikers `groups from the Zitadel roles claim: none`.
In een eerdere run met dezelfde instelling logde de frontend `No OIDC claim with name urn:zitadel:iam:org:project:roles found`, en gaf `listGroups` 0 groepen.
Waarom de claim ontbrak terwijl het project `idTokenRoleAssertion` aan had, is niet uitgezocht.
Een Zitadel Action die een lijst-claim `roles` of `groups` toevoegt, zou in beide catalogi kunnen werken, maar de spike heeft dat niet getest.
De spike zette de rollen daarom met de hand als beheerder, in OpenMetadata via de API van de gebruiker en in DataHub met `batchAssignRole`.

In OpenMetadata is een nieuwe gebruiker standaard geen lezer.
Elke gebruiker erft de rol DataConsumer via de standaardrollen van het team `Organization`, en DataConsumer mag beschrijvingen en tags wijzigen.
De regel `edit table reader default` laat dat zien met HTTP 200.
De spike haalt die standaardrol weg, en daarna weigert OpenMetadata de lezer met HTTP 403 (`operations [EditDescription] not allowed`).
De standaardpolicy `OrganizationPolicy-NoOwner-Rule` laat daarnaast iedereen de eigenaar van een tabel zonder eigenaar zetten.
Dat staat in de policy die een eerdere run las, en de spike heeft het niet apart getest.
In DataHub weigert de catalogus een nieuwe SSO-gebruiker al vóór elke rolwijziging.

## Vraag 3. Datacontracten en asset checks

| Stap | OpenMetadata 2.1.2 | DataHub v1.10.0 |
|---|---|---|
| Tabel uit de ingestion (`wait for table`) | werkt | werkt met omweg, eigen `asset_keys_to_dataset_urn_converter`, want de plugin slaat asset keys van twee delen over |
| Contract importeren (`contract import`) | faalt, HTTP 400 met ``Unsupported ODCS version `v3.2.0`. Supported versions: [v2.2.1, v2.2.2, v3.0.0, v3.0.1, v3.0.2, v3.1.0]`` | info, geen endpoint voor ODCS in deze catalogus |
| Velden van het contract (`contract fields`) | faalt, geen | faalt, geen |
| Asset checks (`asset checks`) | faalt, geen; ontbrekend `employment_status_matches_source`, `organisation_tree_is_valid` | faalt, geen; ontbrekend `employment_status_matches_source`, `organisation_tree_is_valid` |

OpenMetadata 2.1.2 heeft een import voor ODCS (`PUT /api/v1/dataContracts/odcs/yaml`), maar die kent ODCS alleen tot v3.1.0.
De contracten van `hhs-hr` zijn v3.2.0.
In een eerdere run faalde ook een poging met alleen `apiVersion` op v3.1.0, omdat v3.1.0 geen `enum` in een property toestaat.
DataHub kent datacontracten, maar zijn GraphQL-API heeft geen import voor ODCS, en de spike maakte geen contract in DataHub.

De asset checks van Dagster komen in geen van beide catalogi aan.
De ingestion van OpenMetadata heeft geen pad voor asset checks, en OpenMetadata had geen test cases op de tabel.
Bij de ontwikkeling vond `grep` op `asset_check` en `assertion` niets in het pakket van de plugin, dus de plugin heeft geen code voor asset checks of assertions.

De plugin 1.9.0.7 maakt met zijn standaardinstelling geen dataset voor de assets van `hhs-hr`.
De standaardconverter (`datahub_dagster_plugin/client/dagster_generator.py:399`) verwacht een asset key van minstens drie delen, `[env, platform, name]`.
De keys van `hhs-hr` hebben twee delen, zoals `gold/hr_employee`.
De spike geeft de plugin daarom een eigen converter, die een key afbeeldt op `urn:li:dataset:(urn:li:dataPlatform:dagster,gold.hr_employee,PROD)`.
Bij de ontwikkeling bleek dat de plugin de metadata van een materialisatie als custom properties stuurt, zoals `dagster/row_count` en `dagster/column_schema` als tekst.
Hij stuurde daar geen schema-aspect, geen kolombeschrijvingen en geen beschrijving uit de asset of het contract.
De beschrijving die de spike uit het contract op de asset spec zet, komt dus niet in DataHub.

## Vraag 4. Beschrijvingen na een nieuwe ingestion, en export

| Stap | OpenMetadata 2.1.2 | DataHub v1.10.0 |
|---|---|---|
| Eerste run van de keten (`chain run`) | werkt, SUCCESS, Dagster-run `b1c43151-7c35-45c1-a058-02f22949847f` | werkt, SUCCESS, Dagster-run `4b1d5c23-88c3-4629-84f7-9ee96b8e9559` |
| Tweede run na `seed mutate-fte` (`chain run`) | werkt, SUCCESS, Dagster-run `325f64d8-d4b1-4ecc-b3e5-cd14763ff6b5` | werkt, SUCCESS, Dagster-run `2efe242e-7cbf-446c-b28b-0ad20211bf76` |
| Nieuwe ingestion zichtbaar (`ingestion marker`) | werkt, `sourceHash` van `1f8f3d6e9adc4c7ea37ae7d5c4bac245` naar `b91f761a922f4c588e661ac779901141` | werkt, nieuwste producerende run van `4b1d5c23-...` naar `2efe242e-...` |
| Velden van de steward verloren (`lost fields`) | werkt, geen | werkt, geen |
| Export (`export`) | werkt, `GET /api/v1/tables/name/{fqn}` en `GET /api/v1/glossaries/name/HR/export` | werkt, `POST /api/v2/graphql` met `dataset(urn)` en `glossaryTerm(urn)` |

De marker van de ingestion verschilt per catalogus.
In OpenMetadata zet `om_ingest` bij elke run een nieuwe run-id in `sourceHash` van de tabel, en die run-id staat ook in `om-ingest.json`.
In DataHub bleef `lastIngested` voor en na leeg (`None`).
Bij de ontwikkeling bleek dat de plugin elk aspect zonder run-id schrijft (`no-run-id-provided`).
Vermoedelijk rekent DataHub `lastIngested` alleen uit aspecten met een run-id, maar de spike heeft dat niet nagegaan.
De marker is daar de naam van de nieuwste data process instance die de dataset maakte, en die naam begint met de run-id van Dagster.
Het aantal producerende runs ging van 1 naar 2.

### `gold.hr_employee` voor en na de tweede ingestion

OpenMetadata, voor de tweede ingestion, uit `state-openmetadata.json`:

```json
"before": {
  "description": "Steward description 20261224T020820Z",
  "owners": ["steward"],
  "glossary_terms": ["HR.Medewerker"]
},
"marker": "1f8f3d6e9adc4c7ea37ae7d5c4bac245",
"info": "version=0.3 updatedAt=1798078101282 sourceHash=1f8f3d6e9adc4c7ea37ae7d5c4bac245"
```

OpenMetadata, na de tweede ingestion, ingekort uit `export-openmetadata.json`:

```json
"description": "Steward description 20261224T020820Z",
"version": 0.3,
"updatedAt": 1798078101282,
"updatedBy": "steward",
"createdBy": "ingestion-bot",
"owners": [{"type": "user", "name": "steward"}],
"tags": [{"tagFQN": "HR.Medewerker", "source": "Glossary", "labelType": "Manual", "appliedBy": "steward"}],
"sourceHash": "b91f761a922f4c588e661ac779901141"
```

De tweede ingestion stuurde de beschrijving `Description from ingestion run b91f761a...` mee.
OpenMetadata hield de beschrijving van de steward, en de versie en `updatedAt` bleven gelijk.
Alleen `sourceHash` veranderde, van de oude marker `1f8f3d6e9adc4c7ea37ae7d5c4bac245` naar de nieuwe marker `b91f761a922f4c588e661ac779901141`.
De versie is 0.3, omdat de lezer de beschrijving vóór de rolwijziging al één keer had veranderd.
De glossary-export is CSV, met de regel `,Medewerker,Medewerker,Medewerker of the spike,,,,,,,Approved,,,,`.

In een eerdere run zette dezelfde ingestion zijn beschrijving wel op `gold.hr_contract`, die geen steward had gewijzigd (`updatedBy` `ingestion-bot`).
OpenMetadata laat een PUT van de bot dus geen beschrijving overschrijven die de steward zette.
Waarschijnlijk geldt dat voor elke beschrijving die niet leeg is, ook voor een beschrijving van de bot zelf.
Dat is niet apart getest.
Als het zo is, kan de ingestion een beschrijving uit een gewijzigd contract niet bijwerken via een PUT.

DataHub, voor de tweede ingestion, uit `state-datahub.json`:

```json
"before": {
  "description": "Steward description 20261224T021258Z",
  "owners": ["steward"],
  "glossary_terms": ["HR.Medewerker"]
},
"marker": "4b1d5c23-88c3-4629-84f7-9ee96b8e9559.catalog_defs/gold__hr_employee",
"info": "lastIngested=None ingestion description=None runs=1 latest=4b1d5c23-88c3-4629-84f7-9ee96b8e9559.catalog_defs/gold__hr_employee"
```

DataHub, na de tweede ingestion, ingekort uit `export-datahub.json`:

```json
"urn": "urn:li:dataset:(urn:li:dataPlatform:dagster,gold.hr_employee,PROD)",
"properties": {"name": "hr_employee", "description": null},
"editableProperties": {"description": "Steward description 20261224T021258Z"},
"ownership": {"owners": [{"owner": {"username": "steward"}}]},
"glossaryTerms": {"terms": [{"term": {"urn": "urn:li:glossaryTerm:HR.Medewerker"}}]}
```

De oude marker is `4b1d5c23-88c3-4629-84f7-9ee96b8e9559.catalog_defs/gold__hr_employee` en de nieuwe marker is `2efe242e-7cbf-446c-b28b-0ad20211bf76.catalog_defs/gold__hr_employee`.
De export van de term geeft `urn:li:glossaryTerm:HR.Medewerker` met de naam `Medewerker` en een lege beschrijving.

Dit resultaat bewijst bij DataHub minder dan bij OpenMetadata.
DataHub bewaart de wijziging van de steward in `editableProperties`, `ownership` en `glossaryTerms`.
Bij de ontwikkeling bleek dat de plugin alleen `datasetProperties`, `status`, `subTypes` en lineage schrijft.
In de laatste run stuurde hij geen beschrijving, want `properties.description` was voor en na `null`.
De tweede ingestion had dus geen veld gemeen met de wijziging van de steward.
Of een ingestion die wel een beschrijving stuurt de wijziging van de steward laat staan, is voor DataHub niet getest.
De UI van DataHub zou `editableProperties` boven `properties` tonen, maar de spike heeft dat niet getest.

Bij een overstap exporteert OpenMetadata een tabel als JSON via de REST-API en een glossary als CSV.
DataHub levert dezelfde gegevens via GraphQL.
Een volledige export van alle tabellen en een import in de andere catalogus zijn niet getest.

## Vraag 5. Vergelijking op geheugen, licentie en leverancier

Het geheugen komt uit `docker stats --no-stream` aan het eind van elke run.
Geen container had een geheugenlimiet, en geen container liep vast door gebrek aan geheugen.

OpenMetadata 2.1.2:

| Onderdeel | Waarde |
|---|---|
| Server `openmetadata` | 1,506 GiB |
| Zoekindex Elasticsearch 9.3.0 | 2,084 GiB |
| Catalogus samen | ongeveer 3,6 GiB in twee diensten, plus de eenmalige container `openmetadata-migrate` |
| Hele spike, met Dagster, PostgreSQL en Zitadel | ongeveer 4,6 GiB |
| Database | PostgreSQL, die het platform al heeft |
| Licentie | Apache-2.0 ([open-metadata/OpenMetadata](https://github.com/open-metadata/OpenMetadata)) |
| Leverancier | Collate Inc., Menlo Park (VS) |

DataHub v1.10.0:

| Onderdeel | Waarde |
|---|---|
| GMS `datahub-gms` | 1,898 GiB |
| Zoekindex OpenSearch 3.7.0 | 1,91 GiB |
| Frontend `datahub-frontend` | 605,3 MiB |
| Kafka | 584 MiB |
| MySQL 8.2 | 381,9 MiB |
| Catalogus samen | ongeveer 5,3 GiB in vijf diensten, plus de eenmalige container `datahub-upgrade` |
| Hele spike, met Dagster, PostgreSQL en Zitadel | ongeveer 6,3 GiB |
| Database | MySQL, naast de PostgreSQL van het platform |
| Licentie | Apache-2.0 ([datahub-project/datahub](https://github.com/datahub-project/datahub)), ook voor de Dagster-plugin |
| Leverancier | DataHub Inc., voorheen Acryl Data (VS) |

Vergelijking op de vragen van deze spike:

| Punt | OpenMetadata 2.1.2 | DataHub v1.10.0 |
|---|---|---|
| Steward beschrijft, geeft een eigenaar en koppelt een term | werkt; de beheerder maakt de term aan | werkt; de steward maakt de term zelf aan |
| SSO via Zitadel | werkt voor alle drie de gebruikers | werkt voor alle drie de gebruikers |
| Rollen uit Zitadel | met de hand, OpenMetadata leest alleen een lijst-claim `roles` | met de hand, DataHub OSS koppelt geen claim aan een rol |
| Standaardrechten van een nieuwe gebruiker | mag beschrijvingen wijzigen tot de standaardrol weg is | wijziging van de beschrijving geweigerd, HTTP 403 |
| Contracten | import tot ODCS v3.1.0, onze v3.2.0 faalt | geen import voor ODCS |
| Asset checks | komen niet aan | komen niet aan |
| Koppeling met Dagster | eigen ingestion en sensor van `hhs-hr`, met het token van de bot; dat token mag de OpenLineage-instellingen niet zetten, en `ensure_admin_password` gebruikt de basic-login | plugin 1.9.0.7, een versie achter op de server, met een eigen converter en een root-token van één dag |
| Beschrijving blijft na een nieuwe ingestion | werkt, terwijl de ingestion een eigen beschrijving stuurde | werkt, maar de ingestion schreef geen overlappend veld |
| Export | REST (JSON) en glossary als CSV | GraphQL (JSON) |
| Geheugen van de catalogus | ongeveer 3,6 GiB, twee diensten | ongeveer 5,3 GiB, vijf diensten |
| Licentie en leverancier | Apache-2.0, Collate (VS) | Apache-2.0, DataHub Inc. (VS) |

Beide leveranciers zijn Amerikaanse bedrijven met durfkapitaal, en één bedrijf stuurt elk project.
De [notitie over EU-soevereiniteit](2026-12-20-eu-soevereiniteit-srdp-tooling.md) geeft beide een score van 71 en vond voor deze rol geen Europese optie.

## De bestaande ingestion van hhs-hr

De ingestion van `hhs-hr` logt in met het admin-wachtwoord van de basic-login van OpenMetadata (`projects/hhs-hr/src/etl/openmetadata.py:287`, `login(base_url, ADMIN_EMAIL, password)`).
Met SSO aan bestaat die basic-login niet, dus de ingestion werkt dan zo niet.
De spike gebruikte daarom het JWT van de `ingestion-bot`, dat de bootstrap leest via `GET /api/v1/users/auth-mechanism/{id}`.
De sensor en `om_ingest` van de spike gebruiken verder de functies van `etl.openmetadata` en `etl.openmetadata_setup`.

Het token van de bot mag de OpenLineage-instellingen van OpenMetadata niet wijzigen.
In de laatste run logde `om_ingest` daarom `OpenMetadata refused the OpenLineage settings for the bot token, so the tables go on without them`, en ging de registratie van de tabellen door.
In een eerdere run gaf `PUT /api/v1/system/settings` met het token van de bot HTTP 403.
In die eerdere run faalde de OpenLineage-sensor bij de eerste run van de keten met `namespaceNotMapped`, omdat de tabellen er nog niet stonden.
In dezelfde eerdere run gaf `POST /api/v1/openlineage/lineage/batch` bij de tweede run van de keten HTTP 200.
Lineage stond niet in de vragen van deze spike en is in de laatste runs niet apart gemeten.

De plugin van DataHub gebruikt een access token van de root-gebruiker.
DataHub v1.10.0 weigert standaard een token zonder einddatum (`ACCESS_TOKEN_ALLOW_NO_EXPIRY` is `false`), dus de spike maakt een token van één dag.
Een platform in productie heeft voor DataHub dan een service-account nodig, met een token dat op tijd vernieuwd wordt.

## Grenzen van de spike

- Bij DataHub schreef de tweede ingestion geen veld dat de steward ook wijzigde, dus vraag 4 bewijst daar minder (zie vraag 4).
- Een Zitadel Action die een lijst-claim `roles` of `groups` toevoegt, is niet getest.
  Daarom staan de rollen in beide catalogi met de hand.
- De oorzaak van de ontbrekende rollen-claim in DataHub is niet uitgezocht.
- Of OpenMetadata een PUT van de bot elke niet-lege beschrijving laat bewaren, ook een beschrijving van de bot zelf, is niet apart getest.
- De UI van beide catalogi is niet getest.
  Alles liep via de API met de sessie uit de SSO-login.
- De omwegen zijn de handmatige rollen, de ingestion van OpenMetadata met het token van de bot zonder de PUT van de OpenLineage-instellingen, de term die de beheerder in OpenMetadata aanmaakt, het weghalen van de standaardrol DataConsumer in OpenMetadata en de eigen converter in de plugin van DataHub.
- Elke catalogus is één keer gemeten in de laatste run, op één machine zonder geheugenlimiet.

## Advies

Houd OpenMetadata als datacatalogus, zoals #31 en #117 al doen.
Beide catalogi geven een data steward wat de vragen van #168 vragen, en beide laten dezelfde gaten in rollen, contracten en asset checks.
DataHub wint niets op die gaten en kost meer.
Het gebruikte ongeveer 5,3 GiB in vijf diensten, met MySQL en Kafka naast de PostgreSQL die het platform al heeft.
OpenMetadata gebruikte ongeveer 3,6 GiB in twee diensten op de bestaande PostgreSQL.
De Dagster-plugin van DataHub loopt een versie achter op de server en slaat de asset keys van `hhs-hr` over zonder eigen converter.
Voor OpenMetadata bestaan de ingestion en de sensor van `hhs-hr` al.
De spike hergebruikte de registratie van de tabellen en de sensor met het token van de bot.
Twee stappen van de setup hebben onder SSO nog een oplossing nodig.
Het token van de bot mag de OpenLineage-instellingen niet zetten, en `ensure_admin_password` werkt tot nu toe alleen via de basic-login.
Licentie en leverancier geven geen verschil, want beide zijn Apache-2.0 van een Amerikaans bedrijf.

DataHub is op twee punten beter.
DataHub weigert standaard een gewijzigde beschrijving van een nieuwe gebruiker.
Daarnaast mag de steward in DataHub zelf termen aanmaken.
In OpenMetadata moet de beheerder de standaardrol DataConsumer weghalen bij het team `Organization` voordat stewards en lezers via SSO binnenkomen.
Dat is één instelling, en die hoort in de setup van OpenMetadata zodra SSO aan gaat.

Het advies wijkt niet af van OpenMetadata.
Op #117 komt wel een comment, met de werkpunten voor #117 terwijl het advies OpenMetadata blijft.
Er komt geen nieuwe ADR, en `docs/adr/0003-data-catalog-lineage-and-observability.md` blijft ongewijzigd.

### Wat dit betekent voor #31

Issue #31 is klaar en hoeft niet te veranderen.
Het ontwerp van #31 laat SSO binnen OpenMetadata, eigenaren, de glossary en de contracten buiten de scope, en gebruikt de basic-login achter de SRDP-login.
De ingestion van `hhs-hr` logt daar met het admin-wachtwoord in, en dat werkt zolang de basic-login aan staat.
De bevinding over het admin-wachtwoord raakt #31 dus pas als iemand SSO in OpenMetadata aanzet.

### Wat dit betekent voor #117

Issue #117 houdt OpenMetadata, en de beslissingen O1 tot en met O3 blijven staan.
De spec van #117 kiest bij O4 de basic-login met een gedeeld admin-account, voor beheerders alleen.
Data stewards hebben een eigen account nodig, dus voor hen moet O4 later naar OIDC met Zitadel.
Die stap vraagt het volgende werk, dat buiten de huidige scope van #117 valt.

1. De sensor en de registratie van de tabellen loggen in met het token van de `ingestion-bot` in plaats van het admin-wachtwoord van `openmetadata.py:287`.
   De spike liet zien dat dit werkt.
2. De stap `PUT /api/v1/system/settings` voor OpenLineage (`openmetadata_setup.py:271`) heeft onder SSO een beheerder nodig, of een bot-rol met rechten op de instellingen.
   Het token van de bot kreeg daar in een eerdere run HTTP 403, en een bot-rol met die rechten is niet getest.
3. `ensure_admin_password` (`openmetadata_setup.py:186-207`) werkt via de basic-login, dus die stap heeft onder SSO een andere route nodig.
   Die route is niet getest.
4. De setup haalt de standaardrol DataConsumer weg bij het team `Organization`, zodat een lezer geen beschrijving meer kan wijzigen.
5. De rollen komen uit een Zitadel Action die een lijst-claim `roles` toevoegt, of een beheerder zet ze met de hand.
   De Action is nog niet getest.
6. Een beheerder maakt de termen van de glossary aan, of een eigen policy geeft stewards dat recht.
7. De contracten komen pas in de catalogus als OpenMetadata ODCS v3.2.0 importeert, of als `hhs-hr` een versie voor v3.1.0 maakt zonder `enum` in de properties.
8. De asset checks van Dagster hebben een eigen pad naar de test cases van OpenMetadata nodig.

## Bestanden en secrets

| Wat | Waar |
|---|---|
| Compose, scripts en databases | `spikes/datacatalogus/compose.yml`, `spikes/datacatalogus/*.py` en `spikes/datacatalogus/postgres/init.sh` |
| Recepten | `just spike-catalog-run <openmetadata\|datahub>` en `just spike-catalog-down`, met het hulprecept `_spike-catalog-secret` |
| Tests | `tests/spikes/test_catalog_spike.py` |
| Logs en exports van de laatste runs | `.data/catalog-spike/out/`, niet in git |

De secrets van de spike staan in `~/.config/srdp-hhs/catalog-spike.secrets`, met mode 600.
Het recept maakt het bestand aan als het ontbreekt, en `just spike-catalog-down` verwijdert het.

| Sleutel | Account |
|---|---|
| `CATALOG_SPIKE_PG_PASSWORD` | gebruiker `postgres` van de database van de spike en root-wachtwoord van de MySQL van DataHub |
| `CATALOG_SPIKE_ZITADEL_MASTERKEY`, `CATALOG_SPIKE_ZITADEL_ADMIN_PASSWORD` | master key en eerste beheerder van de spike-Zitadel |
| `CATALOG_SPIKE_STEWARD_USER`, `CATALOG_SPIKE_STEWARD_PASSWORD` | gebruiker `steward` in Zitadel |
| `CATALOG_SPIKE_READER_USER`, `CATALOG_SPIKE_READER_PASSWORD` | gebruiker `reader` in Zitadel |
| `CATALOG_SPIKE_ADMIN_USER`, `CATALOG_SPIKE_ADMIN_PASSWORD` | gebruiker `catalog-admin` in Zitadel |
| `CATALOG_SPIKE_OM_FERNET_KEY` | Fernet-sleutel van OpenMetadata |
| `CATALOG_SPIKE_DATAHUB_ROOT_USER`, `CATALOG_SPIKE_DATAHUB_ROOT_PASSWORD` | root-gebruiker van DataHub, via `user.props` |
| `CATALOG_SPIKE_DATAHUB_SECRET`, `CATALOG_SPIKE_DATAHUB_SYSTEM_SECRET`, `CATALOG_SPIKE_DATAHUB_TOKEN_SALT`, `CATALOG_SPIKE_DATAHUB_SIGNING_KEY` | sleutels van de frontend en de tokenservice van DataHub |

De OIDC-client van de catalogus, het token van de bot en het token van DataHub ontstaan per run.
Het recept geeft ze via de omgeving aan de containers.
De runner krijgt het clientgeheim van de OIDC-client niet.
De waarden komen niet in een bestand of in de log.

## Reproduceren

1. Draai `just spike-catalog-down` om een eerdere run op te ruimen.
2. Draai `just spike-catalog-run openmetadata`.
3. Draai `just spike-catalog-down`, en daarna `just spike-catalog-run datahub`.
4. Lees de regels `RESULT` en de uitvoer van `docker stats` aan het eind van elke run.
5. Lees `.data/catalog-spike/out/state-<catalogus>.json` en `export-<catalogus>.json` voor de stand van `gold.hr_employee`.
6. Draai `just spike-catalog-down` om de containers, de volumes en het secrets-bestand te verwijderen.

Het recept zet `DOCKER_HOST` zelf op de Podman-socket als die bestaat.
Elke run begint met `down -v --remove-orphans` en dus met lege volumes.
`spike-catalog-down` laat `.data/catalog-spike/out/` staan.
