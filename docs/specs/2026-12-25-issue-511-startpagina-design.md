# Startpagina met overzicht van de onderdelen (#511)

## Doel

De startpagina legt uit wat het platform is, toont de onderdelen in de volgorde van de gegevens en geeft per taak een link.
De pagina noemt SRDP nergens.
Elke link opent een onderdeel van de omgeving waar de pagina draait.

De richting komt uit het issue en uit de comment van de maintainer van 2026-12-25.
Deze spec vult in hoe de pagina haar gegevens krijgt.

## Wat er nu is

- `services/hub/index.html` heeft vaste links op `srdp.localhost` en laadt een lettertype van Google.
- `services/hub/Dockerfile` zet de pagina in `dhi.io/nginx:1.30`. Dat image heeft geen shell, geen `envsubst` en geen njs-module, dus nginx kan bij de start niets invullen uit de omgeving.
- Compose geeft een read-only service geen inline config (`deploy/docker/docker-compose.yml`, het blok `configs`).
- De chart haalt de hub als `platform: true` uit `ghcr.io/srdp-hub`, met de `appVersion` als tag (`deploy/kubernetes/srdp-chart/values.yaml`, `hub.image`). Dev draait dus de pagina van SRDP en krijgt een wijziging in deze repo nooit te zien.

## Schets

```text
+--------------------------------------------------------------+
| Dataplatform                                                 |
| Dit platform verzamelt gegevens uit bronsystemen, controleert|
| ze en maakt ze klaar voor gebruik.                           |
|                                                              |
| De weg van de gegevens                                       |
| [1 Bron]->[2 Verwerking]->[3 Opslag]->[4 Levering]->[5 Gebruik]
|            Dagster                     API          Streamlit|
|            Marquez                     Gravitee     Marimo   |
|                                                     DuckDB UI|
|                                                              |
| Gegevens bekijken                                            |
| [Dashboards bekijken  ] [Gegevens verkennen ] [Zelf vragen ] |
| [Streamlit            ] [Marimo             ] [DuckDB UI   ] |
|                                                              |
| Verwerking volgen                                            |
| [Verwerking bekijken  ] [Herkomst bekijken  ]                |
|                                                              |
| Gegevens ophalen met een ander systeem                       |
| [Toegangscode ophalen ] [Koppelingen zoeken ]                |
|                                                              |
| ------------------------------------------------------------ |
| Beheer (alleen voor beheerders)                              |
| [Gebruikers beheren   ] [Platform bewaken   ]                |
+--------------------------------------------------------------+
```

Op een smal scherm staan de vijf stappen en de kaarten onder elkaar.

## Inhoud

De vijf stappen staan altijd op de pagina, elk met één zin.
Onder een stap staan alleen de programma's die in deze omgeving aanstaan.
De namen in het overzicht zijn tekst, en de kaarten eronder zijn de links.

| Stap | Zin |
|:---|:---|
| Bron | Hier ontstaan de gegevens, in de systemen van de organisatie. |
| Verwerking | Het platform haalt de gegevens op, controleert ze en brengt ze samen. |
| Opslag | De gecontroleerde gegevens staan op één plek, met hun eerdere versies. |
| Levering | Andere systemen halen de gegevens op via een beveiligde koppeling. |
| Gebruik | Mensen bekijken de gegevens in dashboards en stellen er vragen aan. |

| Sleutel | Groep | Titel van de link | Omschrijving | Programma | Adres | Stap |
|:---|:---|:---|:---|:---|:---|:---|
| `streamlit` | Gegevens bekijken | Dashboards bekijken | Bekijk de cijfers in grafieken en tabellen. | Streamlit | `streamlit.<domein>` | Gebruik |
| `quarto` | Gegevens bekijken | Rapporten lezen | Lees rapporten met tekst en cijfers. | Quarto | `quarto.<domein>` | Gebruik |
| `marimo` | Gegevens bekijken | Gegevens verkennen | Loop stap voor stap door de gegevens in een notitieboek. | Marimo | `marimo.<domein>` | Gebruik |
| `duckdb` | Gegevens bekijken | Zelf vragen stellen | Stel met SQL een eigen vraag aan de gegevens. | DuckDB UI | `duckdb.<domein>` | Gebruik |
| `openmetadata` | Gegevens bekijken | Gegevens opzoeken | Zoek op welke gegevens er zijn en wat ze betekenen. | OpenMetadata | `openmetadata.<domein>` | Opslag |
| `dagster` | Verwerking volgen | Verwerking bekijken | Zie welke verwerking loopt, klaar is of is mislukt. | Dagster | `dagster.<domein>` | Verwerking |
| `marquez` | Verwerking volgen | Herkomst bekijken | Zie uit welke gegevens een tabel is gemaakt. | Marquez | `marquez.<domein>` | Verwerking |
| `api` | Gegevens ophalen met een ander systeem | Toegangscode ophalen | Haal een tijdelijke code op waarmee een programma gegevens kan opvragen. | API | `api.<domein>/token` | Levering |
| `portal` | Gegevens ophalen met een ander systeem | Koppelingen zoeken | Zoek een koppeling en vraag toegang aan. | Gravitee | `portal.<domein>` | Levering |
| `zitadel` | Beheer | Gebruikers beheren | Beheer accounts, rollen en rechten. | Zitadel | `auth.<domein>` | geen |
| `grafana` | Beheer | Platform bewaken | Bekijk of de onderdelen goed werken. | Grafana | `<domein>/grafana` | geen |

Een groep zonder actieve onderdelen staat niet op de pagina.
De API-gateway zelf heeft geen pagina voor een browser, dus de portal vertegenwoordigt de integratielaag.
Kafka, Kafka Connect en Camel hebben geen ingang en staan om dezelfde reden niet op de pagina.

## Besluiten

**B1. De hub wordt een klein Python-image dat de pagina één keer rendert, bij de start.**
Het image bouwt op `dhi.io/python:3.13`, dat de andere services ook gebruiken, met alleen `jinja2` en `pydantic-settings` uit een dependency-groep `hub`.
De server komt uit de standaardbibliotheek en geeft alleen de gerenderde pagina terug.
nginx met waarden uit een Traefik-header viel af, omdat de configuratie dan verspreid staat over Traefik, nginx en de pagina.
Een Helm-sjabloon viel af, omdat Compose dat sjabloon niet kan lezen.

**B2. Compose en de chart geven dezelfde omgevingsvariabelen door.**

| Variabele | Compose | Chart |
|:---|:---|:---|
| `HUB_NAME` | `PLATFORM_NAME` uit `.env`, standaard `Dataplatform` | `hub.platformName`, standaard `Dataplatform` |
| `HUB_DOMAIN` | `SRDP_DOMAIN` | `global.domain` |
| `HUB_COMPONENTS__<SLEUTEL>` | `true` in het Compose-bestand dat het onderdeel start | `.Values.<onderdeel>.enabled` |
| `HUB_PROFILES` | `COMPOSE_PROFILES` | niet gezet |

Een onderdeel dat niet genoemd is, staat uit.
Een onbekende sleutel, een leeg domein of een ongeldig domein stopt de container met een fout.
`HUB_PROFILES` zet `grafana` aan met het profiel `monitoring`, en `openmetadata` met het profiel `openmetadata`.
Op de Beelink draait de monitoring zonder profiel, dus daar zet `docker-compose.beelink.yml` de sleutel `grafana` aan.
De integratielaag zet in `docker-compose.integration.yml` de sleutel `portal` aan.

**B3. Op dev staan OpenMetadata en de portal niet op de pagina.**
OpenMetadata heeft op dev alleen het adres `openmetadata.ops.<domein>` op het private netwerk, en de portal heeft geen ingang zolang #444 open is.
De chart zet deze twee sleutels daarom niet.
#444 zet `portal` aan zodra de ingang er is.

**B4. Het hub-image wordt een project-image met de naam `platform-hub`.**
De chart haalt het uit `global.projectRegistry` met de chartversie als tag, net als `srdp-platform-setup`.
De naam `hub` blijft van het upstream-image.
`platform-release.yml` publiceert het nieuwe image.

**B5. De pagina is één HTML-bestand zonder andere bestanden.**
De stijl staat in de pagina, het lettertype is dat van het systeem en het pictogram is een eigen SVG in een `data:`-adres.
De map `services/hub/assets/` met het logo en de boom van SRDP verdwijnt.
Elke kaart houdt de klasse `card`, omdat de opnames van #447 en #512 daarop wachten.

**B6. Toegankelijkheid.**
De taal van de pagina is `nl`.
Er is één `h1`, elke groep heeft een `h2`, en de stappen staan in een geordende lijst.
Een kaart is één link met een zichtbare focusrand.
De pagina past zonder horizontaal schuiven op 320 pixels breed.
Tekst heeft een contrast van minstens 4,5 op 1, en de focusrand van minstens 3 op 1.

## Bewijs

- Tests controleren de tekst, de volgorde, de links, de uitstaande onderdelen en het contrast.
- Tests op Compose en op de chart lezen de variabelen uit de gerenderde configuratie en renderen daarmee de pagina.
- Op de Beelink-stack opent een ingelogde browser elke link. De pull request krijgt schermafbeeldingen op 1280 en 375 pixels breed.
- De controle op dev kan pas na een chartrelease. De pull request noemt dat deel als "after merge".

## Buiten dit issue

- De naam `srdp` in hostnamen, images en code is #462.
- De nieuwe opname is #512. Dat issue krijgt een melding zodra de pagina op `main` staat.
- De ingang van de gateway en de portal op dev is #444.
