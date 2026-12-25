"""Issue #356: the dlt state moves to the renamed pipeline without a row that loads twice."""

import importlib.util
import uuid
from contextlib import closing
from pathlib import Path

import dagster as dg
import dlt
import psycopg2
import pytest
from tests.lake_connection import connect_lake

from etl.ingest import make_hr_assets, make_resource
from seed import source
from seed.settings import SourceSettings
from srdp.io.dlt_ducklake import BRONZE_IO_MANAGER_KEY, DltBronzeIOManager
from srdp.io.ducklake import ducklake_catalog_from_env
from srdp.io.lake import LakeSettings, get_lake_catalog
from srdp.io.lake_dlt import dlt_destination

SCRIPT = Path(__file__).resolve().parents[4] / "scripts" / "carry_over_dlt_state.py"
SPEC = importlib.util.spec_from_file_location("carry_over_dlt_state", SCRIPT)
assert SPEC is not None
assert SPEC.loader is not None
script = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(script)
CarryOverError, carry_over = script.CarryOverError, script.carry_over

OLD = "hhs_hr_ingest"
NEW = "hr_ingest"


@pytest.fixture
def pipeline(ducklake_settings, tmp_path):
    """Factory of a pipeline with its own empty working directory, as a fresh pod has."""

    def make(name: str) -> dlt.Pipeline:
        return dlt.pipeline(
            pipeline_name=name,
            destination=dlt_destination(ducklake_catalog_from_env()).destination,
            dataset_name="bronze",
            pipelines_dir=str(tmp_path / f"pipelines-{uuid.uuid4().hex}"),
        )

    return make


def _resources(dsn):
    return [make_resource(dsn, table) for table in source.TABLES]


def _load_old(pipeline, dsn):
    pipeline(OLD).run(_resources(dsn)).raise_on_failed_jobs()


def _count(conn, query, params=()):
    return conn.execute(query, list(params)).fetchone()[0]


def _counts(settings):
    with connect_lake(settings) as conn:
        return {table: _count(conn, f"SELECT count(*) FROM ducklake.bronze.hr_{table}") for table in source.TABLES}


def _new_state_rows(settings):
    with connect_lake(settings) as conn:
        query = "SELECT count(*) FROM ducklake.bronze._dlt_pipeline_state WHERE pipeline_name = ?"
        return _count(conn, query, [NEW])


def _mutate(dsn):
    with closing(psycopg2.connect(dsn)) as conn:
        source.mutate_fte(conn)


def _carry(pipeline, dsn):
    return carry_over(pipeline(OLD), pipeline(NEW), _resources(dsn))


def test_carry_over_adds_no_rows(source_dsn, ducklake_settings, pipeline):
    """After a carry-over, a run under the new name loads no row a second time."""
    _load_old(pipeline, source_dsn)
    before = _counts(ducklake_settings)

    _carry(pipeline, source_dsn)
    pipeline(NEW).run(_resources(source_dsn)).raise_on_failed_jobs()

    assert _counts(ducklake_settings) == before


def test_next_run_adds_only_new_rows(source_dsn, ducklake_settings, pipeline):
    """One changed source row gives one extra bronze row under the new name."""
    _load_old(pipeline, source_dsn)
    before = _counts(ducklake_settings)
    _carry(pipeline, source_dsn)
    _mutate(source_dsn)

    pipeline(NEW).run(_resources(source_dsn)).raise_on_failed_jobs()

    assert _counts(ducklake_settings) == {**before, "contract": before["contract"] + 1}


def test_carry_over_loads_no_source_rows(source_dsn, ducklake_settings, pipeline):
    """A source row newer than the cursor stays for the next run, so a crash cannot load it twice."""
    _load_old(pipeline, source_dsn)
    before = _counts(ducklake_settings)
    _mutate(source_dsn)

    _carry(pipeline, source_dsn)
    assert _counts(ducklake_settings) == before

    pipeline(NEW).run(_resources(source_dsn)).raise_on_failed_jobs()
    assert _counts(ducklake_settings) == {**before, "contract": before["contract"] + 1}


def test_second_carry_over_refuses(source_dsn, ducklake_settings, pipeline):
    """A second carry-over finds the new state, raises and changes no rows."""
    _load_old(pipeline, source_dsn)
    _carry(pipeline, source_dsn)
    before = _counts(ducklake_settings), _new_state_rows(ducklake_settings)

    with pytest.raises(CarryOverError, match=NEW):
        _carry(pipeline, source_dsn)

    assert (_counts(ducklake_settings), _new_state_rows(ducklake_settings)) == before


def test_hr_bronze_runs_after_carry_over(source_dsn, ducklake_settings, pipeline, monkeypatch):
    """The asset hr_bronze runs in an empty working directory when the source has no new row."""
    _load_old(pipeline, source_dsn)
    _carry(pipeline, source_dsn)
    monkeypatch.setenv("HR_SOURCE_DSN", source_dsn)

    asset = make_hr_assets(SourceSettings(), get_lake_catalog(LakeSettings()))
    result = dg.materialize([asset], resources={BRONZE_IO_MANAGER_KEY: DltBronzeIOManager()})

    assert result.success


def test_carry_over_needs_old_state(source_dsn, ducklake_settings, pipeline):
    """Without a state of the old pipeline nothing is written for the new one."""
    pipeline("seed_only").run([{"id": 1}], table_name="other").raise_on_failed_jobs()

    with pytest.raises(CarryOverError, match="hr_employee"):
        _carry(pipeline, source_dsn)

    assert _new_state_rows(ducklake_settings) == 0


def test_cdc_state_is_refused(ducklake_settings, pipeline):
    """A loaded CDC pipeline stops the carry-over, seen from an empty working directory."""
    pipeline("hhs_hr_cdc").run([{"id": 1}], table_name="change").raise_on_failed_jobs()

    with pytest.raises(CarryOverError, match="hhs_hr_cdc"):
        script.refuse_cdc_state(pipeline("hhs_hr_cdc"))


def test_cdc_without_state_passes(source_dsn, ducklake_settings, pipeline):
    """A CDC pipeline that never loaded passes, also when the ingest pipeline has a state."""
    _load_old(pipeline, source_dsn)

    script.refuse_cdc_state(pipeline("hhs_hr_cdc"))
