# SPDX-License-Identifier: MPL-2.0
import dagster as dg
import polars as pl

from srdp.quarantine import CHECK_NAME, make_quarantine_asset, quarantine_rows, rejected_check


def _rejected() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "contract_id": ["c1", "c2"],
            "rejection_rule": ["fte_missing", "end_before_start"],
            "superseded": [False, False],
        }
    )


def test_quarantine_rows_adds_run_id() -> None:
    """Two rows and run id r-1 give a constant run_id column."""
    rejected = _rejected()
    result = quarantine_rows(rejected, "r-1")
    assert result.columns == ["contract_id", "rejection_rule", "run_id"]
    assert result["run_id"].to_list() == ["r-1", "r-1"]
    assert result.drop("run_id").equals(rejected.drop("superseded"))


def test_quarantine_rows_keeps_empty_schema() -> None:
    """An empty frame gives an empty frame with a String run_id."""
    empty = pl.DataFrame(schema={"contract_id": pl.Utf8, "rejection_rule": pl.Utf8, "superseded": pl.Boolean})
    result = quarantine_rows(empty, "r-1")
    assert result.height == 0
    assert result.schema["run_id"] == pl.Utf8


def test_quarantine_skips_superseded() -> None:
    """A superseded row stays out, and the superseded column is dropped."""
    rejected = _rejected().with_columns(pl.Series("superseded", [False, True]))
    result = quarantine_rows(rejected, "r-1")
    assert result["contract_id"].to_list() == ["c1"]
    assert "superseded" not in result.columns
    assert "run_id" in result.columns


def test_check_warns_on_rejected_rows() -> None:
    """Two quarantined rows give a failed WARN check."""
    result = rejected_check(_rejected())
    assert result.passed is False
    assert result.severity == dg.AssetCheckSeverity.WARN
    assert result.metadata["rejected"].value == 2
    assert result.check_name == CHECK_NAME == "no_rejected_rows"


def test_check_passes_without_rejected_rows() -> None:
    """An empty frame gives a passed check."""
    result = rejected_check(_rejected().clear())
    assert result.passed is True
    assert result.metadata["rejected"].value == 0


def test_quarantine_asset_uses_table_name() -> None:
    """The table name gives the asset key, and the source table is the only upstream."""
    asset = make_quarantine_asset("edu_course", ["edu_course_rejected"])
    key = dg.AssetKey(["quarantine", "edu_course"])
    assert asset.keys == {key}
    assert asset.asset_deps[key] == {dg.AssetKey(["silver", "edu_course_rejected"])}
    assert asset.check_keys == {dg.AssetCheckKey(key, CHECK_NAME)}
