# SPDX-License-Identifier: MPL-2.0
"""Offline tests of the split Gold in the pseudonymisation spike (#421)."""

import base64
import functools
import hmac
import importlib
import json
import sys
from datetime import date
from pathlib import Path
from types import ModuleType

import httpx
import polars as pl
import pytest
from polars.testing import assert_frame_equal

from etl.platinum import build_fte_per_ou
from seed.generate import REFERENCE_DATE

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE = REPO_ROOT / "spikes" / "openbao-pseudonimisering"
RUNNER = SPIKE / "runner"


def load(name: str) -> ModuleType:
    """Import a module of the spike runner."""
    sys.path.insert(0, str(RUNNER))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(RUNNER))


treatment = load("ps_treatment")
bao = load("ps_bao")
source = load("ps_source")
scan = load("ps_scan")
chain = load("ps_chain")
split = load("ps_split")

Tables = dict[str, pl.DataFrame]
DATED = ["valid_from", "valid_to", "is_current"]
EXACT = ["modified_at", "valid_from", "valid_to", "is_current"]
OUTPUT = {
    "gold.hr_employee": ["person_key", "manager_person_key", "employment_status", "employment_status_source",
        "primary_org_unit_id", "first_start_date", "last_end_date", *DATED],
    "gold.hr_contract": ["contract_key", "person_key", "org_unit_id", "cost_centre_code", "contract_type", "fte",
        "fte_total", "employer_id", "employer_name", "start_date", "end_date", *DATED],
    "gold.hr_organisation": ["org_unit_id", "name", "short_name", "parent_org_unit_id", "org_unit_type",
        "hierarchy_level", "cost_centre_code", "manager_person_key", "path", *EXACT],
    "identity.hr_employee_identity": ["person_key", "employee_id", "given_name", "surname_prefix", "surname",
        "display_name", "bsn", *EXACT],
    "identity.hr_contract_identity": ["contract_key", "contract_id", *EXACT],
    "identity.hr_absence_identity": ["absence_key", "absence_id", *EXACT],
    "sensitive.hr_contract_salary": ["contract_key", "scale", "salary", *DATED],
    "sensitive.hr_absence": ["absence_key", "person_key", "start_date", "end_date", "reason", *DATED],
}  # fmt: skip


def fake_hmac(values: list[str]) -> list[bytes]:
    """Return an offline digest of each value."""
    return [hmac.digest(b"k", value.encode(), "sha256") for value in values]


def bronze(*sources: source.SpikeSource) -> Tables:
    """Return the source rows as bronze tables, with the load columns of dlt."""
    return {
        f"hr_{table}": pl.concat(frames).with_columns(
            pl.lit("load").alias("_dlt_load_id"), pl.int_range(pl.len()).cast(pl.String).alias("_dlt_id")
        )
        for table, *frames in zip(source.TABLES, *sources, strict=True)
    }


@functools.cache
def batch() -> tuple[Tables, Tables]:
    """Return silver and the traceable gold of the batch route, after the changes."""
    silver = chain.build_silver(bronze(source.build_source(), source.build_changes()))
    return silver, chain.build_gold(silver, REFERENCE_DATE)


def split_batch() -> split.SplitGold:
    silver, gold = batch()
    return split.split_gold(gold, split.build_keys(silver, fake_hmac))


def with_value(gold: Tables, table: str, row: pl.Expr, **values: pl.Expr) -> Tables:
    """Return gold with other values in the rows of one table that match ``row``."""
    changed = [pl.when(row).then(value).otherwise(pl.col(name)).alias(name) for name, value in values.items()]
    return gold | {table: gold[table].with_columns(changed)}


def test_hmac_uses_the_given_key_version() -> None:
    """A client for version 2 asks for version 2, and refuses a digest of version 1."""
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(json.loads(request.content)["key_version"])
        signed = f"vault:v{replies.pop(0)}:{base64.b64encode(b'd' * 32).decode()}"
        return httpx.Response(200, json={"data": {"batch_results": [{"hmac": signed}]}})

    replies = [2, 1]
    http = httpx.Client(transport=httpx.MockTransport(answer), base_url="http://kluis/v1/")
    hmac_v2 = bao.BaoHmac(http, "token", key_version=2)
    assert hmac_v2(["persnr:1"]) == [b"d" * 32]
    with pytest.raises(treatment.HmacError, match="unexpected key version"):
        hmac_v2(["persnr:1"])
    assert asked == [2, 2]


def test_contract_key_is_no_employee_number() -> None:
    """Digits inside a contract key do not count as a number of the source."""
    secrets = source.secret_values(source.build_source())
    number = min(secrets.employee_ids)
    key = f"contract_a{number}b".ljust(len("contract_") + 32, "0")
    assert scan.find_values(key, secrets) == {}


def test_split_gives_the_agreed_columns() -> None:
    parts = split_batch()._asdict()
    found = {f"{part}.{name}": rows.columns for part, tables in parts.items() for name, rows in tables.items()}
    assert found == OUTPUT


def test_every_gold_column_is_assigned() -> None:
    assert {name: set(rows.columns) for name, rows in batch()[1].items()} == {
        name: set(columns) for name, columns in split.COLUMNS.items()
    }


def test_unknown_column_stops() -> None:
    silver, gold = batch()
    wider = gold | {"hr_employee": gold["hr_employee"].with_columns(pl.lit("geheim").alias("phone"))}
    with pytest.raises(split.SplitError, match=r"hr_employee.*phone") as error:
        split.split_gold(wider, split.build_keys(silver, fake_hmac))
    assert "geheim" not in str(error.value)


def test_unknown_table_stops() -> None:
    silver, gold = batch()
    wider = gold | {"hr_payroll": gold["hr_employee"]}
    with pytest.raises(split.SplitError, match="hr_payroll"):
        split.split_gold(wider, split.build_keys(silver, fake_hmac))


@pytest.mark.parametrize(
    ("table", "column"),
    [("hr_employee", "employee_id"), ("hr_contract", "contract_id"), ("hr_contract", "employee_id"),
     ("hr_organisation", "manager_employee_id"), ("hr_absence", "absence_id")],
)  # fmt: skip
def test_id_without_a_key_stops(table: str, column: str) -> None:
    silver, gold = batch()
    first = pl.int_range(pl.len()) == 0
    broken = with_value(gold, table, first, **{column: pl.lit("999999")})
    with pytest.raises(split.SplitError, match=rf"{table}.*{column}.*1") as error:
        split.split_gold(broken, split.build_keys(silver, fake_hmac))
    assert "999999" not in str(error.value)


def test_empty_manager_stays_empty() -> None:
    before = batch()[1]["hr_employee"]["manager_employee_id"].null_count()
    assert before > 0
    assert split_batch().gold["hr_employee"]["manager_person_key"].null_count() == before


def test_changed_bsn_of_an_absence_stops() -> None:
    """The ODS takes the BSN of an absence from the person, so another BSN would change it silently."""
    silver, gold = batch()
    broken = with_value(gold, "hr_absence", pl.int_range(pl.len()) == 0, bsn=pl.lit("000000000"))
    with pytest.raises(split.SplitError, match=r"hr_absence.*bsn.*1"):
        split.split_gold(broken, split.build_keys(silver, fake_hmac))


@pytest.mark.parametrize("side", ["absence", "employee", "both", "no_current_employee"])
def test_bsn_that_cannot_be_compared_stops(side: str) -> None:
    """An empty BSN or a person without a current row counts as another BSN."""
    silver, gold = batch()
    absence = gold["hr_absence"].row(0, named=True)
    person = pl.col("employee_id") == absence["employee_id"]
    first = pl.int_range(pl.len()) == 0
    empty = pl.lit(None, dtype=pl.String)
    broken = gold
    if side in ("absence", "both"):
        broken = with_value(broken, "hr_absence", first, bsn=empty)
    if side in ("employee", "both"):
        broken = with_value(broken, "hr_employee", person, bsn=empty)
    if side == "no_current_employee":
        broken = with_value(broken, "hr_employee", person, is_current=pl.lit(value=False))
    with pytest.raises(split.SplitError, match=r"hr_absence\.bsn: \d+ "):
        split.split_gold(broken, split.build_keys(silver, fake_hmac))


def test_key_tables_hold_one_row_per_id() -> None:
    silver = batch()[0]
    keys = split.build_keys(silver, fake_hmac)
    assert {name: rows.columns for name, rows in keys.items()} == {
        "hr_person_key": ["employee_id", "person_key"],
        "hr_contract_key": ["contract_id", "contract_key"],
        "hr_absence_key": ["absence_id", "absence_key"],
    }
    for rows in keys.values():
        identifier, key = rows.columns
        assert rows[identifier].n_unique() == rows[key].n_unique() == rows.height
        assert rows[key].is_sorted()


@pytest.mark.parametrize(
    ("table", "column", "domain"),
    [("hr_person_key", "person_key", "persnr"), ("hr_contract_key", "contract_key", "contract"),
     ("hr_absence_key", "absence_key", "verzuim")],
)  # fmt: skip
def test_key_is_the_hmac_of_its_domain(table: str, column: str, domain: str) -> None:
    identifier, key = split.build_keys(batch()[0], fake_hmac)[table].row(0)
    digest = hmac.digest(b"k", f"{domain}:{identifier}".encode(), "sha256")
    assert key == f"{domain}_{digest[:16].hex()}", column


def test_spaces_give_the_same_person_key() -> None:
    built = source.build_source()
    spaced = built._replace(employees=built.employees.with_columns(" " + pl.col("employee_id") + " "))
    keys = [split.build_keys(chain.build_silver(bronze(s)), fake_hmac)["hr_person_key"] for s in (built, spaced)]
    assert keys[0].equals(keys[1])


def test_dates_are_the_date_in_utc() -> None:
    silver, gold = batch()
    late = pl.lit("2026-03-01T00:30:00+01:00").str.to_datetime(time_zone="Europe/Amsterdam")
    contracts = gold["hr_contract"].with_columns(valid_from=late, valid_to=late)
    rows = split.split_gold(gold | {"hr_contract": contracts}, split.build_keys(silver, fake_hmac))
    assert rows.gold["hr_contract"]["valid_from"].unique().to_list() == [date(2026, 2, 28)]
    assert rows.gold["hr_contract"]["valid_to"].unique().to_list() == [date(2026, 2, 28)]


def test_gold_holds_no_source_value() -> None:
    secrets = source.secret_values(source.build_source(), source.build_changes())
    parts = split_batch()
    texts = [scan.frame_text(rows) for rows in parts.gold.values()]
    assert [scan.find_values(text, secrets) for text in texts] == [{}, {}, {}]
    for name in ("hr_employee", "hr_contract"):
        assert not [d for d in parts.gold[name].dtypes if isinstance(d, pl.Datetime)]


def test_rows_are_sorted_on_their_key() -> None:
    for tables in split_batch():
        for rows in tables.values():
            assert rows[rows.columns[0]].is_sorted()


def assert_same_ods(found: Tables, expected: Tables) -> None:
    assert found.keys() == expected.keys()
    for name, rows in expected.items():
        key = chain.ODS_TABLES[name].key
        assert_frame_equal(found[name].sort(key), rows.sort(key))


def test_ods_is_equal_to_the_unsplit_ods() -> None:
    assert_same_ods(split.join_ods(split_batch()), chain.ods_rows(batch()[1]))


def test_ods_does_not_depend_on_the_row_order() -> None:
    parts = split.SplitGold(*({name: rows.reverse() for name, rows in tables.items()} for tables in split_batch()))
    assert_same_ods(split.join_ods(parts), chain.ods_rows(batch()[1]))


@pytest.mark.parametrize(
    ("part", "table"),
    [("gold", "hr_employee"), ("gold", "hr_contract"), ("identity", "hr_employee_identity"),
     ("identity", "hr_contract_identity"), ("identity", "hr_absence_identity"),
     ("sensitive", "hr_contract_salary"), ("sensitive", "hr_absence")],
)  # fmt: skip
def test_missing_counterpart_stops(part: str, table: str) -> None:
    """A run that stopped between two catalogs must not delete rows from the ODS."""
    parts = split_batch()
    tables = getattr(parts, part)
    first = tables[table].filter("is_current").head(1)
    fewer = tables | {table: tables[table].join(first, on=tables[table].columns[0], how="anti")}
    with pytest.raises(split.SplitError, match="1"):
        split.join_ods(parts._replace(**{part: fewer}))


@pytest.mark.parametrize(
    ("part", "table", "column"),
    [("gold", "hr_contract", "person_key"), ("sensitive", "hr_absence", "person_key"),
     ("gold", "hr_employee", "manager_person_key"), ("gold", "hr_organisation", "manager_person_key")],
)  # fmt: skip
def test_unknown_person_stops(part: str, table: str, column: str) -> None:
    """A row that points to a person without a row stops, and the message holds no key."""
    parts = split_batch()
    tables = getattr(parts, part)
    rows = tables[table].with_row_index("row")
    target = rows.filter(pl.col("is_current") & pl.col(column).is_not_null())["row"][0]
    unknown = pl.when(pl.col("row") == target).then(pl.lit("persnr_unknown")).otherwise(pl.col(column))
    broken = tables | {table: rows.with_columns(unknown.alias(column)).drop("row")}
    with pytest.raises(split.SplitError, match=rf"^{table}\b.*\b1\b") as error:
        split.join_ods(parts._replace(**{part: broken}))
    assert "persnr_" not in str(error.value)


def test_manager_without_a_current_row_is_found() -> None:
    """The number of a manager comes from any version of the identity."""
    parts = split_batch()
    identities = parts.identity["hr_employee_identity"]
    former = identities.head(1).with_columns(
        person_key=pl.lit("persnr_former"), employee_id=pl.lit("999999"), is_current=pl.lit(value=False)
    )
    organisations = parts.gold["hr_organisation"].with_columns(manager_person_key=pl.lit("persnr_former"))
    changed = parts._replace(
        gold=parts.gold | {"hr_organisation": organisations},
        identity=parts.identity | {"hr_employee_identity": pl.concat([identities, former])},
    )
    assert split.join_ods(changed)["hr_organisation"]["manager_employee_id"].unique().to_list() == ["999999"]


def test_two_versions_on_one_day_give_one_row() -> None:
    built, changes = source.build_source(), source.build_changes()
    later = changes.employees.with_columns(pl.col("mutatiedatum") + pl.duration(hours=1))
    silver = chain.build_silver(bronze(built, changes, changes._replace(employees=later)))
    gold = chain.build_gold(silver, REFERENCE_DATE)
    parts = split.split_gold(gold, split.build_keys(silver, fake_hmac))
    assert_same_ods(split.join_ods(parts), chain.ods_rows(gold))


def test_platinum_is_equal() -> None:
    gold = batch()[1]
    expected = build_fte_per_ou(gold["hr_contract"], gold["hr_organisation"], REFERENCE_DATE)
    assert_frame_equal(split.build_platinum(split_batch().gold, REFERENCE_DATE), expected)
