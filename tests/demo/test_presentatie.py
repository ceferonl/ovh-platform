"""Tests for the reveal.js presentation under demo/presentatie/."""

import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache
from html.parser import HTMLParser
from pathlib import Path

from record_session import VIDEO_NAME

REPO_ROOT = Path(__file__).resolve().parents[2]
DECK_DIR = REPO_ROOT / "demo" / "presentatie"
INDEX = DECK_DIR / "index.html"
README = DECK_DIR / "README.md"
DRAAIBOEK = REPO_ROOT / "docs" / "demo" / "draaiboek.md"
OPNAME = REPO_ROOT / "docs" / "demo" / "opname.md"
TL1_SLIDES = re.compile(r"De presentatie, slide (\d+) tot en met (\d+)")
TL2_SLIDES = re.compile(r"De presentatie, slide (\d+) en (\d+)")
RECORDING_SLIDE_DRAAIBOEK = re.compile(r"slide (\d+) van de presentatie \(anker `#/opname`")
SLIDE_NUMBER = re.compile(r"\bslide (\d+)")
TL2_SLIDE_IDS = ("bouwblokken", "niet-gedekt")
USECASE_NUMBER = re.compile(r"\d")
ALL_USECASES = "Alle usecases"
RECORDING_HREF = "#/opname"
SUBSTITUTE_STEP = "SB-V"
SUBSTITUTE_NOTE = "gepland in #98"
UPSTREAM_DIRS: tuple[str, ...] = ("vendor", "fonts", "brand")
BRAND_SVGS: tuple[str, ...] = ("cefero-lockup-light.svg", "cefero-verbinden.svg", "cefero-datastroom.svg")
LICENCES: tuple[str, ...] = ("vendor/reveal/LICENSE", "fonts/OFL-geist.txt", "fonts/OFL-fraunces.txt")
VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
)
TABLE_HEADER_LINES = 2
REFERENCE = re.compile(
    r"""\b(?:src|href)\s*=\s*["']([^"']*)["']"""
    r"""|url\(\s*["']?([^"')]*)"""
    r"""|@import\s+(?:url\()?\s*["']?([^"');\s]*)""",
)
EXTERNAL_PREFIXES: tuple[str, ...] = ("http:", "https:", "//")
ABSOLUTE_PREFIXES: tuple[str, ...] = ("/", "file:")


@dataclass
class _Element:
    """An HTML element with its attributes and its children and text in source order."""

    tag: str
    attrs: dict[str, str | None]
    parts: list["_Element | str"] = field(default_factory=list)

    def iter(self) -> Iterator["_Element"]:
        """Yield this element and every descendant element, depth first."""
        yield self
        for part in self.parts:
            if isinstance(part, _Element):
                yield from part.iter()

    def text(self) -> str:
        """Return the text of this element and its descendants, with whitespace collapsed."""
        pieces = [part if isinstance(part, str) else part.text() for part in self.parts]
        return " ".join(" ".join(pieces).split())

    def classes(self) -> set[str]:
        """Return the class names of this element."""
        return set((self.attrs.get("class") or "").split())


class _TreeBuilder(HTMLParser):
    """Build an `_Element` tree from HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.root = _Element("#root", {})
        self._stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        element = _Element(tag, dict(attrs))
        self._stack[-1].parts.append(element)
        if tag not in VOID_TAGS:
            self._stack.append(element)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._stack[-1].parts.append(_Element(tag, dict(attrs)))

    def handle_endtag(self, tag: str) -> None:
        for depth in range(len(self._stack) - 1, 0, -1):
            if self._stack[depth].tag == tag:
                del self._stack[depth:]
                return

    def handle_data(self, data: str) -> None:
        self._stack[-1].parts.append(data)


@cache
def _deck() -> _Element:
    """Return the parsed index.html."""
    builder = _TreeBuilder()
    builder.feed(INDEX.read_text(encoding="utf-8"))
    builder.close()
    return builder.root


def _slides() -> list[_Element]:
    """Return the top-level sections, the direct children of `div.slides`."""
    container = next(e for e in _deck().iter() if e.tag == "div" and "slides" in e.classes())
    return [part for part in container.parts if isinstance(part, _Element) and part.tag == "section"]


def _slide(slide_id: str) -> _Element:
    """Return the top-level section with this id.

    Raises:
        KeyError: When no top-level section has this id.
    """
    for slide in _slides():
        if slide.attrs.get("id") == slide_id:
            return slide
    raise KeyError(slide_id)


def _child_text(element: _Element, class_name: str) -> str:
    """Return the text of the first descendant with this class.

    Raises:
        KeyError: When no descendant has this class.
    """
    for child in element.iter():
        if class_name in child.classes():
            return child.text()
    raise KeyError(class_name)


def _deck_steps() -> dict[str, str]:
    """Return each data-step id with its .step-title text, in first-seen order.

    Raises:
        AssertionError: When an id has two titles or a .step-id that differs from it.
    """
    steps: dict[str, str] = {}
    for element in _deck().iter():
        step_id = element.attrs.get("data-step")
        if step_id is None:
            continue
        assert _child_text(element, "step-id") == step_id
        title = _child_text(element, "step-title")
        assert steps.setdefault(step_id, title) == title, step_id
    return steps


def _draaiboek_section(title: str) -> str:
    """Return the draaiboek text between `## <title>` and the next H2 heading."""
    text = DRAAIBOEK.read_text(encoding="utf-8")
    body = text.split(f"\n## {title}\n", 1)[1]
    return body.split("\n## ", 1)[0]


def _draaiboek_rows(title: str) -> list[list[str]]:
    """Return the table rows of a draaiboek section, without header rows and with `*` stripped."""
    lines = [line for line in _draaiboek_section(title).splitlines() if line.startswith("|")]
    return [
        [cell.strip().strip("*").strip() for cell in line.strip().strip("|").split("|")]
        for line in lines[TABLE_HEADER_LINES:]
    ]


def _references(path: Path) -> list[str]:
    """Return every src, href, url() and @import target in a file."""
    text = path.read_text(encoding="utf-8")
    return [next(group for group in match.groups() if group is not None).strip() for match in REFERENCE.finditer(text)]


def _deck_files(*suffixes: str) -> list[Path]:
    """Return the files under demo/presentatie with one of these suffixes."""
    return sorted(path for path in DECK_DIR.rglob("*") if path.suffix in suffixes)


def test_steps_match_draaiboek() -> None:
    """data-step ids and their .step-title texts follow the draaiboek layout, in order."""
    layout = [(row[0], row[3]) for row in _draaiboek_rows("Indeling") if "-" in row[0]]
    deck = [(step_id, title) for step_id, title in _deck_steps().items() if step_id != SUBSTITUTE_STEP]
    assert len(layout) == 18
    assert deck == layout


def test_substitute_step_while_named() -> None:
    """SB-V is in the deck exactly when the draaiboek has a '#### SB-V' heading, after SB-4."""
    headings = re.findall(r"^#### SB-V (.+)$", DRAAIBOEK.read_text(encoding="utf-8"), flags=re.MULTILINE)
    steps = _deck_steps()
    ids = list(steps)
    if not headings:
        assert SUBSTITUTE_STEP not in ids
        return
    assert SUBSTITUTE_STEP in ids
    assert ids.index(SUBSTITUTE_STEP) == ids.index("SB-4") + 1
    assert steps[SUBSTITUTE_STEP] == headings[0]
    item = next(e for e in _deck().iter() if e.attrs.get("data-step") == SUBSTITUTE_STEP)
    assert SUBSTITUTE_NOTE in item.text()


def test_every_slide_links_to_recording() -> None:
    """Every top-level section except the first and #opname has an <a href="#/opname">."""
    slides = [s for s in _slides()[1:] if s.attrs.get("id") != "opname"]
    assert slides
    for index, slide in enumerate(slides, start=2):
        links = [e for e in slide.iter() if e.tag == "a" and e.attrs.get("href") == RECORDING_HREF]
        assert links, f"slide {index} ({slide.attrs.get('id')})"


def test_recording_slide_has_video() -> None:
    """#opname has <video src="demo-keten.webm" controls> without autoplay or data-autoplay."""
    slide = _slide("opname")
    videos = [e for e in slide.iter() if e.tag == "video"]
    assert len(videos) == 1
    video = videos[0]
    assert video.attrs.get("src") == VIDEO_NAME
    assert "controls" in video.attrs
    assert not {"autoplay", "data-autoplay"} & set(video.attrs)
    assert "data-autoplay" not in slide.attrs


def test_nothing_external() -> None:
    """No src, href, url() or @import in html, css or svg starts with http:, https: or //."""
    files = _deck_files(".html", ".css", ".svg")
    assert INDEX in files
    external = [
        (path.name, ref) for path in files for ref in _references(path) if ref.lower().startswith(EXTERNAL_PREFIXES)
    ]
    assert not external


def test_paths_are_relative() -> None:
    """No src, href or url() starts with / or file:, so a folder with spaces works."""
    files = _deck_files(".html", ".css")
    assert INDEX in files
    absolute = [
        (path.name, ref) for path in files for ref in _references(path) if ref.lower().startswith(ABSOLUTE_PREFIXES)
    ]
    assert not absolute


def test_local_references_exist() -> None:
    """Every relative src, href and url() in index.html and style.css names an existing file."""
    missing = [
        (path.name, ref)
        for path in (INDEX, DECK_DIR / "style.css")
        for ref in _references(path)
        if ref
        and not ref.startswith(("#", "data:"))
        and ref != VIDEO_NAME
        and not (path.parent / ref.split("#")[0]).is_file()
    ]
    assert not missing


def test_building_blocks_on_slide() -> None:
    """Every building block of the draaiboek table is on the slide #bouwblokken."""
    names = [row[0].replace("`", "") for row in _draaiboek_rows("Bouwblokken per usecase")]
    slide_text = _slide("bouwblokken").text()
    assert len(names) == 19
    assert [name for name in names if name not in slide_text] == []


def _block_cards() -> dict[str, tuple[str, str]]:
    """Return each block name on #bouwblokken with the heading of its card and the text of its item."""
    cards = [e for e in _slide("bouwblokken").iter() if e.tag == "div" and "card" in e.classes()]
    found: dict[str, tuple[str, str]] = {}
    for card in cards:
        heading = next(e for e in card.iter() if e.tag == "h3").text()
        for item in (e for e in card.iter() if e.tag == "li"):
            found[_child_text(item, "block-name")] = (heading, item.text())
    return found


def test_blocks_in_usecase_cards() -> None:
    """A block of one or two usecases sits in the card of the first, and its item names the second."""
    cards = _block_cards()
    for row in _draaiboek_rows("Bouwblokken per usecase"):
        name, usecases = row[0].replace("`", ""), sorted(set(USECASE_NUMBER.findall(row[1])))
        heading, item = cards[name]
        if len(usecases) in {1, 2}:
            assert heading.startswith(f"Usecase {usecases[0]}:"), name
            assert all(f"usecase {other}" in item for other in usecases[1:]), name
        else:
            assert heading == ALL_USECASES, name


def test_brand_svgs_fixed_light() -> None:
    """No SVG in demo/presentatie holds prefers-color-scheme."""
    svgs = _deck_files(".svg")
    assert {path.name for path in svgs} >= set(BRAND_SVGS)
    assert [path.name for path in svgs if "prefers-color-scheme" in path.read_text(encoding="utf-8")] == []


def test_one_demo_date_slot() -> None:
    """index.html has one empty element with data-demo-date."""
    slots = [e for e in _deck().iter() if "data-demo-date" in e.attrs]
    assert len(slots) == 1
    assert not slots[0].attrs["data-demo-date"]
    assert slots[0].text() == ""


def test_licences_next_to_assets() -> None:
    """vendor/reveal/LICENSE, fonts/OFL-geist.txt and fonts/OFL-fraunces.txt exist."""
    assert [name for name in LICENCES if not (DECK_DIR / name).is_file() or not (DECK_DIR / name).stat().st_size] == []


def test_readme_lists_upstream_sha256() -> None:
    """README.md names the sha256 of every file under vendor/, fonts/ and brand/."""
    readme = README.read_text(encoding="utf-8")
    upstream = [path for name in UPSTREAM_DIRS for path in (DECK_DIR / name).rglob("*") if path.is_file()]
    assert len(upstream) == 10
    assert [p.name for p in upstream if hashlib.sha256(p.read_bytes()).hexdigest() not in readme] == []


def _slide_number(slide_id: str) -> int:
    """Return the 1-based number of the top-level section with this id."""
    return [slide.attrs.get("id") for slide in _slides()].index(slide_id) + 1


def _one_match(pattern: re.Pattern[str], text: str) -> re.Match[str]:
    """Return the only match of a pattern in a text."""
    matches = list(pattern.finditer(text))
    assert len(matches) == 1, pattern.pattern
    return matches[0]


def test_tl_slide_numbers_match_deck() -> None:
    """The draaiboek names the chain slides for TL-1 and #bouwblokken and #niet-gedekt for TL-2."""
    text = DRAAIBOEK.read_text(encoding="utf-8")
    first, last = (int(number) for number in _one_match(TL1_SLIDES, text).groups())
    chain = [number for number, slide in enumerate(_slides(), start=1) if "chain-slide" in slide.classes()]
    assert chain == list(range(first, last + 1))
    tl2 = [int(number) for number in _one_match(TL2_SLIDES, text).groups()]
    assert tl2 == [_slide_number(slide_id) for slide_id in TL2_SLIDE_IDS]


def test_recording_slide_number_matches() -> None:
    """Every slide number in opname.md and the fallback rule of the draaiboek is the number of #opname."""
    recording = _slide_number("opname")
    fallback = _one_match(RECORDING_SLIDE_DRAAIBOEK, DRAAIBOEK.read_text(encoding="utf-8"))
    assert int(fallback[1]) == recording
    numbers = [int(number) for number in SLIDE_NUMBER.findall(OPNAME.read_text(encoding="utf-8"))]
    assert numbers
    assert set(numbers) == {recording}
