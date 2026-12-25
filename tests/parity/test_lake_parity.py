# SPDX-License-Identifier: MPL-2.0
"""The comparison of `just lake-parity`, which runs in the service `parity` and empties both lakes."""

import json
import urllib.request
from datetime import UTC, datetime
from functools import partial
from importlib.metadata import version
from pathlib import Path

import pytest
from pydantic_settings import BaseSettings, SettingsConfigDict
from tests.parity.chain import run_route
from tests.parity.report import RouteComparison, compare_routes, render_report

from etl.cdc import HR_CDC, cdc_settings
from etl.routes import pad_a_assets, pad_d_assets
from seed.settings import SourceSettings
from srdp.cdc import kafka_consumer
from srdp.io.iceberg import IcebergSettings
from srdp.io.lake import LakeSettings, get_lake_catalog

pytestmark = pytest.mark.parity

REQUEST_TIMEOUT_SECONDS = 30
PACKAGES = {"DuckDB": "duckdb", "dlt": "dlt", "PyIceberg": "pyiceberg"}


class ParitySettings(BaseSettings):
    """Where the comparison writes its report, from `PARITY_REPORT`."""

    model_config = SettingsConfigDict(env_prefix="PARITY_")

    report: Path


def _lakekeeper_version(catalog_url: str) -> str:
    """Return the version that a Lakekeeper without login reports."""
    url = catalog_url.removesuffix("/catalog") + "/management/v1/info"
    with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT_SECONDS) as response:  # noqa: S310  # deployment config
        return json.load(response)["version"]


def test_formats_agree(tmp_path: Path) -> None:
    """Each route gives the same gold and platinum on DuckLake and on Iceberg, and the report shows each table."""
    report = ParitySettings().report
    ducklake = get_lake_catalog(LakeSettings(format="ducklake"))
    iceberg = get_lake_catalog(LakeSettings(format="iceberg"))
    routes = {
        "source database": partial(pad_a_assets, SourceSettings()),
        "CDC topics": partial(pad_d_assets, partial(kafka_consumer, cdc_settings(), HR_CDC.consumer_group)),
    }
    versions = {
        **{name: version(package) for name, package in PACKAGES.items()},
        "Lakekeeper": _lakekeeper_version(IcebergSettings().catalog_url),
    }
    started_at = datetime.now(UTC)

    def write(comparisons: list[RouteComparison]) -> None:
        report.write_text(render_report(started_at, versions, comparisons))

    comparisons = compare_routes(
        {
            name: (
                partial(run_route, ducklake, assets(ducklake), tmp_path / f"{number}-ducklake"),
                partial(run_route, iceberg, assets(iceberg), tmp_path / f"{number}-iceberg"),
            )
            for number, (name, assets) in enumerate(routes.items())
        },
        write,
    )

    assert [problem for comparison in comparisons for problem in comparison.problems] == []
