# SPDX-License-Identifier: MPL-2.0
"""Flink spike (#247): entry point of the runner. Usage: ``spike.py <phase>``.

Every phase logs one JSON line per outcome, after the word RESULT.
"""

import json
import logging
import random
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from functools import partial

import dagster as dg
import source
from duckdb import DuckDBPyConnection
from lake import S3Settings, connect, file_counts
from oracle import Expected, expected
from psycopg2.extensions import connection
from sensor import flink_contract_version
from setup import create_warehouse

logger = logging.getLogger("spike")

FLINK_URL = "http://jobmanager:8081"
MARQUEZ_URL = "http://marquez:5000/api/v1"
WAIT_SECONDS = 90
POLL_SECONDS = 0.2
SETTLE_SECONDS = 5
LATENCY_UPDATES = 50
LATE_VERSIONS = 2
VOLUME_PERSONS = 1000
VOLUME_CONTRACTS = 2000
VOLUME_UPDATES = 4
TABLES = ("contract_current", "contract_version", "contract_rejected")
# The columns of source.CONTRACT_COLUMNS that break exactly one rule of EMPLOYMENT_ROW_RULES.
BAD_CONTRACTS: dict[str, tuple[str, dict[str, object]]] = {
    "contract_id_missing": (" ", {}),
    "contract_type_unknown": ("BAD-type", {"contracttype": "X"}),
    "fte_missing": ("BAD-fte-null", {"fte": None}),
    "fte_out_of_range": ("BAD-fte-range", {"fte": Decimal(2)}),
    "start_date_missing": ("BAD-start", {"startdatum": None}),
    "end_before_start": ("BAD-end", {"einddatum": date(2025, 1, 1)}),
    "end_date_missing": ("BAD-fixed", {"contracttype": "T"}),
}


def report(question: str, name: str, *, ok: bool, detail: object = "") -> None:
    """Log one outcome as a RESULT line."""
    line = {"question": question, "test": name, "status": "werkt" if ok else "faalt", "detail": detail}
    logger.info("RESULT %s", json.dumps(line, ensure_ascii=False, default=str))


def wait_for(check: Callable[[], bool], timeout: float = WAIT_SECONDS) -> bool:
    """Poll until the check is true. Return false when the time limit passes."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(POLL_SECONDS)
    return False


def get_json(url: str) -> dict:
    """Return the JSON object at a fixed URL of the spike network."""
    with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310
        return json.load(response)


def rule_of(lake: DuckDBPyConnection, contract_id: str) -> str | None:
    """Return the rule of the last quarantine row of a contract, or None."""
    row = lake.execute(
        "SELECT rejection_rule FROM lake.hr_flink.contract_rejected WHERE contract_id = ? ORDER BY kafka_offset DESC",
        [contract_id],
    ).fetchone()
    return row and row[0]


def version_count(lake: DuckDBPyConnection, pattern: str) -> int:
    """Count the valid versions of the contracts that match a LIKE pattern."""
    sql = "SELECT count(*) FROM lake.hr_flink.contract_version WHERE contract_id LIKE ?"
    return lake.execute(sql, [pattern]).fetchone()[0]


def flink_tables(lake: DuckDBPyConnection) -> Expected:
    """Read the versions and the quarantine that Flink wrote, in the form of the oracle."""
    versions = lake.execute(
        "SELECT kafka_offset, contract_id, employment_type, fte, startdatum, valid_from, valid_to, deleted_at "
        "FROM lake.hr_flink.contract_version"
    ).fetchall()
    rejected = lake.execute(
        "SELECT kafka_offset, rejection_rule, superseded FROM lake.hr_flink.contract_rejected"
    ).fetchall()
    duplicates = len(versions) + len(rejected) - len({row[0] for row in versions}) - len({row[0] for row in rejected})
    if duplicates:
        msg = f"{duplicates} duplicate keys in the tables of Flink"
        raise ValueError(msg)
    return Expected({row[0]: row[1:] for row in versions}, {row[0]: row[1:] for row in rejected})


def differences(found: dict, wanted: dict) -> list[object]:
    """Return at most five offsets with a different row, as (offset, found, wanted)."""
    keys = sorted(found.keys() | wanted.keys())
    return [(key, found.get(key), wanted.get(key)) for key in keys if found.get(key) != wanted.get(key)][:5]


def compare(conn: connection, lake: DuckDBPyConnection, name: str) -> None:
    """Compare the three tables with the source and with the Polars rules, after Flink has caught up."""
    wanted = expected()

    def current() -> list[tuple[object, ...]]:
        columns = ", ".join(source.CONTRACT_COLUMNS)
        sql = f"SELECT {columns} FROM lake.hr_flink.contract_current ORDER BY contract_id"  # noqa: S608 - fixed names
        return lake.execute(sql).fetchall()

    wait_for(lambda: flink_tables(lake) == wanted and current() == source.current_contracts(conn), timeout=30)
    found = flink_tables(lake)
    rows = source.current_contracts(conn)
    report("2", f"{name}: contract_current equals the source", ok=current() == rows, detail=f"{len(rows)} rows")
    wrong = differences(found.versions, wanted.versions)
    detail = wrong or f"{len(wanted.versions)} versions"
    report("2", f"{name}: contract_version equals Polars", ok=not wrong, detail=detail)
    wrong = differences(found.rejected, wanted.rejected)
    detail = wrong or f"{len(wanted.rejected)} rejected"
    report("3", f"{name}: contract_rejected equals Polars", ok=not wrong, detail=detail)


def compare_again(conn: connection, lake: DuckDBPyConnection) -> None:
    """Compare the tables once more and count their files."""
    compare(conn, lake, "end")
    for table in TABLES:
        report("5", f"files of {table}", ok=True, detail=dict(file_counts(table)))


def scenarios(conn: connection, lake: DuckDBPyConnection) -> None:
    """Run the changes for questions 1 to 4 and compare the end state."""
    source.put_person(conn, source.MANAGER_ID)
    source.add_contract(conn, "OK-1")
    ok = wait_for(lambda: version_count(lake, "OK-1") == 1)
    report("1", "Flink writes with its own S3 key, DuckDB reads", ok=ok)

    source.set_fte(conn, "OK-1", Decimal("0.6"))
    source.set_fte(conn, "OK-1", Decimal(2))
    source.set_fte(conn, "OK-1", Decimal("0.7"))
    source.add_contract(conn, "OK-2")
    source.set_fte(conn, "OK-2", Decimal("0.9"))
    source.delete_contract(conn, "OK-2")
    source.add_contract(conn, "OK-3")
    source.delete_contract(conn, "OK-3")
    source.add_contract(conn, "OK-3", fte=Decimal(1))

    for contract_id, changes in BAD_CONTRACTS.values():
        source.add_contract(conn, contract_id, **changes)
    source.add_contract(conn, "BAD-two", contracttype="X", fte=None)
    source.add_contract(conn, "BAD-gone", fte=None)
    source.delete_contract(conn, "BAD-gone")
    for rule, (contract_id, _) in BAD_CONTRACTS.items():
        ok = wait_for(lambda rule=rule, contract_id=contract_id: rule_of(lake, contract_id) == rule)
        report("3", f"rule {rule}", ok=ok)
    report("3", "first of two rules wins", ok=rule_of(lake, "BAD-two") == "contract_type_unknown")

    source.add_contract(conn, "LATE-1", employee_id="LATE")
    source.set_fte(conn, "LATE-1", Decimal("0.4"))
    ok = wait_for(lambda: rule_of(lake, "LATE-1") == "person_unknown")
    report("4", "contract before the person is in quarantine", ok=ok)
    source.put_person(conn, "LATE", status="X")
    time.sleep(SETTLE_SECONDS)
    report("4", "a person with an unknown status changes nothing", ok=rule_of(lake, "LATE-1") == "person_unknown")
    source.put_person(conn, "LATE", status="A")
    ok = wait_for(lambda: rule_of(lake, "LATE-1") is None and version_count(lake, "LATE-1") == LATE_VERSIONS)
    report("4", "a valid person moves both versions out of quarantine", ok=ok)

    compare(conn, lake, "scenarios")
    for table in TABLES:
        report("2", f"files of {table}", ok=True, detail=dict(file_counts(table)))


def latency(conn: connection, lake: DuckDBPyConnection) -> None:
    """Measure the time from a commit in the source until DuckDB reads the new value."""
    seconds: dict[str, list[float]] = {"contract_current": [], "contract_version": []}
    source.add_contract(conn, "LAT-1", fte=Decimal("0.5"))
    wait_for(lambda: version_count(lake, "LAT-1") == 1)
    pauses = random.Random(247)  # noqa: S311 - spreads the updates over the checkpoint interval

    def seen(table: str, fte: Decimal) -> bool:
        sql = f"SELECT count(*) FROM lake.hr_flink.{table} WHERE contract_id = 'LAT-1' AND fte = ?"  # noqa: S608 - fixed names
        return lake.execute(sql, [fte]).fetchone()[0] > 0

    for step in range(1, LATENCY_UPDATES + 1):
        fte = Decimal("0.5") + Decimal(step) / 1000
        source.set_fte(conn, "LAT-1", fte)
        start = time.monotonic()
        waiting = set(seconds)
        while waiting and time.monotonic() - start < WAIT_SECONDS:
            for table in sorted(waiting):
                if seen(table, fte):
                    seconds[table].append(time.monotonic() - start)
                    waiting.discard(table)
            time.sleep(POLL_SECONDS)
        time.sleep(pauses.random())
    for table, values in seconds.items():
        if len(values) < LATENCY_UPDATES:
            report("5", f"latency of {table}", ok=False, detail=f"{len(values)} of {LATENCY_UPDATES} updates seen")
            continue
        numbers = {
            "median_s": statistics.median(values),
            "p95_s": statistics.quantiles(values, n=20)[-1],
            "max_s": max(values),
        }
        rounded = {name: round(value, 2) for name, value in numbers.items()}
        report("5", f"latency of {table}", ok=True, detail=rounded)


def last_checkpoint() -> dict[str, object]:
    """Return the size and the duration of the last completed checkpoint of the job."""
    job = next(job for job in get_json(f"{FLINK_URL}/jobs/overview")["jobs"] if job["state"] == "RUNNING")
    done = get_json(f"{FLINK_URL}/jobs/{job['jid']}/checkpoints")["latest"]["completed"]
    return {"state_bytes": done["state_size"], "duration_ms": done["end_to_end_duration"]}


def volume(conn: connection, lake: DuckDBPyConnection) -> None:
    """Load 10,000 contract changes and wait until Flink has written every version."""
    report("5", "checkpoint before the volume", ok=True, detail=last_checkpoint())
    start = time.monotonic()
    source.load_volume(conn, VOLUME_PERSONS, VOLUME_CONTRACTS, VOLUME_UPDATES)
    loaded = time.monotonic() - start
    total = VOLUME_CONTRACTS * (VOLUME_UPDATES + 1)
    ok = wait_for(lambda: version_count(lake, "VC%") == total, timeout=300)
    detail = {"changes": total, "source_s": round(loaded, 1), "caught_up_s": round(time.monotonic() - start, 1)}
    report("5", "volume", ok=ok, detail=detail)
    time.sleep(SETTLE_SECONDS)
    report("5", "checkpoint after the volume", ok=True, detail=last_checkpoint())
    compare(conn, lake, "volume")


def orchestration(conn: connection, lake: DuckDBPyConnection) -> None:
    """Evaluate the Dagster sensor on the commits of Flink, and read the lineage from Marquez."""
    instance = dg.DagsterInstance.ephemeral()

    def tick(cursor: str | None) -> tuple[int, str | None, dict[str, object]]:
        context = dg.build_sensor_context(instance=instance, cursor=cursor)
        result = flink_contract_version(context)
        if isinstance(result, dg.SkipReason):
            return 0, context.cursor, {}
        event = result.asset_events[0]
        instance.report_runless_asset_event(event)
        return len(result.asset_events), result.cursor, {name: item.value for name, item in event.metadata.items()}

    count, cursor, metadata = tick(None)
    report("6", "sensor reports the commits so far", ok=count == 1, detail=metadata)
    before = file_counts("contract_version")["empty_snapshots"]
    wait_for(lambda: file_counts("contract_version")["empty_snapshots"] > before)
    count, cursor, _ = tick(cursor)
    new_empty = file_counts("contract_version")["empty_snapshots"] - before
    report("6", "sensor ignores empty snapshots", ok=count == 0 and new_empty > 0, detail=f"{new_empty} empty")
    versions = version_count(lake, "OK-1")
    source.set_fte(conn, "OK-1", Decimal("0.75"))
    wait_for(lambda: version_count(lake, "OK-1") == versions + 1)
    count, _, metadata = tick(cursor)
    report("6", "sensor reports one new commit", ok=count == 1, detail=metadata)

    events = get_json(f"{MARQUEZ_URL}/events/lineage?limit=100")["events"]
    inputs = sorted({(item["namespace"], item["name"]) for event in events for item in event["inputs"]})
    outputs = sorted({(item["namespace"], item["name"]) for event in events for item in event["outputs"]})
    report("6", "lineage: Kafka topics as input", ok=bool(inputs), detail=inputs)
    report("6", "lineage: Iceberg tables as output", ok=bool(outputs), detail=outputs)
    try:
        jobs = get_json(f"{MARQUEZ_URL}/jobs?limit=100")["jobs"]
    except urllib.error.HTTPError as err:
        report("6", "lineage: Marquez can list its jobs", ok=False, detail=f"HTTP {err.code}")
    else:
        report("6", "lineage: Marquez can list its jobs", ok=True, detail=[job["name"] for job in jobs])


def main(phase: str) -> None:
    """Run one phase."""
    logging.basicConfig(level=logging.WARNING, format="%(message)s", stream=sys.stdout)
    logger.setLevel(logging.INFO)
    s3 = S3Settings()
    if phase == "setup":
        create_warehouse(s3)
        return
    phases = {
        "scenarios": scenarios,
        "latency": latency,
        "volume": volume,
        "orchestration": orchestration,
        "compare": compare_again,
    }
    run = partial(phases[phase], source.connect(source.SourceSettings()), connect(s3))
    run()


if __name__ == "__main__":
    main(sys.argv[1])
