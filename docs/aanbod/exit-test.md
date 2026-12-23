# Exit-test: het datadeel buiten de hyperscaler

Concept. Nog niet nagelezen door een tweede persoon.

## Doel

De exit-test toont aan of en hoe één dataketen buiten de hyperscaler draait.
De instelling krijgt een getest exitplan.
De instelling houdt haar huidige omgeving.
Het Rijkscloudbeleid van 3 juli 2026 beschrijft zo'n zelf getest exitplan, met een geplande exit, een verstoring en een back-up buiten de cloud.
Dat beleid bindt een hogeschool niet.
Het is bruikbaar als sjabloon (zie [de onderzoeksnotitie](../research/2026-12-20-eu-soevereiniteit-srdp-tooling.md)).

## Doelgroep

Onderwijsinstellingen met hun dataomgeving bij een hyperscaler.
De eerste ondersteunde hyperscaler is Microsoft Azure.

## Scope

- Alleen het dataplatform, met één keten van bron tot rapport of API.
- De data is standaard synthetisch.
- Echte data kan alleen met verwerkingsafspraken vooraf, en nooit in de demo-omgeving.
- De testomgeving draait in een cloudaccount van de instelling, op een Europese cloud.

## Aanpak

1. Kies met de instelling één afgebakende dataketen, van bron tot rapport of API.
2. Zet die keten over naar SRDP op een Europese cloud, naast de bestaande omgeving.
3. Vergelijk de uitkomsten van beide omgevingen.
4. Speel een verstoring na. De hyperscaler valt weg en de keten moet doordraaien vanaf een back-up elders.
5. Lever een exitplan op met wat werkt, wat een omweg vraagt, wat faalt en wat een volledige overstap aan werk kost.

## Doorlooptijd

Dit is een eerste voorstel en de kleinste opzet die de doelen haalt.
De exit-test duurt vier weken.
Stap 1 en 2 vallen samen in week 1 en 2.
Elke volgende stap kost een week of minder.

## Wat de instelling zelf levert

- Een contactpersoon voor de gekozen keten.
- Leestoegang tot de bron, of een synthetische extractie ervan.
- Een cloudaccount op een Europese cloud, met rechten om een omgeving te bouwen en weg te halen.
- Een afgesproken moment voor de vergelijking (stap 3) en voor de verstoring (stap 4).
- Het opruimen van de testomgeving met de opruimstap die wij leveren.

## Resultaat

De instelling krijgt het ingevulde exitplan volgens het [sjabloon voor het exitplan](exitplan-sjabloon.md).
Het plan zegt wat werkt, wat een omweg vraagt, wat faalt en wat een volledige overstap aan werk kost.
Daarbij komt de opruimstap voor de testomgeving.

## Buiten de exit-test

- De integratielaag.
- Meer dan één keten.
- Productiegebruik.
- Beheer na de test.
- Echte data zonder verwerkingsafspraken.
- Een volledige migratie.
- Bouwwerk aan het platform.

## Waar een migratie begint

Een migratie begint zodra een tweede keten overgaat.
Ze begint ook zodra de nieuwe omgeving productieverkeer of echte gebruikers krijgt, of zodra de bestaande omgeving wordt afgebouwd.
Dan is een eigen opdracht nodig, met het exitplan als startpunt.

## Wat de demo al dekt per stap

De kolom "Wat al heeft gedraaid" noemt alleen wat heeft gedraaid.
Een onderdeel dat alleen beschreven staat, heet "beschreven, niet getest".
De kolom "Ontbreekt" noemt wat nog niet bestaat.

| Stap | Wat al heeft gedraaid | Ontbreekt |
|---|---|---|
| 1 | De HR-keten van bron tot OEAPI-API en rapport in de demo ([ontsluitingslaag](../reference/ontsluitingslaag.md), [HR-model](../reference/hr-model.md), [draaiboek](../demo/draaiboek.md)) | Een keuze van een keten met de instelling, en een bron in Azure |
| 2 | De HR-keten met DuckLake op S3 op het OVHcloud-cluster van pad B, met `prod-apply` en `prod-uninstall` als opbouw en opruimstap ([ADR 0020](../adr/0020-ovhcloud-reference-deployment.md#hr-chain-of-path-a-on-the-cluster-of-path-b), #149). Entra als IdP achter Zitadel op dev van pad C ([Zitadel en Entra](../reference/zitadel-entra.md)) | Een koppeling van een Azure-bron naar SRDP, en een opslagbackend voor Azure Blob |
| 3 | Checks binnen één omgeving (`hhs-check-orchestration` in het [Beelink-runbook](../demo/beelink-runbook.md), `hhs-check-lineage` in het [draaiboek](../demo/draaiboek.md)) en DuckLake time travel (#145, [keuzes nu en later](../reference/keuzes-nu-en-later.md)) | Een vergelijking van de uitkomsten van twee omgevingen |
| 4 | Een PostgreSQL-back-up per CronJob in de chart, beschreven, niet getest ([implementatie](../06-deployment.md#backup-and-recovery)) | Een geteste herstelrun. De demo heeft geen back-up en herstel ([draaiboek](../demo/draaiboek.md)) |
| 5 | Het formulier voor de uitkomst van een demo-doorloop, beschreven, niet getest als exitplan ([draaiboek](../demo/draaiboek.md#formulier-voor-de-uitkomst)) | Een ingevuld exitplan. Het [sjabloon voor het exitplan](exitplan-sjabloon.md) hoort bij deze dienst |
