import re
from html.parser import HTMLParser

import pytest

from srdp.hub.catalog import Component
from srdp.hub.page import render_page

ALL = frozenset(Component)


class Page(HTMLParser):
    """Collect the parts of the start page that a reader sees."""

    def __init__(self, document: str) -> None:
        """Parse the document."""
        super().__init__()
        self.title = ""
        self.h1 = ""
        self.text: list[str] = []
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.stages: list[str] = []
        self.sentences: list[str] = []
        self.programs: dict[str, list[str]] = {}
        self.groups: list[str] = []
        self.group_links: dict[str, list[str]] = {}
        self.hrefs: dict[str, str] = {}
        self.cards: dict[str, list[str]] = {}
        self._open: list[tuple[str, list[str]]] = []
        self._card = ""
        self.feed(document)

    def handle_starttag(self, tag, attrs):
        """Record the tag, and start a card at a link."""
        attributes = {key: value or "" for key, value in attrs}
        self.tags.append((tag, attributes))
        if tag in {"meta", "link"}:
            return
        self._open.append((tag, attributes.get("class", "").split()))
        if tag == "a":
            self._card = attributes["id"]
            self.hrefs[self._card] = attributes["href"]
            self.cards[self._card] = []
            self.group_links[self.groups[-1]].append(self._card)

    def handle_endtag(self, tag):
        """Close the tag."""
        self._open.pop()
        if tag == "a":
            self._card = ""

    def _inside(self, tag: str, css_class: str) -> bool:
        return any(name == tag and css_class in classes for name, classes in self._open)

    def handle_data(self, data):
        """File the text under the part it belongs to."""
        text = data.strip()
        if not text or not self._open:
            return
        tag = self._open[-1][0]
        if tag == "style":
            return
        self.text.append(text)
        in_stages = self._inside("ol", "stages")
        if tag == "title":
            self.title += text
        elif tag == "h1":
            self.h1 += text
        elif self._card:
            self.cards[self._card].append(text)
        elif tag == "h2" and self._inside("section", "group"):
            self.groups.append(text)
            self.group_links[text] = []
        elif in_stages and tag == "h3":
            self.stages.append(text)
        elif in_stages and tag == "p":
            self.sentences.append(text)
        elif in_stages and tag == "li":
            self.programs.setdefault(self.stages[-1], []).append(text)


def page_for(active, name="Dataplatform"):
    return Page(render_page(name, "example.test", active))


def test_page_never_shows_srdp():
    assert "srdp" not in render_page("Dataplatform", "example.test", ALL).lower()


def test_page_uses_the_configured_name():
    """HTML in the name shows as text."""
    page = page_for(ALL, name="Mijn & Co <b>")

    assert page.title == page.h1 == "Mijn & Co <b>"


def test_page_explains_the_platform():
    page = page_for(ALL)

    assert (
        "Dit platform verzamelt gegevens uit bronsystemen, controleert ze en maakt ze klaar voor gebruik." in page.text
    )
    assert "De weg van de gegevens" in page.text
    assert "Voor deze onderdelen heb je beheerrechten nodig." in page.text


def test_stages_follow_the_data():
    page = page_for(frozenset())

    assert page.stages == ["Bron", "Verwerking", "Opslag", "Levering", "Gebruik"]
    assert page.sentences == [
        "Hier ontstaan de gegevens, in de systemen van de organisatie.",
        "Het platform haalt de gegevens op, controleert ze en brengt ze samen.",
        "De gecontroleerde gegevens staan op één plek, met hun eerdere versies.",
        "Andere systemen halen de gegevens op via een beveiligde koppeling.",
        "Mensen bekijken de gegevens in dashboards en stellen er vragen aan.",
    ]


def test_stage_lists_only_active_programs():
    page = page_for({Component.DAGSTER, Component.STREAMLIT})

    assert page.programs == {"Verwerking": ["Dagster"], "Gebruik": ["Streamlit"]}


def test_stages_list_every_program():
    assert page_for(ALL).programs == {
        "Verwerking": ["Dagster", "Marquez"],
        "Opslag": ["OpenMetadata"],
        "Levering": ["API", "Gravitee"],
        "Gebruik": ["Streamlit", "Quarto", "Marimo", "DuckDB UI"],
    }


def test_links_open_the_same_environment():
    assert page_for(ALL).hrefs == {
        "streamlit": "https://streamlit.example.test",
        "quarto": "https://quarto.example.test",
        "marimo": "https://marimo.example.test",
        "duckdb": "https://duckdb.example.test",
        "openmetadata": "https://openmetadata.example.test",
        "dagster": "https://dagster.example.test",
        "marquez": "https://marquez.example.test",
        "api": "https://api.example.test/token",
        "portal": "https://portal.example.test",
        "zitadel": "https://auth.example.test",
        "grafana": "https://example.test/grafana",
    }


def test_inactive_component_is_absent():
    page = page_for(ALL - {Component.MARQUEZ})

    assert "marquez" not in page.hrefs
    assert not any("Marquez" in text for text in page.text)


def test_every_link_has_title_and_description():
    """Each card holds title, description and program, in that order."""
    assert page_for(ALL).cards == {
        "streamlit": ["Dashboards bekijken", "Bekijk de cijfers in grafieken en tabellen.", "Streamlit"],
        "quarto": ["Rapporten lezen", "Lees rapporten met tekst en cijfers.", "Quarto"],
        "marimo": ["Gegevens verkennen", "Loop stap voor stap door de gegevens in een notitieboek.", "Marimo"],
        "duckdb": ["Zelf vragen stellen", "Stel met SQL een eigen vraag aan de gegevens.", "DuckDB UI"],
        "openmetadata": [
            "Gegevens opzoeken",
            "Zoek op welke gegevens er zijn en wat ze betekenen.",
            "OpenMetadata",
        ],
        "dagster": ["Verwerking bekijken", "Zie welke verwerking loopt, klaar is of is mislukt.", "Dagster"],
        "marquez": ["Herkomst bekijken", "Zie uit welke gegevens een tabel is gemaakt.", "Marquez"],
        "api": [
            "Toegangscode ophalen",
            "Haal een tijdelijke code op waarmee een programma gegevens kan opvragen.",
            "API",
        ],
        "portal": ["Koppelingen zoeken", "Zoek een koppeling en lees de documentatie.", "Gravitee"],
        "zitadel": ["Gebruikers beheren", "Beheer accounts, rollen en rechten.", "Zitadel"],
        "grafana": ["Platform bewaken", "Bekijk of de onderdelen goed werken.", "Grafana"],
    }


def test_every_link_is_a_card():
    """The demo recordings wait on a.card."""
    links = [attrs for tag, attrs in page_for(ALL).tags if tag == "a"]

    assert [attrs.get("class") for attrs in links] == ["card"] * 11


def test_lists_keep_their_role():
    """Safari drops the list role of a list without markers."""
    lists = [attrs for tag, attrs in page_for(ALL).tags if tag in {"ol", "ul"}]

    assert lists
    assert all(attrs.get("role") == "list" for attrs in lists)


def test_admin_is_the_last_group():
    page = page_for(ALL)

    assert page.groups == [
        "Gegevens bekijken",
        "Verwerking volgen",
        "Gegevens ophalen met een ander systeem",
        "Beheer",
    ]
    assert page.group_links["Beheer"] == ["zitadel", "grafana"]


def test_only_zitadel_leaves_one_group():
    page = page_for({Component.ZITADEL})

    assert page.groups == ["Beheer"]


def test_page_loads_nothing():
    """The page is one file without other files."""
    document = render_page("Dataplatform", "example.test", ALL)
    page = Page(document)

    assert not {tag for tag, _ in page.tags} & {"script", "img", "iframe"}
    assert [attrs["rel"] for tag, attrs in page.tags if tag == "link"] == ["icon"]
    assert next(attrs["href"] for tag, attrs in page.tags if tag == "link").startswith("data:image/svg+xml")
    assert "@import" not in document
    assert "url(" not in document


def test_page_is_dutch_and_fits_a_phone():
    page = page_for(ALL)

    assert ("html", {"lang": "nl"}) in page.tags
    assert ("meta", {"name": "viewport", "content": "width=device-width, initial-scale=1"}) in page.tags
    assert [tag for tag, _ in page.tags].count("h1") == 1


def luminance(color: str) -> float:
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    red, green, blue = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


@pytest.mark.parametrize(
    ("text", "background", "minimum"),
    [
        ("ink", "paper", 4.5),
        ("muted", "paper", 4.5),
        ("ink", "card", 4.5),
        ("muted", "card", 4.5),
        ("ink", "card-hover", 4.5),
        ("muted", "card-hover", 4.5),
        ("focus", "paper", 3),
        ("focus", "card", 3),
    ],
)
def test_colors_have_contrast(text, background, minimum):
    """WCAG contrast ratio of the colors in :root."""
    document = render_page("Dataplatform", "example.test", ALL)
    colors = dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-f]{6});", document))
    light, dark = sorted((luminance(colors[text]), luminance(colors[background])), reverse=True)

    assert (light + 0.05) / (dark + 0.05) >= minimum
