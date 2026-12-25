# SPDX-License-Identifier: MPL-2.0
"""Compare the restored platform with T1, and the HR source and the ODS before anything can fill them again."""

from collections.abc import Iterable, Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict
from rt_backup import T1_FILE
from rt_cluster import Context, StepError
from rt_findings import record
from rt_platform import query
from rt_report import Finding
from rt_stand import Stand, TableStand, differences

DATABASES = ("hr", "ods")
EMPTY_CHECKSUM = "0"
# The texts of probe_stand.py, which made T1.
TABLES = """
SELECT schemaname, tablename FROM pg_tables
WHERE schemaname <> 'information_schema' AND NOT starts_with(schemaname, 'pg_') ORDER BY 1, 2
"""
CHECKSUM = "SELECT count(*), sum(hashtextextended({row}::text, 0)::numeric)::text FROM {table} {row}"
# psql runs each line that the first query makes, and `format` quotes the names of the tables.
TABLES_SCRIPT = f"""
SELECT format(
    $query$SELECT json_build_object('table', %L, 'rows', rows, 'checksum', checksum)
    FROM ({CHECKSUM.format(row="_probe_row", table="%I.%I")}) AS stand (rows, checksum)$query$,
    schemaname || '.' || tablename, schemaname, tablename
) FROM ({TABLES}) AS tables \\gexec
"""  # noqa: S608


class _TableLine(BaseModel):
    """One line of the answer of psql; an empty table has no checksum."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    table: str
    rows: int
    checksum: str | None


def load_stand(path: Path) -> Stand:
    """Return a saved stand."""
    return Stand.model_validate_json(path.read_text(encoding="utf-8"))


def parse_tables(database: str, lines: Iterable[str]) -> dict[str, TableStand]:
    """Return the stand per table, with keys `<database>.<schema>.<table>`, from the answer to `TABLES_SCRIPT`."""
    read = [_TableLine.model_validate_json(line) for line in lines]
    return {
        f"{database}.{item.table}": TableStand(rows=item.rows, checksum=item.checksum or EMPTY_CHECKSUM)
        for item in read
    }


def require_equal(ctx: Context, path: Path, found: Sequence[str]) -> None:
    """Check that there is no difference with T1.

    Args:
        ctx: The context.
        path: The file that gets a finding for each difference.
        found: The differences.

    Raises:
        StepError: There is a difference.
    """
    for line in found:
        record(ctx, path, Finding(step="verschil met T1", ok=False, detail=line))
    if found:
        msg = f"{len(found)} differences with T1"
        raise StepError(msg)


def compare_dump(ctx: Context, path: Path) -> str:
    """Compare every table of the HR source and the ODS with T1 through psql.

    Args:
        ctx: The context.
        path: The file that gets a finding for each difference.

    Returns:
        What is equal.

    Raises:
        StepError: A table differs from T1 or cannot be read.
    """
    t1 = load_stand(ctx.state_dir / T1_FILE)
    prefixes = tuple(f"{name}." for name in DATABASES)
    before = {name: table for name, table in t1.tables.items() if name.startswith(prefixes)}
    after: dict[str, TableStand] = {}
    for name in DATABASES:
        after |= parse_tables(name, query(ctx, name, TABLES_SCRIPT))
    now = Stand(taken_at=ctx.effects.now(), tables=after, services={})
    require_equal(ctx, path, differences(t1.model_copy(update={"tables": before, "services": {}}), now))
    rows = sum(table.rows for table in before.values())
    return (
        f"{len(before)} tabellen met {rows} rijen zijn gelijk aan T1, "
        "gelezen na het laden van de dump en voor de installatie van de laag full"
    )
