# SPDX-License-Identifier: MPL-2.0
"""Compare the runs of a route on both lake formats, and write the outcome as Markdown."""

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime

import polars as pl
from pydantic import BaseModel
from tests.parity.chain import RouteRun
from tests.parity.compare import TableDiff, compare_tables

DUCKLAKE = "DuckLake"
ICEBERG = "Iceberg"
NOT_COMPARABLE = "not comparable, the UTC date changed during the runs"


class RouteComparison(BaseModel):
    """The outcome of one route on both formats. The lakes agree when `problems` is empty."""

    route: str
    tables: list[TableDiff]
    problems: list[str]


def compare_routes(
    routes: Mapping[str, tuple[Callable[[], RouteRun], Callable[[], RouteRun]]],
    publish: Callable[[list[RouteComparison]], None],
) -> list[RouteComparison]:
    """Run and compare the routes one by one, and publish the state after each run.

    A run that raises ends the comparison, and the last published state then names every run that did not finish.

    Args:
        routes: Per route the run on DuckLake and the run on Iceberg.
        publish: Receives the outcome of every route, also of a route that did not finish yet.

    Returns:
        The outcome per route.
    """
    outcomes = {route: _unfinished(route, DUCKLAKE, ICEBERG) for route in routes}
    publish(list(outcomes.values()))
    for route, (run_on_ducklake, run_on_iceberg) in routes.items():
        ducklake = run_on_ducklake()
        outcomes[route] = _unfinished(route, ICEBERG)
        publish(list(outcomes.values()))
        outcomes[route] = compare_runs(route, ducklake, run_on_iceberg())
        publish(list(outcomes.values()))
    return list(outcomes.values())


def _unfinished(route: str, *sides: str) -> RouteComparison:
    """Return the outcome of a route that still misses the run on `sides`."""
    return RouteComparison(route=route, tables=[], problems=[f"the run on {side} did not finish" for side in sides])


def compare_runs(route: str, ducklake: RouteRun, iceberg: RouteRun) -> RouteComparison:
    """Compare every gold and platinum table of two runs, and check that both runs are complete.

    Args:
        route: Name of the route, for the report.
        ducklake: The run on DuckLake.
        iceberg: The run on Iceberg.

    Returns:
        One entry per table that a run planned or left in its lake. The problems name each difference, and also
        each table that is missing, empty or unknown to the route, each asset that did not run, each empty source
        and each bronze table with another number of rows on the other format.
        When the UTC date changed during the runs, one problem says so and replaces the differences.
    """
    names = sorted(ducklake.planned | iceberg.planned | set(ducklake.tables) | set(iceberg.tables))
    diffs = [_compare(name, ducklake.tables.get(name), iceberg.tables.get(name)) for name in names]
    different = {
        diff.table: diff
        for diff in diffs
        if not diff.equal and diff.table in ducklake.tables and diff.table in iceberg.tables
    }
    differences = [f"{name}: {diff.first_difference}" for name, diff in different.items()]
    dates = ducklake.dates | iceberg.dates
    if len(dates) > 1:
        differences = [_date_problem(dates)]
        diffs = [
            diff.model_copy(update={"first_difference": NOT_COMPARABLE}) if diff.table in different else diff
            for diff in diffs
        ]
    problems = [
        *differences,
        *_bronze_differences(ducklake.bronze_rows, iceberg.bronze_rows),
        *_run_problems(ducklake, DUCKLAKE),
        *_run_problems(iceberg, ICEBERG),
    ]
    return RouteComparison(route=route, tables=diffs, problems=problems)


def _bronze_differences(ducklake: Mapping[str, int], iceberg: Mapping[str, int]) -> list[str]:
    """Name each bronze table whose number of rows differs. Silver removes duplicates, so gold can still be equal."""
    return [
        f"{name}: {ducklake.get(name, 0)} rows from the source on {DUCKLAKE}, {iceberg.get(name, 0)} on {ICEBERG}"
        for name in sorted({*ducklake, *iceberg})
        if ducklake.get(name, 0) != iceberg.get(name, 0)
    ]


def _date_problem(dates: frozenset[date]) -> str:
    """Say that the runs used more than one date, which makes another value no fault of a format."""
    return (
        f"the UTC date changed from {min(dates)} to {max(dates)} during the runs, "
        "and the assets use the date of today. Run the comparison again"
    )


def _compare(name: str, ducklake: pl.DataFrame | None, iceberg: pl.DataFrame | None) -> TableDiff:
    """Compare one table, which is None where the lake does not have it."""
    if ducklake is not None and iceberg is not None:
        return compare_tables(ducklake, iceberg, name)
    missing = [side for side, frame in ((DUCKLAKE, ducklake), (ICEBERG, iceberg)) if frame is None]
    return TableDiff(
        table=name,
        rows_ducklake=0 if ducklake is None else ducklake.height,
        rows_iceberg=0 if iceberg is None else iceberg.height,
        equal=False,
        first_difference=f"the table is missing on {' and '.join(missing)}",
    )


def _run_problems(run: RouteRun, side: str) -> list[str]:
    """Return what makes a run incomplete, so that a comparison with it proves nothing."""
    existing = set(run.tables)
    empty = {name for name, frame in run.tables.items() if frame.is_empty()}
    return [
        *([] if run.bronze_rows else [f"bronze: the route has no bronze table on {side}"]),
        *(f"{name}: no rows from the source on {side}" for name, rows in sorted(run.bronze_rows.items()) if rows == 0),
        *(f"{name}: the asset did not run on {side}" for name in sorted(run.planned - run.written)),
        *(f"{name}: the table is missing on {side}" for name in sorted(run.planned - existing)),
        *(f"{name}: no asset of the route writes this table on {side}" for name in sorted(existing - run.planned)),
        *(f"{name}: the table is empty on {side}" for name in sorted(empty)),
    ]


def render_report(made_at: datetime, versions: Mapping[str, str], comparisons: Sequence[RouteComparison]) -> str:
    """Write the outcome of all routes as a Markdown page.

    Args:
        made_at: Moment of the run, in UTC.
        versions: Version per component, such as `{"DuckDB": "2.0.0"}`.
        comparisons: The outcome per route.

    Returns:
        The page, with one table row per route and table, and the list of problems.
    """
    components = [f"{name} {version}" for name, version in versions.items()]
    problems = [f"- {comparison.route}, {problem}" for comparison in comparisons for problem in comparison.problems]
    lines = [
        "# DuckLake and Iceberg compared",
        "",
        f"Run of {made_at:%Y-%m-%d %H:%M} UTC, with {_enumerate(components)}.",
        f"Result: {_result(len(problems))}.",
        "",
        "| Route | Table | Rows on DuckLake | Rows on Iceberg | Result |",
        "|---|---|---|---|---|",
        *(_row(comparison.route, diff) for comparison in comparisons for diff in comparison.tables),
    ]
    if problems:
        lines += ["", "Problems:", "", *problems]
    return "\n".join(lines) + "\n"


def _enumerate(parts: Sequence[str]) -> str:
    """Join parts to `a, b and c`."""
    return " and ".join([", ".join(parts[:-1]), parts[-1]]) if len(parts) > 1 else "".join(parts)


def _result(problems: int) -> str:
    """Return the outcome of the whole comparison in words."""
    if problems == 0:
        return "equal"
    return "1 problem" if problems == 1 else f"{problems} problems"


def _row(route: str, diff: TableDiff) -> str:
    """Write the row of one table."""
    result = "equal" if diff.first_difference is None else diff.first_difference.replace("|", "\\|")
    return f"| {route} | {diff.table} | {diff.rows_ducklake} | {diff.rows_iceberg} | {result} |"
