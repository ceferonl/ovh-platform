# SPDX-License-Identifier: MPL-2.0
"""Tests for the check that every asset is a job and a dataset in Marquez."""

import io
import json

import dagster as dg
import pytest
from dagster._core.definitions.assets.graph.asset_graph import AssetGraph

from srdp.lineage.check import (
    LineageCheckError,
    MarquezNames,
    check_lineage,
    expected_names,
    missing_lines,
    ods_asset_keys,
    parse_names,
)
from srdp.lineage.openlineage_bridge import OPENLINEAGE_NAME_KEY, OPENLINEAGE_NAMESPACE_KEY
from srdp.lineage.sensor import LineageSettings
from srdp.ods.assets import ODS_IO_MANAGER_KEY, OdsIOManager

# Response of GET /api/v1/namespaces/srdp/jobs?limit=1000 recorded from Marquez 0.51.1, cut to two of 16 jobs.
JOBS_BODY = b"""{"totalCount":16,"jobs":[{"id":{"namespace":"srdp","name":"bronze/hr_employee"},"type":"BATCH","name":"bronze/hr_employee","simpleName":"bronze/hr_employee","parentJobName":null,"parentJobUuid":null,"createdAt":"2026-12-22T06:50:01.812763Z","updatedAt":"2026-12-22T06:53:44.625226Z","namespace":"srdp","inputs":[],"outputs":[{"namespace":"ducklake","name":"ducklake.bronze.hr_employee"}],"location":null,"description":null,"latestRun":{"id":"0e726332-168d-5bb2-8760-1a8de09e8ade","createdAt":"2026-12-22T06:53:44.625226Z","updatedAt":"2026-12-22T06:53:44.625226Z","nominalStartTime":null,"nominalEndTime":null,"state":"COMPLETED","startedAt":null,"endedAt":"2026-12-22T06:53:44.625226Z","durationMs":null,"args":{},"jobVersion":{"namespace":"srdp","name":"bronze/hr_employee","version":"56d765e8-03dc-3c4f-878c-db67ecb19588"},"inputDatasetVersions":[],"outputDatasetVersions":[{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.bronze.hr_employee","version":"15310483-e100-3eda-b48b-a9926826f18c"},"facets":{}}],"facets":{"tags":{"tags":[{"key":"openlineage_client_version","value":"1.55.0","source":"OPENLINEAGE_CLIENT"}],"_producer":"https://github.com/OpenLineage/OpenLineage/tree/1.55.0/client/python","_schemaURL":"https://openlineage.io/spec/facets/1-0-0/TagsRunFacet.json#/$defs/TagsRunFacet"}}},"latestRuns":[{"id":"0e726332-168d-5bb2-8760-1a8de09e8ade","createdAt":"2026-12-22T06:53:44.625226Z","updatedAt":"2026-12-22T06:53:44.625226Z","nominalStartTime":null,"nominalEndTime":null,"state":"COMPLETED","startedAt":null,"endedAt":"2026-12-22T06:53:44.625226Z","durationMs":null,"args":{},"jobVersion":{"namespace":"srdp","name":"bronze/hr_employee","version":"56d765e8-03dc-3c4f-878c-db67ecb19588"},"inputDatasetVersions":[],"outputDatasetVersions":[{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.bronze.hr_employee","version":"15310483-e100-3eda-b48b-a9926826f18c"},"facets":{}}],"facets":{"tags":{"tags":[{"key":"openlineage_client_version","value":"1.55.0","source":"OPENLINEAGE_CLIENT"}],"_producer":"https://github.com/OpenLineage/OpenLineage/tree/1.55.0/client/python","_schemaURL":"https://openlineage.io/spec/facets/1-0-0/TagsRunFacet.json#/$defs/TagsRunFacet"}}},{"id":"03f06688-1395-5b59-a637-456937934137","createdAt":"2026-12-22T06:50:01.812763Z","updatedAt":"2026-12-22T06:50:01.812763Z","nominalStartTime":null,"nominalEndTime":null,"state":"COMPLETED","startedAt":null,"endedAt":"2026-12-22T06:50:01.812763Z","durationMs":null,"args":{},"jobVersion":{"namespace":"srdp","name":"bronze/hr_employee","version":"8af89a74-fa13-3d76-9226-67b7f5342c57"},"inputDatasetVersions":[],"outputDatasetVersions":[],"facets":{"tags":{"tags":[{"key":"openlineage_client_version","value":"1.55.0","source":"OPENLINEAGE_CLIENT"}],"_producer":"https://github.com/OpenLineage/OpenLineage/tree/1.55.0/client/python","_schemaURL":"https://openlineage.io/spec/facets/1-0-0/TagsRunFacet.json#/$defs/TagsRunFacet"}}}],"facets":{"jobType":{"jobType":"ASSET","_producer":"https://github.com/OpenLineage/OpenLineage/tree/1.55.0/client/python","_schemaURL":"https://openlineage.io/spec/facets/2-0-4/JobTypeJobFacet.json#/$defs/JobTypeJobFacet","integration":"dagster","processingType":"BATCH"}},"currentVersion":"f95ab064-49a2-4133-8de4-b39fa65f9ab6","labels":["ASSET","dagster"],"tags":[]},{"id":{"namespace":"srdp","name":"gold/hr_employee"},"type":"BATCH","name":"gold/hr_employee","simpleName":"gold/hr_employee","parentJobName":null,"parentJobUuid":null,"createdAt":"2026-12-22T06:50:25.567841Z","updatedAt":"2026-12-22T06:54:08.675974Z","namespace":"srdp","inputs":[{"namespace":"ducklake","name":"ducklake.gold.hr_organisation"},{"namespace":"ducklake","name":"ducklake.gold.hr_contract"},{"namespace":"ducklake","name":"ducklake.silver.hr_person"}],"outputs":[{"namespace":"ducklake","name":"ducklake.gold.hr_employee"}],"location":null,"description":null,"latestRun":{"id":"4860e24f-3480-5b3f-837a-46a3cd28865c","createdAt":"2026-12-22T06:54:08.675974Z","updatedAt":"2026-12-22T06:54:08.675974Z","nominalStartTime":null,"nominalEndTime":null,"state":"COMPLETED","startedAt":null,"endedAt":"2026-12-22T06:54:08.675974Z","durationMs":null,"args":{},"jobVersion":{"namespace":"srdp","name":"gold/hr_employee","version":"e8b36f81-c40c-3f27-bfc1-5a035a51a35d"},"inputDatasetVersions":[{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.silver.hr_person","version":"93284804-4a32-3119-af99-139b03ddaf70"},"facets":{}},{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.gold.hr_contract","version":"9f2214bc-2143-3820-8a55-99d25549d798"},"facets":{}},{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.gold.hr_organisation","version":"c20f7430-c5dc-34e7-941f-857ad77e8976"},"facets":{}}],"outputDatasetVersions":[{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.gold.hr_employee","version":"b8f6c1af-cf46-3d12-9b6d-335755b90620"},"facets":{"outputStatistics":{"rowCount":200,"_producer":"https://github.com/OpenLineage/OpenLineage/tree/1.55.0/client/python","_schemaURL":"https://openlineage.io/spec/facets/1-0-2/OutputStatisticsOutputDatasetFacet.json#/$defs/OutputStatisticsOutputDatasetFacet"}}}],"facets":{"tags":{"tags":[{"key":"openlineage_client_version","value":"1.55.0","source":"OPENLINEAGE_CLIENT"}],"_producer":"https://github.com/OpenLineage/OpenLineage/tree/1.55.0/client/python","_schemaURL":"https://openlineage.io/spec/facets/1-0-0/TagsRunFacet.json#/$defs/TagsRunFacet"}}},"latestRuns":[{"id":"4860e24f-3480-5b3f-837a-46a3cd28865c","createdAt":"2026-12-22T06:54:08.675974Z","updatedAt":"2026-12-22T06:54:08.675974Z","nominalStartTime":null,"nominalEndTime":null,"state":"COMPLETED","startedAt":null,"endedAt":"2026-12-22T06:54:08.675974Z","durationMs":null,"args":{},"jobVersion":{"namespace":"srdp","name":"gold/hr_employee","version":"e8b36f81-c40c-3f27-bfc1-5a035a51a35d"},"inputDatasetVersions":[{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.silver.hr_person","version":"93284804-4a32-3119-af99-139b03ddaf70"},"facets":{}},{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.gold.hr_contract","version":"9f2214bc-2143-3820-8a55-99d25549d798"},"facets":{}},{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.gold.hr_organisation","version":"c20f7430-c5dc-34e7-941f-857ad77e8976"},"facets":{}}],"outputDatasetVersions":[{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.gold.hr_employee","version":"b8f6c1af-cf46-3d12-9b6d-335755b90620"},"facets":{"outputStatistics":{"rowCount":200,"_producer":"https://github.com/OpenLineage/OpenLineage/tree/1.55.0/client/python","_schemaURL":"https://openlineage.io/spec/facets/1-0-2/OutputStatisticsOutputDatasetFacet.json#/$defs/OutputStatisticsOutputDatasetFacet"}}}],"facets":{"tags":{"tags":[{"key":"openlineage_client_version","value":"1.55.0","source":"OPENLINEAGE_CLIENT"}],"_producer":"https://github.com/OpenLineage/OpenLineage/tree/1.55.0/client/python","_schemaURL":"https://openlineage.io/spec/facets/1-0-0/TagsRunFacet.json#/$defs/TagsRunFacet"}}},{"id":"4f7645cc-39b3-574b-b842-5f2f193ec71c","createdAt":"2026-12-22T06:50:25.567841Z","updatedAt":"2026-12-22T06:50:25.567841Z","nominalStartTime":null,"nominalEndTime":null,"state":"COMPLETED","startedAt":null,"endedAt":"2026-12-22T06:50:25.567841Z","durationMs":null,"args":{},"jobVersion":{"namespace":"srdp","name":"gold/hr_employee","version":"e8b36f81-c40c-3f27-bfc1-5a035a51a35d"},"inputDatasetVersions":[{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.gold.hr_organisation","version":"33c11a25-8187-3c3a-987e-7d1607613196"},"facets":{}},{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.silver.hr_person","version":"391703a6-9505-3361-bec2-0ec1c427877f"},"facets":{}},{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.gold.hr_contract","version":"de44c939-7d56-3c87-9625-51cc0b45ad43"},"facets":{}}],"outputDatasetVersions":[{"datasetVersionId":{"namespace":"ducklake","name":"ducklake.gold.hr_employee","version":"e661f8f7-c46d-36ee-8d91-7ff8a25ed42d"},"facets":{"outputStatistics":{"rowCount":200,"_producer":"https://github.com/OpenLineage/OpenLineage/tree/1.55.0/client/python","_schemaURL":"https://openlineage.io/spec/facets/1-0-2/OutputStatisticsOutputDatasetFacet.json#/$defs/OutputStatisticsOutputDatasetFacet"}}}],"facets":{"tags":{"tags":[{"key":"openlineage_client_version","value":"1.55.0","source":"OPENLINEAGE_CLIENT"}],"_producer":"https://github.com/OpenLineage/OpenLineage/tree/1.55.0/client/python","_schemaURL":"https://openlineage.io/spec/facets/1-0-0/TagsRunFacet.json#/$defs/TagsRunFacet"}}}],"facets":{"jobType":{"jobType":"ASSET","_producer":"https://github.com/OpenLineage/OpenLineage/tree/1.55.0/client/python","_schemaURL":"https://openlineage.io/spec/facets/2-0-4/JobTypeJobFacet.json#/$defs/JobTypeJobFacet","integration":"dagster","processingType":"BATCH"}},"currentVersion":"41de27a8-96f2-48ed-9e6e-cdc6ed7a9398","labels":["ASSET","dagster"],"tags":[]}]}"""

JOBS = MarquezNames(names={"bronze/hr_employee", "gold/hr_employee"})
ALL_JOBS = MarquezNames(names={*JOBS.names, "gold_ods"})
DATASETS = MarquezNames(names={"ducklake.bronze.hr_employee", "ducklake.gold.hr_employee"})
ODS_NAMESPACE = "postgres://postgres:5432"
ODS_NAME = "ods.public.hr_employee"
ALL_DATASETS = {"ducklake": DATASETS, ODS_NAMESPACE: MarquezNames(names={ODS_NAME})}


def _graph(*, external: bool = False) -> AssetGraph:
    @dg.asset(key=["bronze", "hr_employee"])
    def bronze_employee() -> None: ...

    @dg.asset(key=["gold", "hr_employee"])
    def gold_employee() -> None: ...

    @dg.asset(
        key="gold_ods",
        io_manager_key=ODS_IO_MANAGER_KEY,
        metadata={OPENLINEAGE_NAMESPACE_KEY: ODS_NAMESPACE, OPENLINEAGE_NAME_KEY: ODS_NAME},
    )
    def gold_ods() -> None: ...

    assets = [bronze_employee, gold_employee, gold_ods]
    if external:
        assets.append(dg.AssetSpec(key=["oeapi", "oeapi_persons"]))
    return dg.Definitions(assets=assets, resources={ODS_IO_MANAGER_KEY: OdsIOManager()}).resolve_asset_graph()


EXPECTED = expected_names(_graph().asset_nodes, "ducklake")


def test_all_present_gives_no_lines():
    """With every job and dataset in Marquez the check reports nothing."""
    assert missing_lines(EXPECTED, ALL_JOBS, ALL_DATASETS) == []


def test_missing_job_and_dataset_listed():
    """A missing job and a missing dataset each give one sorted line."""
    jobs = MarquezNames(names={"bronze/hr_employee", "gold_ods"})
    datasets = {**ALL_DATASETS, "ducklake": MarquezNames(names={"ducklake.bronze.hr_employee"})}
    assert missing_lines(EXPECTED, jobs, datasets) == [
        "dataset ducklake:ducklake.gold.hr_employee",
        "job srdp:gold/hr_employee",
    ]


def test_bronze_key_maps_to_table_ref():
    """expected_names maps ["bronze", "hr_employee"] to the job and the table ref in ducklake."""
    jobs, datasets = EXPECTED
    assert "bronze/hr_employee" in jobs
    assert ("ducklake", "ducklake.bronze.hr_employee") in datasets


def test_ods_asset_has_job_and_dataset():
    """An ODS asset is expected as a job, and the ODS asset keeps its ODS IO manager key."""

    @dg.asset(key="gold_ods", io_manager_key=ODS_IO_MANAGER_KEY)
    def gold_ods() -> None: ...

    @dg.asset(key=["gold", "hr_employee"])
    def gold_employee() -> None: ...

    assert ods_asset_keys([gold_ods, gold_employee]) == {dg.AssetKey("gold_ods")}
    assert "gold_ods" in EXPECTED[0]


def test_external_assets_are_not_expected():
    """An external AssetSpec gives no job and no dataset."""
    jobs, datasets = expected_names(_graph(external=True).asset_nodes, "ducklake")
    assert (jobs, datasets) == EXPECTED
    assert "oeapi/oeapi_persons" not in jobs
    assert not any("oeapi_persons" in name for _, name in datasets)


def test_ods_dataset_expected_in_its_namespace():
    """The ODS dataset is expected in postgres://postgres:5432, not in ducklake."""
    assert (ODS_NAMESPACE, ODS_NAME) in EXPECTED[1]
    assert ("ducklake", ODS_NAME) not in EXPECTED[1]


def test_missing_dataset_line_names_namespace():
    """A missing ODS dataset gives a line with its own namespace."""
    assert missing_lines(EXPECTED, ALL_JOBS, {"ducklake": DATASETS}) == [f"dataset {ODS_NAMESPACE}:{ODS_NAME}"]


def test_marquez_jobs_body_parses():
    """The recorded Marquez jobs response parses into its job names."""
    assert parse_names(JOBS_BODY, "jobs", "http://marquez.invalid") == JOBS


def test_non_json_body_raises_error():
    """A body that is not JSON raises LineageCheckError with a preview."""
    with pytest.raises(LineageCheckError, match=r"marquez\.invalid.*not json"):
        parse_names(b"not json", "jobs", "http://marquez.invalid")


def test_bad_body_raises_check_error():
    """A body without the requested key raises LineageCheckError naming the key."""
    with pytest.raises(LineageCheckError, match=r"datasets"):
        parse_names(b'{"jobs": []}', "datasets", "http://marquez.invalid")


def _marquez(monkeypatch: pytest.MonkeyPatch, datasets: list[str]) -> list[str]:
    """Answer each Marquez list request with the job `orders` or with `datasets`."""
    urls: list[str] = []

    def urlopen(url: str, **_kwargs: object) -> io.BytesIO:
        urls.append(url)
        key, names = ("jobs", ["orders"]) if "/jobs?" in url else ("datasets", datasets)
        return io.BytesIO(json.dumps({key: [{"name": name} for name in names]}).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return urls


def _orders_defs() -> dg.Definitions:
    @dg.asset
    def orders() -> None: ...

    return dg.Definitions(assets=[orders])


def test_check_reads_the_given_namespace(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The check looks for the datasets in the given namespace and writes the counts."""
    urls = _marquez(monkeypatch, ["ducklake.main.orders"])
    check_lineage(LineageSettings(url="http://marquez.invalid"), _orders_defs(), "synthetic_lake")
    assert urls[1].startswith("http://marquez.invalid/api/v1/namespaces/synthetic_lake/datasets")
    assert capsys.readouterr().out == "jobs found: 1 of 1\ndatasets found: 1 of 1\n"


def test_check_exits_one_on_missing(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """A dataset that Marquez lacks is written as MISSING and the check exits 1."""
    _marquez(monkeypatch, [])
    with pytest.raises(SystemExit) as exit_info:
        check_lineage(LineageSettings(url="http://marquez.invalid"), _orders_defs(), "synthetic_lake")
    assert exit_info.value.code == 1
    assert "MISSING: dataset synthetic_lake:ducklake.main.orders\n" in capsys.readouterr().out
