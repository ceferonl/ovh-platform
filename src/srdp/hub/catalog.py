"""The components of the platform and their texts on the start page."""

from enum import StrEnum

from pydantic import BaseModel


class Component(StrEnum):
    """Key of a component that an environment can run."""

    STREAMLIT = "streamlit"
    QUARTO = "quarto"
    MARIMO = "marimo"
    DUCKDB = "duckdb"
    OPENMETADATA = "openmetadata"
    DAGSTER = "dagster"
    MARQUEZ = "marquez"
    API = "api"
    PORTAL = "portal"
    ZITADEL = "zitadel"
    GRAFANA = "grafana"


class Stage(StrEnum):
    """Step on the way of the data, in the order of the data."""

    SOURCE = "Bron"
    PROCESSING = "Verwerking"
    STORAGE = "Opslag"
    DELIVERY = "Levering"
    USE = "Gebruik"


class Group(StrEnum):
    """Task group of the links, in the order of the page."""

    VIEW = "Gegevens bekijken"
    FOLLOW = "Verwerking volgen"
    FETCH = "Gegevens ophalen met een ander systeem"
    ADMIN = "Beheer"


class Entry(BaseModel, frozen=True):
    """One link on the start page.

    An empty host is the bare domain. A component without a stage is not part of the way of the data.
    """

    component: Component
    group: Group
    title: str
    description: str
    program: str
    host: str
    path: str = ""
    stage: Stage | None = None


STAGE_TEXTS: dict[Stage, str] = {
    Stage.SOURCE: "Hier ontstaan de gegevens, in de systemen van de organisatie.",
    Stage.PROCESSING: "Het platform haalt de gegevens op, controleert ze en brengt ze samen.",
    Stage.STORAGE: "De gecontroleerde gegevens staan op één plek, met hun eerdere versies.",
    Stage.DELIVERY: "Andere systemen halen de gegevens op via een beveiligde koppeling.",
    Stage.USE: "Mensen bekijken de gegevens in dashboards en stellen er vragen aan.",
}

ENTRIES: tuple[Entry, ...] = (
    Entry(
        component=Component.STREAMLIT,
        group=Group.VIEW,
        title="Dashboards bekijken",
        description="Bekijk de cijfers in grafieken en tabellen.",
        program="Streamlit",
        host="streamlit",
        stage=Stage.USE,
    ),
    Entry(
        component=Component.QUARTO,
        group=Group.VIEW,
        title="Rapporten lezen",
        description="Lees rapporten met tekst en cijfers.",
        program="Quarto",
        host="quarto",
        stage=Stage.USE,
    ),
    Entry(
        component=Component.MARIMO,
        group=Group.VIEW,
        title="Gegevens verkennen",
        description="Loop stap voor stap door de gegevens in een notitieboek.",
        program="Marimo",
        host="marimo",
        stage=Stage.USE,
    ),
    Entry(
        component=Component.DUCKDB,
        group=Group.VIEW,
        title="Zelf vragen stellen",
        description="Stel met SQL een eigen vraag aan de gegevens.",
        program="DuckDB UI",
        host="duckdb",
        stage=Stage.USE,
    ),
    Entry(
        component=Component.OPENMETADATA,
        group=Group.VIEW,
        title="Gegevens opzoeken",
        description="Zoek op welke gegevens er zijn en wat ze betekenen.",
        program="OpenMetadata",
        host="openmetadata",
        stage=Stage.STORAGE,
    ),
    Entry(
        component=Component.DAGSTER,
        group=Group.FOLLOW,
        title="Verwerking bekijken",
        description="Zie welke verwerking loopt, klaar is of is mislukt.",
        program="Dagster",
        host="dagster",
        stage=Stage.PROCESSING,
    ),
    Entry(
        component=Component.MARQUEZ,
        group=Group.FOLLOW,
        title="Herkomst bekijken",
        description="Zie uit welke gegevens een tabel is gemaakt.",
        program="Marquez",
        host="marquez",
        stage=Stage.PROCESSING,
    ),
    Entry(
        component=Component.API,
        group=Group.FETCH,
        title="Toegangscode ophalen",
        description="Haal een tijdelijke code op waarmee een programma gegevens kan opvragen.",
        program="API",
        host="api",
        path="/token",
        stage=Stage.DELIVERY,
    ),
    Entry(
        component=Component.PORTAL,
        group=Group.FETCH,
        title="Koppelingen zoeken",
        description="Zoek een koppeling en lees de documentatie.",
        program="Gravitee",
        host="portal",
        stage=Stage.DELIVERY,
    ),
    Entry(
        component=Component.ZITADEL,
        group=Group.ADMIN,
        title="Gebruikers beheren",
        description="Beheer accounts, rollen en rechten.",
        program="Zitadel",
        host="auth",
    ),
    Entry(
        component=Component.GRAFANA,
        group=Group.ADMIN,
        title="Platform bewaken",
        description="Bekijk of de onderdelen goed werken.",
        program="Grafana",
        host="",
        path="/grafana",
    ),
)

PROFILE_COMPONENTS: dict[str, Component] = {
    "monitoring": Component.GRAFANA,
    "openmetadata": Component.OPENMETADATA,
}
