# SPDX-License-Identifier: MPL-2.0
import polars as pl

from etl.silver import RULE_COLUMN, first_failed_rule, split_latest

T1 = "2026-01-01"
T2 = "2026-02-01"


def _versions(rows: list[tuple[str, str, str | None]]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "id": ["k"] * len(rows),
            "mutatiedatum": [r[0] for r in rows],
            "_dlt_load_id": [r[1] for r in rows],
            "_dlt_id": [f"id{i}" for i in range(len(rows))],
            RULE_COLUMN: [r[2] for r in rows],
        },
        schema_overrides={RULE_COLUMN: pl.String},
    )


def test_first_failed_rule_takes_first_hit():
    """The first rule in mapping order wins; null counts as not violated."""
    frame = pl.DataFrame({"x": [2, 1, 0, None]})
    rules = {"a": pl.col("x") > 1, "b": pl.col("x") > 0}
    result = frame.select(first_failed_rule(rules).alias("r"))["r"].to_list()
    assert result == ["a", "b", None, None]


def test_later_valid_version_clears_rejection():
    """A valid later version removes the earlier rejection."""
    split = split_latest(_versions([(T1, "100.1", "fte_missing"), (T2, "200.2", None)]), "id")
    assert split.rejected.height == 0
    assert split.valid["mutatiedatum"].to_list() == [T2]


def test_later_bad_version_keeps_valid_history():
    """A bad later version is rejected while the earlier valid one stays."""
    split = split_latest(_versions([(T1, "100.1", None), (T2, "200.2", "end_before_start")]), "id")
    assert split.valid["mutatiedatum"].to_list() == [T1]
    assert RULE_COLUMN not in split.valid.columns
    assert split.rejected["mutatiedatum"].to_list() == [T2]
    assert split.rejected[RULE_COLUMN].to_list() == ["end_before_start"]


def test_tie_on_mutatiedatum_uses_load_id():
    """Equal mutatiedatum falls back to _dlt_load_id, in any row order."""
    frame = _versions([(T1, "100.1", None), (T1, "200.2", "fte_missing")])
    for candidate in (frame, frame.reverse()):
        rejected = split_latest(candidate, "id").rejected
        assert rejected["_dlt_load_id"].to_list() == ["200.2"]
