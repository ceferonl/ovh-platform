"""Local pages with a diagram of the parts of a video, for the start of the video and the start of each part."""

import base64
import html
from collections.abc import Collection, Mapping

from pydantic import BaseModel
from recording_plan import ACCENT, BACKGROUND, RAISED, TEXT

FAULT = "#B3261E"
RING_PIXELS = 3
# The AI label covers the top right corner, and a player shows the subtitles over the lowest part.
STYLE = f"""
html, body {{ margin: 0; height: 100%; }}
body {{ background: {BACKGROUND}; color: {TEXT}; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }}
main {{ box-sizing: border-box; height: 610px; padding: 32px 40px 0; display: flex; flex-direction: column; }}
h1 {{ font-size: 40px; line-height: 1.15; margin: 0 0 6px; max-width: 900px; }}
.intro {{ font-size: 24px; margin: 0; max-width: 900px; }}
.lanes {{ flex: 1; display: flex; flex-direction: column; justify-content: center; gap: 22px; }}
.lane h2 {{ font-size: 22px; margin: 0 0 8px; }}
.parts {{ display: flex; align-items: stretch; }}
.part {{
  flex: 1 1 0; min-width: 0; background: {RAISED}; border: 3px solid #CFC4B2; border-radius: 10px;
  padding: 12px 8px; text-align: center;
}}
.part b {{ display: block; font-size: 22px; line-height: 1.2; }}
.part span {{ display: block; font-size: 17px; line-height: 1.25; margin-top: 6px; }}
.part.active {{ background: {ACCENT}; border-color: {ACCENT}; }}
.part.fault {{ border: 3px dashed {FAULT}; }}
.arrow {{ flex: 0 0 26px; align-self: center; text-align: center; font-size: 24px; font-weight: 700; }}
.warning {{ background: {FAULT}; color: #FFF; font-size: 26px; font-weight: 700; padding: 14px 20px; margin: 0; }}
.picture {{ position: relative; margin: 0; align-self: center; }}
.picture img {{ display: block; }}
.ring {{ position: absolute; border: {RING_PIXELS}px solid {ACCENT}; border-radius: 4px; }}
"""


class Part(BaseModel, frozen=True):
    """One box of the diagram: what it is, and the program or the detail below it."""

    key: str
    title: str
    detail: str


class Lane(BaseModel, frozen=True):
    """One row of boxes with arrows from left to right. An empty title shows no heading."""

    title: str = ""
    parts: tuple[Part, ...]


class Box(BaseModel, frozen=True):
    """A rectangle in pixels of a picture."""

    x: float
    y: float
    width: float
    height: float


class Picture(BaseModel, frozen=True):
    """A PNG picture with, per part, the rectangles that belong to it."""

    png: bytes
    boxes: Mapping[str, tuple[Box, ...]]


class Overview(BaseModel, frozen=True):
    """The diagram of one video."""

    lanes: tuple[Lane, ...]
    picture: Picture | None = None


class Moment(BaseModel, frozen=True):
    """The texts and the marked parts of one showing of the diagram."""

    heading: str
    intro: str = ""
    active: frozenset[str] = frozenset()
    fault: str = ""
    warning: str = ""


def _part_html(part: Part, moment: Moment) -> str:
    marks = [("active", part.key in moment.active), ("fault", part.key == moment.fault)]
    classes = " ".join(["part", *(name for name, is_set in marks if is_set)])
    return f'<div class="{classes}"><b>{html.escape(part.title)}</b><span>{html.escape(part.detail)}</span></div>'


def _lane_html(lane: Lane, moment: Moment) -> str:
    heading = f"<h2>{html.escape(lane.title)}</h2>" if lane.title else ""
    parts = '<div class="arrow">→</div>'.join(_part_html(part, moment) for part in lane.parts)
    return f'<section class="lane">{heading}<div class="parts">{parts}</div></section>'


def _picture_html(picture: Picture, active: Collection[str]) -> str:
    rings = "".join(
        f'<i class="ring" style="left:{box.x - RING_PIXELS}px;top:{box.y - RING_PIXELS}px;'
        f'width:{box.width}px;height:{box.height}px"></i>'
        for key, boxes in picture.boxes.items()
        if key in active
        for box in boxes
    )
    data = base64.b64encode(picture.png).decode()
    return f'<figure class="picture"><img alt="" src="data:image/png;base64,{data}">{rings}</figure>'


def overview_page(overview: Overview, moment: Moment) -> str:
    """Build the page with the diagram.

    Args:
        overview: The rows of parts, and the picture below them.
        moment: The texts and the marked parts.

    Returns:
        A complete HTML document of 1280 by 720 pixels. The texts are escaped.

    Raises:
        ValueError: The moment marks a part that the diagram does not have.
    """
    keys = {part.key for lane in overview.lanes for part in lane.parts}
    unknown = {*moment.active, *([moment.fault] if moment.fault else [])} - keys
    if unknown:
        msg = f"the diagram has no part {sorted(unknown)}"
        raise ValueError(msg)
    intro = f'<p class="intro">{html.escape(moment.intro)}</p>' if moment.intro else ""
    lanes = "".join(_lane_html(lane, moment) for lane in overview.lanes)
    picture = _picture_html(overview.picture, moment.active) if overview.picture else ""
    warning = f'<p class="warning">{html.escape(moment.warning)}</p>' if moment.warning else ""
    return (
        f'<!doctype html>\n<html lang="nl"><head><meta charset="utf-8"><title>Overzicht</title><style>{STYLE}</style>'
        f"</head><body><main><h1>{html.escape(moment.heading)}</h1>{intro}"
        f'<div class="lanes">{lanes}{picture}</div>{warning}</main></body></html>\n'
    )
