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
De exit-test richt zich eerst op Microsoft Azure.
De Azure-bronkoppeling bestaat nog niet (zie de tabel onderaan).
Zolang die ontbreekt, werkt stap 2 vanaf de extractie die de instelling zelf levert (zie "Wat de instelling zelf levert").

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
Stap 3, 4 en 5 vallen in week 3 en 4.

## Wat de instelling zelf levert

- Een contactpersoon voor de gekozen keten, voorstel een halve dag per week.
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
Bij een onderdeel dat is gebouwd en nog niet op een cluster draaide, staat dat erbij.
De kolom "Ontbreekt" noemt wat nog niet bestaat.

| Stap | Wat al heeft gedraaid | Ontbreekt |
|---|---|---|
| 1 | De HR-keten van bron tot OEAPI-API en rapport draaide op de Compose-stack van de Beelink, met een geslaagde run en 16 van 16 jobs en datasets in de lineage ([ontwerp, getest op 2026-12-22](../specs/2026-12-19-pad-a-srdp-hhs-hr-design.md), [ontsluitingslaag](../reference/ontsluitingslaag.md), [HR-model](../reference/hr-model.md)) | Een keuze van een keten met de instelling, en een bron in Azure |
| 2 | De HR-keten draaide met DuckLake op S3 op een OVHcloud-cluster in ons eigen project, met `prod-apply` als opbouw. De keten gaf een geslaagde run en de OEAPI-controle gaf 200 met de juiste rol ([ADR 0020](../adr/0020-ovhcloud-reference-deployment.md#hr-chain-of-path-a-on-the-cluster-of-path-b)). Het opruimen bestond uit `prod-uninstall`, het legen van de bucket en `prod-destroy`. Entra als IdP achter Zitadel draaide op een ontwikkelomgeving ([Zitadel en Entra](../reference/zitadel-entra.md)) | Een koppeling van een Azure-bron naar SRDP met lezen uit Azure Blob of ADLS. Een opruiming zonder handwerk, want MKS liet een gateway en een privénetwerk achter. Een opbouw in het cloudaccount van de instelling |
| 3 | Checks binnen één omgeving, met een geslaagde orkestratiecheck en lineagecheck ([ontwerp, getest op 2026-12-22](../specs/2026-12-19-pad-a-srdp-hhs-hr-design.md)). DuckLake time travel op een fixture ([keuzes nu en later](../reference/keuzes-nu-en-later.md)) | Een vergelijking van de uitkomsten van twee omgevingen |
| 4 | Een herstel van het hele platform op OVHcloud, vanaf een back-up buiten het cluster in een andere regio. Het platform was 18 min 12 s na de start van het herstel bruikbaar, en toen waren alle 25 tabellen gelijk aan de back-up, met synthetische data ([hersteltest](../research/2026-12-25-hersteltest-platform.md), [runbook](../06-deployment.md#backup-and-recovery)). De [nachtelijke kopie buiten het cluster](../06-deployment.md#nightly-backup-outside-the-cluster), met de dump en de databestanden, is gebouwd in de chart en staat standaard uit. De onderdelen zijn los getest, en de kopie draaide nog niet op een cluster | Een herstel vanaf de nachtelijke kopie, want dat is nog niet getest ([#422](https://github.com/ceferonl/polder/issues/422)). Een back-up buiten de cloudaanbieder. Een nagespeelde verstoring bij een hyperscaler |
| 5 | Het formulier voor de uitkomst van een demo-doorloop, beschreven, niet getest als exitplan ([draaiboek](../demo/draaiboek.md#formulier-voor-de-uitkomst)) | Een ingevuld exitplan. Het [sjabloon voor het exitplan](exitplan-sjabloon.md) hoort bij deze dienst |
