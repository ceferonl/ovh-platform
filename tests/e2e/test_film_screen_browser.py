"""Tests of `FilmScreen` in a real Chromium, skipped when the browser is not installed."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from film_screen import FilmScreen
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, sync_playwright
from secret_guard import SecretGuard, SecretLeakError

FLASH_SCRIPT = """() => {
  document.body.textContent = "host 10.0.0.1";
  setTimeout(() => { document.body.textContent = "schoon"; }, 1500);
}"""
SHADOW_SCRIPT = """(inner) => {
  const host = document.body.appendChild(document.createElement("div"));
  host.attachShadow({ mode: "open" }).innerHTML = inner;
}"""


@pytest.fixture
def page() -> Iterator[Page]:
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except PlaywrightError:
            pytest.skip("Chromium is not installed")
        yield browser.new_page()
        browser.close()


def _film(page: Page, folder: Path, html: str) -> None:
    page.set_content(html)
    FilmScreen(page, SecretGuard({}), folder).film("01", ("Stap een.",), "gezien")


def test_clean_page_is_filmed(page: Page, tmp_path: Path) -> None:
    """A clean page gives a video file."""
    _film(page, tmp_path, "<style>p::after { content: '' }</style><p>schoon</p>")

    assert (tmp_path / "01.webm").stat().st_size > 0


@pytest.mark.parametrize(
    "shown",
    [
        "<input placeholder='iemand@example.org'>",
        "<textarea placeholder='iemand@example.org'></textarea>",
    ],
    ids=["input", "textarea"],
)
def test_placeholder_is_found(page: Page, tmp_path: Path, shown: str) -> None:
    """A visible placeholder counts as shown."""
    with pytest.raises(SecretLeakError, match="email in 01 field"):
        _film(page, tmp_path, shown)


@pytest.mark.parametrize(
    ("shadow", "place"),
    [
        ("iemand@example.org", "text"),
        ("<p>iemand@example.org</p>", "text"),
        ("<input value='iemand@example.org'>", "field"),
    ],
    ids=["text-node", "element", "field"],
)
def test_shadow_root_is_read(page: Page, tmp_path: Path, shadow: str, place: str) -> None:
    """Text and fields inside an open shadow root count as shown."""
    page.set_content("<body></body>")
    page.evaluate(SHADOW_SCRIPT, shadow)

    with pytest.raises(SecretLeakError, match=f"email in 01 {place}"):
        FilmScreen(page, SecretGuard({}), tmp_path).film("01", ("Stap een.",), "gezien")


def test_value_that_disappears_is_found(page: Page, tmp_path: Path) -> None:
    """An address that shows during a pause and goes away stops the film."""
    page.set_content("<body>schoon</body>")
    screen = FilmScreen(page, SecretGuard({}), tmp_path)

    def during() -> None:
        page.evaluate(FLASH_SCRIPT)
        screen.pause(3)

    with pytest.raises(SecretLeakError, match="ipv4"):
        screen.film("01", ("Stap een.",), "gezien", during=during)

    assert list(tmp_path.iterdir()) == []
