# OpenMetadata als datacatalogus

OpenMetadata is een opt-in ontvanger van lineage naast Marquez.
[ADR-0003](../adr/0003-data-catalog-lineage-and-observability.md) blijft gelden, dus Marquez blijft de lineage-backend van het platform.
De catalogus toont de tabellen van het lake en de tabellen van de bron, met de lineage daartussen.
De stappen voor Compose staan in [srdp.md](srdp.md#openmetadata-opt-in), en die voor pad C in [06-deployment.md](../06-deployment.md#pad-c-openmetadata).
Voor de `hr`-keten staat de Python-code in `src/srdp/openmetadata/`, met de brontabellen in `projects/hr/src/etl/catalog.py`.

## Hoe een event bij een tabel komt

`openmetadata_sensor` bouwt na elke geslaagde run dezelfde OpenLineage-events als de sensor voor Marquez.
Hij houdt alleen de datasets in de namespace van het lake over, omdat OpenMetadata alleen die kan vinden.
Daarna stuurt hij alle events in één verzoek naar `POST /api/v1/openlineage/lineage/batch`.
De tick faalt als het antwoord `failedEvents` of `unresolvedDatasets` bevat.
`unresolvedJobs` telt niet als fout, omdat OpenMetadata geen pipelines maakt uit OpenLineage-events.
De lijnen tussen tabellen verwijzen daardoor niet naar een Dagster-job.

OpenMetadata zoekt een tabel op als `<service>.<database>.<schema>.<tabel>`.
Een event noemt de tabel met een namespace en de naam `ducklake.<schema>.<tabel>`.
Het eerste deel van die naam is ook op Iceberg `ducklake`.
De namespace is `ducklake` of `iceberg`, naar het formaat van het lake.
De instelling `openLineageSettings` koppelt die namespace aan de databaseservice `srdp_ducklake`.
De setup zet deze instelling.

| Bron | Naam in OpenMetadata |
|---|---|
| Een event voor de tabel `gold.hr_contract` in het lake | `srdp_ducklake.ducklake.gold.hr_contract` |
| De brontabel `contract` in de bron-Postgres | `hr_source.hr.public.contract` |

OpenMetadata kan met `autoCreateEntities` een ontbrekende tabel zelf maken.
Dat lukt alleen als het event inputs, outputs en een schema-facet heeft.
Dit is gezien in een spike op 19 december 2026 met OpenMetadata 2.1.2 en nagelezen in de broncode.
De bronslaag heeft geen upstream in Dagster, dus haar events hebben geen inputs.
OpenMetadata slaat zo'n event over.
Brons moet daarom al in de catalogus staan voordat zilver ernaar kan verwijzen.
De setup registreert om die reden de tabellen en views van het lake.
Zij slaat de tabellen die met `_dlt_` beginnen over, net als het schema `_lake` en views die niet meer werken.
Zij legt ook zelf de lijnen van elke brontabel naar haar bronstabel, omdat OpenLineage die niet levert.
De setup kiest de bronstabel met dezelfde instelling als de keten, `HR_CDC_BOOTSTRAP_SERVERS`:

- Zonder de instelling gaan de lijnen naar `bronze.hr_<tabel>`.
- Met de instelling gaan de lijnen naar `bronze.hr_cdc_<tabel>`.

Ontbreekt een bronstabel van de gekozen route, dan meldt de setup haar met `MISSING:`, legt zij geen enkele lijn en eindigt zij met code 1.
Draai de setup daarom na de eerste run van de keten op die route.

De bridge schrijft `eventTime` met het achtervoegsel `Z`.
Een spike op 19 december 2026 liet zien dat OpenMetadata 2.1.2 dezelfde tijd met `+00:00` weigert met HTTP 400.

Dagster schuift de cursor van een run-status-sensor ook na een fout door (gelezen in de broncode van 1.13.20).
Een run die tijdens een storing van OpenMetadata slaagt, komt dus niet vanzelf alsnog aan.
Een volgende run van de keten stuurt de lineage opnieuw.

OpenMetadata werkt de kolommen van een bestaande tabel niet bij uit een event.
Draai de setup opnieuw na een wijziging in kolommen.
Elke schrijfactie van de setup is een `PUT`, dus een tweede uitvoering mag.

## Keuzes

| Keuze | Reden |
|---|---|
| Geen ingestion-container | Hij is niet nodig en valt onder een andere licentie dan de server. |
| Eigen Postgres-container in Compose | Het profiel laat zo geen sporen na in `srdp.toml`. De verbindingspool van OpenMetadata mag tot 100 verbindingen groeien, en de gedeelde Postgres heeft er 200. |
| Elasticsearch 9.3.0 in Compose | De eerste spike is met Elasticsearch gedaan en het is de standaard van upstream. |
| Een aparte sensor per ontvanger | De ontvangers raken elkaars fouten niet. |
| Het batch-endpoint | Eén antwoord noemt alle datasets die niet gevonden zijn. |
| Tabellen registreren met een eigen commando | OpenMetadata 2.1.2 heeft geen DuckLake-connector, en brons komt niet uit de events. |
| Alle tabellen van het lake, met de uitzonderingen hierboven | Het is een regel zonder lijst die iemand moet bijhouden. |
| Vaste lijnen van bron naar brons | De lineage is dan compleet zonder een nep-upstream in Dagster. |
| Basic-login achter de SRDP-login | OIDC tussen OpenMetadata en Zitadel vraagt een extra client. |
| Dagster logt in als admin | Een eigen rol met minder rechten is veiliger, maar vraagt extra beheer van gebruikers en policies. |

Het inloggen als admin leunt ook op het feit dat de catalogus alleen metadata van synthetische data bevat.

Een `CompositeTransport` van `openlineage-python` is afgewezen (gelezen in de broncode van 1.55.0).
Met `continue_on_failure=True` slikt hij een fout van Marquez in zodra OpenMetadata slaagt.
Met `False` stopt hij bij de eerste fout.
Een fout van Marquez moet zichtbaar zijn, en een fout van OpenMetadata mag Marquez niet raken.

De server heeft de licentie Apache-2.0, en de ingestion-code valt onder de Collate Community License (`LICENSE` en `ingestion/LICENSE` op 2.1.2).
Deze repo gebruikt daarom alleen het server-image en gewone REST-aanroepen.
De standaarddistributie van Elasticsearch valt volgens Elastic onder de Elastic License 2.0.
Voor een eis van open source is OpenSearch 3.4 of hoger de vervanger.
Pad C gebruikt OpenSearch, en in Compose is dat niet getest.

## Beveiliging

De UI en de API staan achter de SRDP-login.
Daarachter vraagt OpenMetadata zijn eigen basic-login, en zelf registreren staat uit.
De API-paden slaan de foutpagina van de login over, omdat de UI de 401 van OpenMetadata bij een verlopen token moet zien.

De eerste start maakt `admin@open-metadata.org` met een standaardwachtwoord van upstream.
De setup vervangt dat wachtwoord.
Zet de sensor pas daarna aan.
Anders logt hij bij elke run in met een wachtwoord dat nog niet geldt, en OpenMetadata blokkeert het account na drie mislukte logins tien minuten.

Het server-image bevat een vaste, publiek bekende sleutel waarmee de server zijn tokens ondertekent.
Wie de server kan bereiken, kan daarmee zelf een admin-token maken.
De demo accepteert dat alleen achter de SRDP-login en met synthetische data.
Voor een publieke URL moet eerst een eigen RSA-sleutel in de container komen.
De Component van pad C mount een eigen sleutelpaar uit het Secret `srdp-openmetadata-jwt`.
Het Compose-profiel doet dat niet.

De zoekindex draait in beide omgevingen zonder eigen beveiliging.
In Compose staat zij daarom met de database op een eigen netwerk.
Op pad C is een NetworkPolicy haar enige grens, die alleen pods van OpenMetadata toelaat op poort 9200.

## Vergeleken met DataHub

Een spike voor [#168](https://github.com/ceferonl/polder/issues/168) vergeleek beide catalogi voor data stewards op de `hr`-keten.
De metingen zijn van 24 december 2026, met OpenMetadata 2.1.2 en DataHub v1.10.0, met SSO via Zitadel v4.11.1.
Het advies is OpenMetadata te houden.

| Punt | OpenMetadata 2.1.2 | DataHub v1.10.0 |
|---|---|---|
| Geheugen van de catalogus | Ongeveer 3,6 GiB in twee diensten | Ongeveer 5,3 GiB in vijf diensten |
| Extra onderdelen naast de PostgreSQL van het platform | Elasticsearch, en in Compose een eigen Postgres-container | OpenSearch, Kafka en MySQL |
| Steward beschrijft, geeft een eigenaar en koppelt een term | Werkt, de beheerder maakt de term aan | Werkt, de steward maakt de term zelf aan |
| Rollen uit Zitadel | Met de hand | Met de hand |
| Datacontracten | Import van ODCS tot v3.1.0, dus onze v3.2.0 komt niet aan | Geen import voor ODCS |
| Asset checks | Komen niet aan | Komen niet aan |
| Koppeling met Dagster | Eigen registratie en sensor | Plugin 1.9.0 (patch 7) met een eigen converter voor de asset keys |
| Beschrijving van de steward na een nieuwe ingestion | Blijft, terwijl de ingestion een eigen beschrijving stuurde | Blijft, maar de ingestion schreef geen overlappend veld |

Het geheugen komt uit een keer `docker stats` aan het eind van een run, op een machine zonder geheugenlimiet.
De 5,3 GiB van DataHub telt zijn database MySQL mee, en de 3,6 GiB van OpenMetadata telt zijn PostgreSQL niet mee.
Zonder MySQL (381,9 MiB) komt DataHub op ongeveer 4,97 GiB, een berekende waarde die wel vergelijkbaar is.
De server van OpenMetadata gebruikte 1,506 GiB en Elasticsearch 2,084 GiB.
De spike werkte via de API, dus de schermen van beide catalogi zijn niet getest.

DataHub is op twee punten beter.
Het weigert standaard een gewijzigde beschrijving van een nieuwe gebruiker.
Een steward mag er ook zelf termen aanmaken.

Beide hebben de licentie Apache-2.0 en een Amerikaanse leverancier, dus dat maakt geen verschil.

## Wat nog ontbreekt

SSO binnen OpenMetadata, eigenaren, een glossary, beschrijvingen uit de contracten en datakwaliteit zijn niet ingericht.
Data stewards hebben een eigen account nodig, dus voor hen is later OIDC met Zitadel nodig.

| Ontbreekt | Stand in de spike |
|---|---|
| Rollen uit Zitadel | OpenMetadata leest volgens de documentatie alleen een lijst-claim `roles`, en Zitadel stuurt de rollen als map. Een Zitadel Action die die claim toevoegt, is niet getest. |
| ODCS-contracten | De contracten in `projects/hr/contracts/` zijn v3.2.0, en OpenMetadata 2.1.2 kent ODCS tot v3.1.0. Alleen `apiVersion` verlagen faalde, omdat v3.1.0 geen `enum` in een property toestaat. |
| Asset checks van Dagster | Zij komen niet aan en hebben een eigen pad naar de test cases van OpenMetadata nodig. |

Zet bij het aanzetten van SSO eerst de standaardrol `DataConsumer` van het team `Organization` uit.
Zonder die stap mag elke nieuwe gebruiker beschrijvingen en tags wijzigen, ook een lezer.
De standaardpolicy `OrganizationPolicy-NoOwner-Rule` laat daarnaast iedereen de eigenaar van een tabel zonder eigenaar zetten.
Dat is in de policy gelezen en niet apart getest.

SSO vraagt ook drie wijzigingen in de koppeling met Dagster.

- De sensor en de setup loggen nu in met het admin-wachtwoord, en die login bestaat met SSO niet. Het token van de `ingestion-bot` werkte in de spike.
- Het token van de bot kreeg in een eerdere run HTTP 403 op het zetten van `openLineageSettings`. Die stap heeft daarom een beheerder of een bot-rol met meer rechten nodig. Die rol is niet getest.
- `ensure_admin_password` in `src/srdp/openmetadata/setup.py` werkt alleen via de basic-login.

In de spike overschreef een `PUT` van de bot de beschrijving van de steward niet.
Mogelijk geldt dat voor elke beschrijving die niet leeg is, en dan kan de ingestion een beschrijving uit een gewijzigd contract niet bijwerken.
Dat is niet apart getest.
