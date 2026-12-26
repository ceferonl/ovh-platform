# SPDX-License-Identifier: MPL-2.0
"""OpenLakeForge spike (#602): read the lake after a Gold build and compare the builds of the engines.

``read`` saves the types, row counts and checksums that Trino gives for every Gold and Silver table.
``table`` prints the rows and checksums of one table.
``compare`` prints a table and one line per difference with the first file. Exit 1 means that something differs.
"""

import argparse
import hashlib
import json
import logging
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, TypedDict

logger = logging.getLogger("gold_compare")

CATALOG = "lakehouse_dev"
Layer = Literal["gold", "silver"]
Row = dict[str, object]
Query = Callable[[str], list[Row]]
# A larger table is compared by its checksums only.
MAX_ROWS_KEPT = 5_000
SHORT_HASH = 8
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class ReadError(RuntimeError):
    """The lake does not give what a comparison needs."""


@dataclass(frozen=True)
class GoldTable:
    """What Trino reads in one table. The checksums follow the order of the columns."""

    name: str
    rows: int
    columns: tuple[tuple[str, str], ...]
    checksums: tuple[str | None, ...]


@dataclass(frozen=True)
class Difference:
    """One way in which a table differs. Without a column it holds for the whole table."""

    table: str
    column: str | None
    kind: Literal["missing", "rows", "type", "checksum"]
    base: str
    other: str


@dataclass(frozen=True)
class Commit:
    """The current snapshot of a table and the UTC time of its last commit."""

    snapshot_id: int
    committed: str


@dataclass(frozen=True)
class Reading:
    """The tables after one build. Silver is the input of the build."""

    gold: dict[str, GoldTable]
    silver: dict[str, GoldTable]


class TableJson(TypedDict):
    """A table as the file stores it."""

    name: str
    rows: int
    columns: list[tuple[str, str]]
    checksums: list[str | None]


def checksum_sql(table: str, columns: Sequence[str]) -> str:
    """Return the statement that counts the rows and takes a checksum of every column."""
    checksums = "".join(f', to_hex(checksum("{column}"))' for column in columns)
    return f"SELECT count(*){checksums} FROM {table}"  # noqa: S608 - names come from the catalog


def _present(table: str, column: str | None, base: object, other: object) -> Difference:
    """Return the difference for something that only one side has."""
    return Difference(table, column, "missing", "present" if base else "missing", "present" if other else "missing")


def _compare_table(base: GoldTable, other: GoldTable) -> list[Difference]:
    name = base.name
    found: list[Difference] = []
    if base.rows != other.rows:
        found.append(Difference(name, None, "rows", str(base.rows), str(other.rows)))
    types, other_types = dict(base.columns), dict(other.columns)
    if types.keys() == other_types.keys() and list(types) != list(other_types):
        found.append(Difference(name, None, "type", ", ".join(types), ", ".join(other_types)))
    checksums = dict(zip(types, base.checksums, strict=True))
    other_checksums = dict(zip(other_types, other.checksums, strict=True))
    for column in types | other_types:
        if column not in types or column not in other_types:
            found.append(_present(name, column, column in types, column in other_types))
            continue
        if types[column] != other_types[column]:
            found.append(Difference(name, column, "type", types[column], other_types[column]))
        if checksums[column] != other_checksums[column]:
            found.append(
                Difference(name, column, "checksum", str(checksums[column]), str(other_checksums[column])),
            )
    return found


def compare(base: dict[str, GoldTable], other: dict[str, GoldTable]) -> list[Difference]:
    """Return every difference between two builds, also a table that only one of them has."""
    found: list[Difference] = []
    for name in sorted(base | other):
        if name in base and name in other:
            found += _compare_table(base[name], other[name])
        else:
            found.append(_present(name, None, name in base, name in other))
    return found


def read_layer(query: Query, layer: Layer) -> dict[str, GoldTable]:
    """Read every table of the layer.

    Raises:
        ReadError: The layer is empty, or Trino gives another number of rows than asked.
    """
    listed = query(
        "SELECT table_schema, table_name, count(*) AS width "  # noqa: S608 - constants
        f"FROM {CATALOG}.information_schema.columns WHERE table_schema LIKE '%\\_{layer}' ESCAPE '\\' "
        "GROUP BY 1, 2 ORDER BY 1, 2"
    )
    if not listed:
        message = f"no tables in layer {layer}"
        raise ReadError(message)
    widths = {f"{row['table_schema']}.{row['table_name']}": int(str(row["width"])) for row in listed}
    described = _split(query("; ".join(f"DESCRIBE {CATALOG}.{name}" for name in widths)), widths)
    columns = {name: tuple((str(row["Column"]), str(row["Type"])) for row in rows) for name, rows in described.items()}
    sums = query(
        "; ".join(checksum_sql(f"{CATALOG}.{name}", [column for column, _ in columns[name]]) for name in widths)
    )
    tables: dict[str, GoldTable] = {}
    for name, row in _split(sums, dict.fromkeys(widths, 1)).items():
        count, *checksums = row[0].values()
        tables[name] = GoldTable(
            name, int(str(count)), columns[name], tuple(None if value is None else str(value) for value in checksums)
        )
    return tables


def _split(rows: list[Row], sizes: Mapping[str, int]) -> dict[str, list[Row]]:
    """Divide the rows of consecutive statements over the tables, by the number of rows of each table."""
    if len(rows) != sum(sizes.values()):
        message = f"Trino gave {len(rows)} rows, not {sum(sizes.values())}"
        raise ReadError(message)
    remaining = iter(rows)
    return {name: [next(remaining) for _ in range(size)] for name, size in sizes.items()}


def last_commits(query: Query, tables: Sequence[str]) -> dict[str, Commit | None]:
    """Return the current snapshot of every table and the time of its last commit, or None without a snapshot."""
    commits = query(
        "; ".join(
            f"SELECT (SELECT snapshot_id FROM {CATALOG}.{schema}.\"{table}$refs\" WHERE name = 'main') AS snapshot_id, "  # noqa: S608 - names come from the catalog
            "date_format(max(committed_at) AT TIME ZONE 'UTC', '%Y-%m-%dT%H:%i:%sZ') AS committed "
            f'FROM {CATALOG}.{schema}."{table}$snapshots"'
            for schema, table in (name.split(".") for name in tables)
        )
    )
    found: dict[str, Commit | None] = {}
    for name, (row,) in _split(commits, dict.fromkeys(tables, 1)).items():
        snapshot, committed = row["snapshot_id"], row["committed"]
        found[name] = None if snapshot is None or committed is None else Commit(int(str(snapshot)), str(committed))
    return found


def stale_tables(commits: Mapping[str, Commit | None], since: str) -> list[str]:
    """Return the tables without a commit since the given UTC time, such as ``2026-12-26T12:00:00Z``."""
    return [name for name, commit in commits.items() if commit is None or commit.committed < since]


def read_rows(query: Query, tables: Mapping[str, GoldTable]) -> dict[str, list[str]]:
    """Return the sorted rows of every small table, so that a difference can be traced to a row."""
    sizes = {name: table.rows for name, table in tables.items() if 0 < table.rows <= MAX_ROWS_KEPT}
    if not sizes:
        return {}
    rows = query("; ".join(f"SELECT * FROM {CATALOG}.{name}" for name in sizes))  # noqa: S608 - names come from the catalog
    return {
        name: sorted(json.dumps(row, ensure_ascii=False) for row in part) for name, part in _split(rows, sizes).items()
    }


def save(reading: Reading, path: Path) -> None:
    """Write the reading to a JSON file."""
    path.write_text(json.dumps(asdict(reading), indent=1) + "\n")


def load(path: Path) -> Reading:
    """Read a file of ``save``."""
    layers: dict[str, dict[str, TableJson]] = json.loads(path.read_text())
    gold, silver = (
        {
            name: GoldTable(
                table["name"],
                table["rows"],
                tuple((column, kind) for column, kind in table["columns"]),
                tuple(table["checksums"]),
            )
            for name, table in layers[layer].items()
        }
        for layer in ("gold", "silver")
    )
    return Reading(gold, silver)


def _short(checksums: tuple[str | None, ...]) -> str:
    """Return a short hash over the checksums of all columns."""
    return hashlib.sha256(json.dumps(checksums).encode()).hexdigest()[:SHORT_HASH]


def markdown_table(builds: Mapping[str, dict[str, GoldTable]]) -> str:
    """Return a table with a line per Gold table: its columns, its types, and per build its rows and checksum."""
    lines = [
        f"| Tabel | Kolommen | Typen | {' | '.join(builds)} |",
        "|---|" + "---|" * (len(builds) + 2),
    ]
    for name in sorted({name for tables in builds.values() for name in tables}):
        found = [tables.get(name) for tables in builds.values()]
        present = [table for table in found if table]
        types = "gelijk" if len({table.columns for table in present}) == 1 else "verschillen"
        widths = " / ".join(str(width) for width in sorted({len(table.columns) for table in present}))
        cells = [f"{table.rows}, `{_short(table.checksums)}`" if table else "ontbreekt" for table in found]
        lines.append(f"| `{name}` | {widths} | {types} | {' | '.join(cells)} |")
    return "\n".join(lines)


def trino_query(command: Sequence[str]) -> Query:
    """Return a function that gives SQL to the Trino CLI behind the command."""

    def query(sql: str) -> list[Row]:
        arguments = [*command, "--output-format", "JSON", "--execute", sql]
        done = subprocess.run(arguments, capture_output=True, text=True, check=False)  # noqa: S603 - fixed command
        if done.returncode != 0:
            raise ReadError(done.stderr.strip())
        return [json.loads(line) for line in done.stdout.splitlines()]

    return query


def run_read(output: Path, since: str, command: Sequence[str]) -> bool:
    """Save one build with its rows and its commits. Return whether every Gold table is of this build.

    Raises:
        ValueError: `since` is no UTC time, so it cannot tell which tables are of this build.
    """
    datetime.strptime(since, TIME_FORMAT).replace(tzinfo=UTC)
    query = trino_query(command)
    reading = Reading(gold=read_layer(query, "gold"), silver=read_layer(query, "silver"))
    commits = last_commits(query, list(reading.gold))
    stale = stale_tables(commits, since)
    if stale:
        logger.error("No commit since %s, so not of this build: %s", since, ", ".join(stale))
        return False
    rows = read_rows(query, reading.gold | reading.silver)
    output.with_suffix(".rows.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    proof = {name: asdict(commit) for name, commit in commits.items() if commit}
    output.with_suffix(".commits.json").write_text(json.dumps(proof, indent=1) + "\n")
    save(reading, output)
    logger.info("RESULT gold %s tables=%d silver=%d", output.stem, len(reading.gold), len(reading.silver))
    return True


def run_table(name: str, command: Sequence[str]) -> None:
    """Print the rows and checksums of one table as JSON."""
    query = trino_query(command)
    columns = [str(row["Column"]) for row in query(f"DESCRIBE {CATALOG}.{name}")]
    ((rows, *checksums),) = (row.values() for row in query(checksum_sql(f"{CATALOG}.{name}", columns)))
    logger.info("%s", json.dumps({"rows": rows, "checksums": checksums}))


def run_compare(paths: Sequence[Path]) -> bool:
    """Print the table and every difference with the first file. Return whether there is none."""
    readings = {path.stem.removeprefix("gold-"): load(path) for path in paths}
    base, *others = readings
    logger.info("%s", markdown_table({label: reading.gold for label, reading in readings.items()}))
    equal = True
    for label in others:
        for layer, first, other in (
            ("silver", readings[base].silver, readings[label].silver),
            ("gold", readings[base].gold, readings[label].gold),
        ):
            found = compare(first, other)
            equal = equal and not found
            logger.info("RESULT compare %s %s %s differences=%d", layer, base, label, len(found))
            for item in found:
                logger.info("%s", item)
    return equal


def main() -> int:
    """Read the lake or compare files.

    Returns:
        0 when the reading counts or the files are equal, and 1 otherwise.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    read = modes.add_parser("read", help="save what Trino reads now")
    read.add_argument("output", type=Path)
    read.add_argument("since", help="UTC time after which every Gold table must have a commit")
    read.add_argument("command", nargs="+", help="the command of the Trino CLI, after --")
    one = modes.add_parser("table", help="print the rows and checksums of one table")
    one.add_argument("name", help="schema and table")
    one.add_argument("command", nargs="+", help="the command of the Trino CLI, after --")
    compared = modes.add_parser("compare", help="compare files with the first one")
    compared.add_argument("files", type=Path, nargs="+")
    args = parser.parse_args()
    if args.mode == "read":
        return 0 if run_read(args.output, args.since, args.command) else 1
    if args.mode == "table":
        run_table(args.name, args.command)
        return 0
    return 0 if run_compare(args.files) else 1


if __name__ == "__main__":
    sys.exit(main())
