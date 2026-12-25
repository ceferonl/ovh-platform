"""Render the start page as one HTML document."""

from collections.abc import Collection
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from srdp.hub.catalog import ENTRIES, STAGE_TEXTS, Component, Group

TEMPLATE = "page.html.j2"


def render_page(name: str, domain: str, active: Collection[Component]) -> str:
    """Render the start page for one environment.

    Args:
        name: The name of the platform.
        domain: The host name under which the components run.
        active: The components that run in this environment.

    Returns:
        The HTML document.
    """
    environment = Environment(
        loader=FileSystemLoader(Path(__file__).parent),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    entries = [entry for entry in ENTRIES if entry.component in active]
    stages = [
        (stage, text, [entry.program for entry in entries if entry.stage == stage])
        for stage, text in STAGE_TEXTS.items()
    ]
    groups = [(group, [entry for entry in entries if entry.group == group]) for group in Group]
    return environment.get_template(TEMPLATE).render(
        name=name,
        domain=domain,
        stages=stages,
        groups=[(group, links) for group, links in groups if links],
        admin=Group.ADMIN,
    )
