"""Tests for the pages with the diagram of a video."""

import pytest
from overview import Box, Lane, Moment, Overview, Part, Picture, overview_page

SOURCE = Part(key="source", title="Bron & co", detail="HR-database")
GOLD = Part(key="gold", title="Goud", detail="klaar voor gebruik")
DIAGRAM = Overview(lanes=(Lane(title="Keten", parts=(SOURCE, GOLD)),))


def test_active_part_is_marked():
    """Only the part that follows in the video has the mark."""
    page = overview_page(DIAGRAM, Moment(heading="Deel 1", active=frozenset({"gold"})))
    assert '<div class="part active"><b>Goud</b>' in page
    assert '<div class="part"><b>Bron &amp; co</b>' in page


def test_fault_is_announced():
    """The page shows the warning and the part that fails."""
    page = overview_page(DIAGRAM, Moment(heading="Deel 2", fault="gold", warning="Let op: een storing"))
    assert '<div class="part fault"><b>Goud</b>' in page
    assert '<p class="warning">Let op: een storing</p>' in page


def test_ring_only_around_active_part():
    """The picture has a ring for the marked part and not for the other."""
    boxes = {key: (Box(x=x, y=5, width=20, height=10),) for key, x in (("source", 10), ("gold", 50))}
    diagram = DIAGRAM.model_copy(update={"picture": Picture(png=b"png", boxes=boxes)})
    page = overview_page(diagram, Moment(heading="Deel 1", active=frozenset({"gold"})))
    assert page.count('class="ring"') == 1
    assert "left:47.0px" in page


@pytest.mark.parametrize("moment", [Moment(heading="x", active=frozenset({"api"})), Moment(heading="x", fault="api")])
def test_unknown_part_is_refused(moment: Moment):
    """A mark on a part that the diagram lacks is an error."""
    with pytest.raises(ValueError, match="api"):
        overview_page(DIAGRAM, moment)
