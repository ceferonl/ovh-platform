# SPDX-License-Identifier: MPL-2.0
from collections.abc import Callable
from datetime import UTC, date, datetime

import polars as pl
import pytest
from tests.parity.chain import RouteRun
from tests.parity.compare import TableDiff
from tests.parity.report import RouteComparison, compare_routes, compare_runs, render_report

EMPLOYEES = pl.DataFrame({"employee_id": ["1", "2"]})
FTE = pl.DataFrame({"org_unit_id": ["A"], "total_fte": [1.5]})
TABLES = {"gold.hr_employee": EMPLOYEES, "platinum.fte_per_ou": FTE}
NAMES = frozenset({"gold.hr_employee", "platinum.fte_per_ou"})
DAY = date(2026, 12, 25)
NEXT_DAY = date(2026, 12, 26)
RUN = RouteRun(
    planned=NAMES, written=NAMES, tables=TABLES, bronze_rows={"bronze.hr_employee": 2}, dates=frozenset({DAY})
)
ONLY_FTE = {"platinum.fte_per_ou": FTE}


def test_equal_runs_have_no_problem() -> None:
    """Two runs with the same tables give one equal row per table, and no problem."""
    comparison = compare_runs("source", RUN, RUN)

    assert comparison == RouteComparison(
        route="source",
        tables=[
            TableDiff(table="gold.hr_employee", rows_ducklake=2, rows_iceberg=2, equal=True, first_difference=None),
            TableDiff(table="platinum.fte_per_ou", rows_ducklake=1, rows_iceberg=1, equal=True, first_difference=None),
        ],
        problems=[],
    )


def test_different_value_is_a_problem() -> None:
    """A table with another value on Iceberg gives a problem that names the table."""
    changed = {**TABLES, "platinum.fte_per_ou": FTE.with_columns(total_fte=pl.lit(2.5))}

    comparison = compare_runs("source", RUN, RUN._replace(tables=changed))

    assert comparison.problems == [
        "platinum.fte_per_ou: column total_fte, sorted row 1: 1.5 on DuckLake, 2.5 on Iceberg"
    ]


@pytest.mark.parametrize(
    ("ducklake", "iceberg", "problem"),
    [
        (RUN, RUN._replace(tables=ONLY_FTE), "gold.hr_employee: the table is missing on Iceberg"),
        (RUN._replace(tables=ONLY_FTE), RUN, "gold.hr_employee: the table is missing on DuckLake"),
        (
            RUN._replace(tables={**TABLES, "gold.old": FTE}),
            RUN._replace(tables={**TABLES, "gold.old": FTE}),
            "gold.old: no asset of the route writes this table on DuckLake",
        ),
        (
            RUN._replace(written=frozenset({"gold.hr_employee"})),
            RUN,
            "platinum.fte_per_ou: the asset did not run on DuckLake",
        ),
        (
            RUN,
            RUN._replace(bronze_rows={"bronze.hr_employee": 0}),
            "bronze.hr_employee: no rows from the source on Iceberg",
        ),
        (RUN._replace(bronze_rows={}), RUN, "bronze: the route has no bronze table on DuckLake"),
        (
            RUN._replace(planned=frozenset()),
            RUN,
            "gold.hr_employee: no asset of the route writes this table on DuckLake",
        ),
    ],
)
def test_incomplete_run_is_a_problem(ducklake: RouteRun, iceberg: RouteRun, problem: str) -> None:
    """A missing or unknown table, a skipped asset and an empty source each give a problem."""
    assert problem in compare_runs("source", ducklake, iceberg).problems


def test_other_number_of_bronze_rows_is_a_problem() -> None:
    """Silver removes duplicates, so a partial or double load can leave gold and platinum equal."""
    ducklake = RUN._replace(bronze_rows={"bronze.hr_contract": 7, "bronze.hr_employee": 10})
    iceberg = RUN._replace(bronze_rows={"bronze.hr_contract": 7, "bronze.hr_employee": 5})

    comparison = compare_runs("source", ducklake, iceberg)

    assert comparison.problems == ["bronze.hr_employee: 10 rows from the source on DuckLake, 5 on Iceberg"]


def test_empty_on_both_sides_is_a_problem() -> None:
    """Two empty tables are equal, but they prove nothing."""
    empty = RUN._replace(tables={**TABLES, "gold.hr_employee": EMPLOYEES.clear()})

    comparison = compare_runs("source", empty, empty)

    assert comparison.problems == [
        "gold.hr_employee: the table is empty on DuckLake",
        "gold.hr_employee: the table is empty on Iceberg",
    ]


def test_missing_on_both_sides_is_a_problem() -> None:
    """A planned table that neither lake has still gets a row in the report."""
    without = RUN._replace(tables=ONLY_FTE)

    comparison = compare_runs("source", without, without)

    assert [diff.table for diff in comparison.tables] == ["gold.hr_employee", "platinum.fte_per_ou"]
    assert "gold.hr_employee: the table is missing on DuckLake" in comparison.problems
    assert "gold.hr_employee: the table is missing on Iceberg" in comparison.problems


DATE_PROBLEM = (
    "the UTC date changed from 2026-12-25 to 2026-12-26 during the runs, and the assets use the date of today. "
    "Run the comparison again"
)


@pytest.mark.parametrize(
    ("ducklake", "iceberg"),
    [
        (RUN, RUN._replace(dates=frozenset({NEXT_DAY}))),
        (RUN._replace(dates=frozenset({DAY, NEXT_DAY})), RUN._replace(dates=frozenset({NEXT_DAY}))),
        (RUN, RUN._replace(dates=frozenset({DAY, NEXT_DAY}))),
    ],
)
def test_new_date_replaces_the_difference(ducklake: RouteRun, iceberg: RouteRun) -> None:
    """After a change of the date, no table and no problem blames a format for another value."""
    changed = {**TABLES, "platinum.fte_per_ou": FTE.with_columns(total_fte=pl.lit(2.5))}

    comparison = compare_runs("source", ducklake, iceberg._replace(tables=changed))

    assert comparison.problems == [DATE_PROBLEM]
    assert [(diff.table, diff.equal, diff.first_difference) for diff in comparison.tables] == [
        ("gold.hr_employee", True, None),
        ("platinum.fte_per_ou", False, "not comparable, the UTC date changed during the runs"),
    ]


def test_new_date_keeps_the_missing_table() -> None:
    """A table that is missing has nothing to do with the date, so its problem stays."""
    comparison = compare_runs("source", RUN, RUN._replace(tables=ONLY_FTE, dates=frozenset({NEXT_DAY})))

    assert comparison.problems == [DATE_PROBLEM, "gold.hr_employee: the table is missing on Iceberg"]


def _crash() -> RouteRun:
    """Stand in for a run that raises."""
    msg = "the run crashed"
    raise RuntimeError(msg)


@pytest.mark.parametrize(
    ("second_route", "unfinished"),
    [
        ((_crash, lambda: RUN), ["the run on DuckLake did not finish", "the run on Iceberg did not finish"]),
        ((lambda: RUN, _crash), ["the run on Iceberg did not finish"]),
    ],
)
def test_crash_keeps_the_finished_route(
    second_route: tuple[Callable[[], RouteRun], Callable[[], RouteRun]], unfinished: list[str]
) -> None:
    """The last report before a crash has the finished route, and names each run that did not finish."""
    written: list[list[RouteComparison]] = []

    with pytest.raises(RuntimeError, match="the run crashed"):
        compare_routes({"source": (lambda: RUN, lambda: RUN), "CDC": second_route}, written.append)

    assert written[-1] == [
        compare_runs("source", RUN, RUN),
        RouteComparison(route="CDC", tables=[], problems=unfinished),
    ]


def test_crash_at_the_start_names_every_run() -> None:
    """A crash in the first run still gives a report, in which no run finished."""
    written: list[list[RouteComparison]] = []

    with pytest.raises(RuntimeError, match="the run crashed"):
        compare_routes({"source": (_crash, lambda: RUN), "CDC": (lambda: RUN, lambda: RUN)}, written.append)

    unfinished = ["the run on DuckLake did not finish", "the run on Iceberg did not finish"]
    assert [(item.route, item.problems) for item in written[-1]] == [("source", unfinished), ("CDC", unfinished)]


def test_finished_routes_are_all_compared() -> None:
    """Without a crash the last report and the result hold every route, compared in the right order."""
    written: list[list[RouteComparison]] = []
    without = RUN._replace(tables=ONLY_FTE)

    result = compare_routes(
        {"source": (lambda: RUN, lambda: RUN), "CDC": (lambda: RUN, lambda: without)}, written.append
    )

    assert result == written[-1]
    assert [(item.route, item.problems) for item in result] == [
        ("source", []),
        ("CDC", ["gold.hr_employee: the table is missing on Iceberg"]),
    ]


def test_report_shows_versions_and_differences() -> None:
    """The report names the date, the versions, each table per route and every problem."""
    equal = TableDiff(table="gold.hr_employee", rows_ducklake=2, rows_iceberg=2, equal=True, first_difference=None)
    differs = TableDiff(table="gold.a", rows_ducklake=1, rows_iceberg=1, equal=False, first_difference="'x|y' and 'z'")
    comparisons = [
        RouteComparison(route="source database", tables=[equal], problems=[]),
        RouteComparison(route="CDC topics", tables=[differs], problems=["gold.a: 'x|y' and 'z'"]),
    ]

    text = render_report(datetime(2026, 12, 25, 9, 5, tzinfo=UTC), {"DuckDB": "2.0.0"}, comparisons)

    assert text == (
        "# DuckLake and Iceberg compared\n"
        "\n"
        "Run of 2026-12-25 09:05 UTC, with DuckDB 2.0.0.\n"
        "Result: 1 problem.\n"
        "\n"
        "| Route | Table | Rows on DuckLake | Rows on Iceberg | Result |\n"
        "|---|---|---|---|---|\n"
        "| source database | gold.hr_employee | 2 | 2 | equal |\n"
        "| CDC topics | gold.a | 1 | 1 | 'x\\|y' and 'z' |\n"
        "\n"
        "Problems:\n"
        "\n"
        "- CDC topics, gold.a: 'x|y' and 'z'\n"
    )


def test_report_of_equal_lakes_says_so() -> None:
    """Without a problem the result is equal, and the report has no list of problems."""
    comparison = compare_runs("source", RUN, RUN)

    text = render_report(datetime(2026, 12, 25, 9, 5, tzinfo=UTC), {"DuckDB": "2.0.0", "dlt": "1.33"}, [comparison])

    assert "with DuckDB 2.0.0 and dlt 1.33.\nResult: equal.\n" in text
    assert "Problems" not in text
