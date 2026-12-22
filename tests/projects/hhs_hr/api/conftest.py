# SPDX-License-Identifier: MPL-2.0
from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote, urlparse

import jsonschema
import pytest
import yaml
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

SOURCE_DIR = Path(__file__).parents[4] / "docs" / "reference" / "oeapi-v6" / "source"


def _retrieve(uri: str) -> Resource:
    """Read a referenced YAML schema from the pinned OEAPI source."""
    path = Path(unquote(urlparse(uri).path))
    return Resource.from_contents(yaml.safe_load(path.read_text()), default_specification=DRAFT202012)


@pytest.fixture
def oeapi_schema() -> Callable[[str, str], jsonschema.protocols.Validator]:
    """Build a validator for a subschema of an OEAPI v6 source file.

    The callable takes the file under `source/` and a JSON pointer into it.
    """

    def build(file: str, pointer: str) -> jsonschema.protocols.Validator:
        path = SOURCE_DIR / file
        registry = Registry(retrieve=_retrieve)
        schema = {"$ref": f"{path.as_uri()}#{pointer}"}
        return jsonschema.Draft202012Validator(schema, registry=registry, format_checker=jsonschema.FormatChecker())

    return build
