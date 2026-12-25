# SPDX-License-Identifier: MPL-2.0
import polars as pl

from srdp.layers import first_failed_rule


def test_first_failed_rule_takes_first_hit():
    """The first rule in mapping order wins; null counts as not violated."""
    frame = pl.DataFrame({"x": [2, 1, 0, None]})
    rules = {"a": pl.col("x") > 1, "b": pl.col("x") > 0}
    result = frame.select(first_failed_rule(rules).alias("r"))["r"].to_list()
    assert result == ["a", "b", None, None]
