# SPDX-License-Identifier: MPL-2.0
"""Offline tests of the split Gold in the pseudonymisation spike (#421)."""

import base64
import functools
import hashlib
import hmac
import importlib
import importlib.util
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import textwrap
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace

import duckdb
import httpx
import polars as pl
import psycopg2
import pytest
import yaml
from polars.testing import assert_frame_equal
from pydantic import ValidationError

from etl.platinum import build_fte_per_ou
from seed.generate import REFERENCE_DATE
from srdp.io.ducklake import CatalogPath

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE = REPO_ROOT / "spikes" / "openbao-pseudonimisering"
RUNNER = SPIKE / "runner"
JUSTFILE = REPO_ROOT / "Justfile"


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
cdc_route = load("ps_split_cdc")
storage = load("ps_split_storage")
loading = load("ps_split_load")
split_checks = load("ps_split_checks")
analyst = load("ps_split_analyst")
write_tables = load("ps_load").write_tables


def load_entry() -> ModuleType:
    """Import the entry point under its own name, with the modules of the runner on the path."""
    spec = importlib.util.spec_from_file_location("openbao_split", RUNNER / "split.py")
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(RUNNER))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(RUNNER))
    return module


entry = load_entry()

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
    silver = chain.build_silver(bronze(*cdc_route.split_sources()))
    return silver, chain.build_gold(silver, REFERENCE_DATE)


@functools.cache
def cdc() -> tuple[Tables, Tables]:
    """Return silver and the traceable gold of the CDC route, after the changes and the deletion."""
    messages = cdc_route.change_messages(*cdc_route.split_sources())
    silver = cdc_route.build_cdc_silver(cdc_route.bronze_changes(messages))
    return silver, chain.build_gold(silver, REFERENCE_DATE)


Route = Callable[[], tuple[Tables, Tables]]
both_routes = pytest.mark.parametrize("route", [batch, cdc], ids=["batch", "cdc"])


def split_route(route: Route) -> split.SplitGold:
    silver, gold = route()
    return split.split_gold(gold, split.build_keys(silver, fake_hmac))


def split_batch() -> split.SplitGold:
    return split_route(batch)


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


@both_routes
def test_gold_holds_no_source_value(route: Route) -> None:
    secrets = source.secret_values(*cdc_route.split_sources())
    parts = split_route(route)
    texts = [scan.frame_text(rows) for rows in parts.gold.values()]
    assert [scan.find_values(text, secrets) for text in texts] == [{}, {}, {}]
    for name in ("hr_employee", "hr_contract"):
        assert not [d for d in parts.gold[name].dtypes if isinstance(d, pl.Datetime)]


def test_rows_are_sorted_on_their_key() -> None:
    for tables in split_batch():
        for rows in tables.values():
            assert rows[rows.columns[0]].is_sorted()


@both_routes
def test_split_keeps_every_row(route: Route) -> None:
    """Each table of a part has the rows of the unsplit gold, also the closed ones."""
    gold = route()[1]
    sources = {
        "hr_employee_identity": "hr_employee",
        "hr_contract_identity": "hr_contract",
        "hr_contract_salary": "hr_contract",
        "hr_absence_identity": "hr_absence",
    }
    found = {name: rows.height for tables in split_route(route) for name, rows in tables.items()}
    assert found == {name: gold[sources.get(name, name)].height for name in found}
    assert all(gold[name].filter(~pl.col("is_current")).height for name in ("hr_employee", "hr_contract"))


def assert_same_ods(found: Tables, expected: Tables) -> None:
    assert found.keys() == expected.keys()
    for name, rows in expected.items():
        key = chain.ODS_TABLES[name].key
        assert_frame_equal(found[name].sort(key), rows.sort(key))


@both_routes
def test_ods_is_equal_to_the_unsplit_ods(route: Route) -> None:
    assert_same_ods(split.join_ods(split_route(route)), chain.ods_rows(route()[1]))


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
    day = pl.col("valid_from").dt.convert_time_zone("UTC").dt.date().alias("day")
    versions = gold["hr_employee"].group_by("employee_id", day).len()
    assert versions.filter(pl.col("len") > 1)["employee_id"].to_list() == changes.employees["employee_id"].to_list()
    parts = split.split_gold(gold, split.build_keys(silver, fake_hmac))
    assert_same_ods(split.join_ods(parts), chain.ods_rows(gold))


@both_routes
def test_platinum_is_equal(route: Route) -> None:
    gold = route()[1]
    expected = build_fte_per_ou(gold["hr_contract"], gold["hr_organisation"], REFERENCE_DATE)
    assert_frame_equal(split.build_platinum(split_route(route).gold, REFERENCE_DATE), expected)


def test_absence_dates_occur_nowhere_else() -> None:
    sources = cdc_route.split_sources()
    absences = {d for s in sources for c in ("startdatum", "einddatum") for d in s.absences[c].drop_nulls()}
    others = {
        value.date() if isinstance(value, datetime) else value
        for s in sources
        for rows in (s.organisation_units, s.employees, s.contracts, s.absences.select("mutatiedatum"))
        for row in rows.iter_rows()
        for value in row
        if isinstance(value, date)
    }
    assert absences
    assert not absences & others


def test_cdc_and_batch_share_their_keys() -> None:
    keys = [split.build_keys(route()[0], fake_hmac) for route in (batch, cdc)]
    assert {name: rows.rows() for name, rows in keys[0].items()} == {n: rows.rows() for n, rows in keys[1].items()}


def test_deletion_closes_every_row_of_the_person() -> None:
    gold = cdc()[1]
    for table in ("hr_employee", "hr_contract", "hr_absence"):
        rows = gold[table].filter(employee_id="100004")
        assert rows.height > 0
        assert rows.filter("is_current").is_empty()
        assert rows["valid_to"].max() == cdc_route.DELETED_AT


def test_deleted_manager_keeps_the_unit() -> None:
    ods = split.join_ods(split.split_gold(cdc()[1], split.build_keys(cdc()[0], fake_hmac)))
    assert ods["hr_organisation"].filter(manager_employee_id="100004").height == 1
    assert ods["hr_employee"].filter(employee_id="100004").is_empty()


def test_cdc_rejects_the_same_rows() -> None:
    names = {"hr_person_rejected": "employee_id", "hr_employment_rejected": "contract_id",
             "hr_absence_rejected": "verzuim_id"}  # fmt: skip
    own = ~pl.col("rejection_rule").is_in(["person_deleted", "organisation_deleted"])
    found = [{n: sorted(route()[0][n].filter(own)[key]) for n, key in names.items()} for route in (batch, cdc)]
    assert found[0] == found[1]
    assert all(found[0].values())


def test_messages_hold_the_agreed_changes() -> None:
    """Each table has its snapshot, then its changes, and the delete holds only the key."""
    sources = cdc_route.split_sources()
    messages = cdc_route.change_messages(*sources)
    payloads = {table: [json.loads(value)["payload"] for value in values] for table, values in messages.items()}
    rows = dict(zip(source.TABLES, (table.height for table in sources[0]), strict=True))
    assert {table: Counter(payload["op"] for payload in found) for table, found in payloads.items()} == {
        "organisation_unit": {"r": rows["organisation_unit"]},
        "employee": {"r": rows["employee"], "u": 1, "d": 1},
        "contract": {"r": rows["contract"], "u": 1},
        "verzuim": {"r": rows["verzuim"], "c": 1},
    }
    deletion = payloads["employee"][-1]
    assert {column: value for column, value in deletion["before"].items() if value is not None} == {
        "employee_id": "100004"
    }
    assert deletion["after"] is None


def test_cdc_gives_the_ods_of_batch() -> None:
    """Apart from the deleted employee and the change times, both routes give the same values."""
    kept = pl.col("employee_id") != "100004"
    found, expected = (
        {
            name: rows.drop("modified_at").filter(pl.lit(value=True) if name == "hr_organisation" else kept)
            for name, rows in chain.ods_rows(route()[1]).items()
        }
        for route in (cdc, batch)
    )
    assert_same_ods(found, expected)


def test_absence_ends_at_the_first_deletion() -> None:
    """A version from the deletion of the person on is dropped, and the earliest deletion counts."""
    early, middle, late = (datetime(2026, 12, day, tzinfo=UTC) for day in (3, 4, 5))
    persons = pl.DataFrame({
        "primaryCode": [{"code": "1"}, {"code": "2"}], "bsn": ["000000001", "000000002"],
        "deleted_at": [late, None], "modified_at": [early, early], "_dlt_load_id": ["l", "l"], "_dlt_id": ["a", "b"],
    })  # fmt: skip
    absences = pl.DataFrame(
        {
            "absence_id": ["own", "person", "after", "other"],
            "bsn": ["000000001", "000000001", "000000001", "000000002"],
            "modified_at": [early, early, late, late],
            "deleted_at": [middle, None, None, None],
        }
    )
    closed = cdc_route.close_absences(absences, persons)
    assert closed.columns == absences.columns
    assert dict(closed.select("absence_id", "deleted_at").rows()) == {"own": middle, "person": late, "other": None}


def compose() -> dict[str, dict]:
    """Load the Compose file of the spike."""
    return yaml.safe_load((SPIKE / "compose.yml").read_text())


def test_every_catalog_has_its_own_storage() -> None:
    found = [storage.storage(route, catalog) for route in storage.ROUTES for catalog in storage.CATALOGS]
    for column in zip(*found, strict=True):
        assert len(set(column)) == 8
    assert {s.db for s in found if s.data_path.is_relative_to("/gold")} == {"batch_gold", "cdc_gold"}


def test_unknown_catalog_stops() -> None:
    with pytest.raises(ValueError, match="platinum"):
        storage.storage("batch", "platinum")


@pytest.mark.parametrize(
    ("catalog", "writer", "user", "password"),
    [
        ("werk", True, "cdc_werk_writer", "pw-writer"),
        ("gold", True, "cdc_gold_writer", "pw-writer"),
        ("sensitive", False, "cdc_sensitive_reader", "pw-reader"),
        ("gold", False, "cdc_gold_reader", "pw-analyst"),
    ],
)
def test_catalog_uses_its_own_role(
    monkeypatch: pytest.MonkeyPatch, catalog: str, user: str, password: str, *, writer: bool
) -> None:
    """The role and password follow the catalog, and only a writer attaches without READ_ONLY."""
    monkeypatch.setattr(storage, "storage_backend_from_env", lambda settings: CatalogPath(settings.data_path))
    for kind in ("writer", "reader", "analyst"):
        monkeypatch.setenv(f"SPLIT_SPIKE_{kind.upper()}_PASSWORD", f"pw-{kind}")
    target = storage.SplitSettings().catalog("cdc", catalog, writer=writer).dlt_credentials()
    secret, attach = (statement.get_secret_value() for statement in target.attach_statements)
    assert f"PASSWORD '{password}'" in secret
    assert target.catalog_url.get_secret_value() == f"postgresql://{user}@lake-db:5432/cdc_{catalog}"
    assert ("READ_ONLY" in attach) is not writer
    assert target.extension_directory == "/cache/extensions"


def test_empty_password_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compose passes an empty value for a password that is missing from the secret file."""
    monkeypatch.setenv("SPLIT_SPIKE_ANALYST_PASSWORD", "")
    with pytest.raises(ValidationError, match="analyst_password"):
        storage.AnalystSettings()


def test_analyst_gets_only_gold() -> None:
    analyst = compose()["services"]["analist"]
    secrets = [name for name in analyst["environment"] if re.search("PASSWORD|TOKEN|KEY", name)]
    assert secrets == ["SPLIT_SPIKE_ANALYST_PASSWORD"]
    assert all(volume.split(":")[2].startswith("ro") for volume in analyst["volumes"])
    data = {volume.split(":")[1] for volume in analyst["volumes"]} & {"/gold", "/lake", "/work", "/audit", "/logs"}
    assert data == {"/gold"}


def test_analyst_network_holds_only_the_catalog() -> None:
    services = compose()["services"]
    on_network = {name for name, service in services.items() if "analist" in service.get("networks", [])}
    assert on_network == {"analist", "lake-db"}
    assert services["analist"]["networks"] == ["analist"]
    assert compose()["networks"]["analist"] == {"internal": True}


def test_analyst_runs_like_the_runner() -> None:
    services = compose()["services"]
    for setting in ("image", "working_dir"):
        assert services["analist"][setting] == services["runner"][setting]


def test_catalog_db_is_on_both_networks() -> None:
    """Without ``default`` the runner cannot reach the catalog."""
    assert compose()["services"]["lake-db"]["networks"] == ["default", "analist"]


@pytest.mark.parametrize(("chosen", "started"), [({}, "spike.py"), ({"SPIKE_SCRIPT": "split.py"}, "split.py")])
def test_runner_starts_the_chosen_script(tmp_path: Path, chosen: dict[str, str], started: str) -> None:
    """Run the entrypoint with a fake ``uv``, and with ``echo`` as Python."""
    (tmp_path / "uv").write_text("#!/bin/sh\n")
    (tmp_path / "uv").chmod(0o755)
    _, flag, script, name = compose()["services"]["runner"]["entrypoint"]
    script = script.replace("$$", "$").replace("/cache/venv/bin/python", "echo")
    shell = shutil.which("sh")
    assert shell is not None
    command = [shell, flag, script, name, "load", "batch"]
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin"} | chosen
    done = subprocess.run(command, env=env, capture_output=True, text=True, check=True)  # noqa: S603 - fixed command
    assert done.stdout.split() == [f"spikes/openbao-pseudonimisering/runner/{started}", "load", "batch"]


def result_lines(caplog: pytest.LogCaptureFixture) -> dict[str, dict]:
    """Return the logged RESULT lines by name."""
    lines = [json.loads(m.removeprefix("RESULT ")) for m in caplog.messages if m.startswith("RESULT ")]
    return {line["name"]: line for line in lines}


def test_unequal_platinum_fails_the_build(caplog: pytest.LogCaptureFixture) -> None:
    times = dict.fromkeys(loading.STEPS, 0.1)
    loader = SimpleNamespace(build=lambda _route, _hmac: next(answers))
    answers = iter([(times, True), (times, False), (times, True)])
    with caplog.at_level(logging.INFO):
        assert loading.measure_builds(loader, "batch", fake_hmac) is False
    assert result_lines(caplog)["batch-platinum-equal"]["outcome"] == "fails"


def test_build_times_are_the_median(caplog: pytest.LogCaptureFixture) -> None:
    answers = iter([(dict.fromkeys(loading.STEPS, seconds), True) for seconds in (0.5, 0.1, 0.2)])
    loader = SimpleNamespace(build=lambda _route, _hmac: next(answers))
    with caplog.at_level(logging.INFO):
        assert loading.measure_builds(loader, "cdc", fake_hmac) is True
    lines = result_lines(caplog)
    assert set(lines) == {
        "cdc-keys", "cdc-gold", "cdc-ods-direct", "cdc-split", "cdc-write", "cdc-platinum", "cdc-ods-split",
        "cdc-platinum-equal",
    }  # fmt: skip
    assert lines["cdc-write"]["outcome"] == "measured"
    assert lines["cdc-write"]["detail"] == {"median_seconds": 0.2, "seconds": [0.5, 0.1, 0.2]}
    assert lines["cdc-platinum-equal"]["outcome"] == "ok"


def test_expire_removes_old_files(tmp_path: Path) -> None:
    """The statements of ``expire`` leave no file and no row of an older table."""
    with duckdb.connect() as lake:
        lake.execute("INSTALL ducklake; LOAD ducklake")
        lake.execute(f"ATTACH 'ducklake:{tmp_path}/meta.db' AS ducklake (DATA_PATH '{tmp_path}/data')")
        for prefix in ("old", "new"):
            rows = pl.DataFrame({"key": [f"{prefix}{number}" for number in range(100)]})
            write_tables(lake, "gold", {"hr_employee": rows})
        for statement in loading.EXPIRE_SQL:
            lake.execute(statement)
    files = [pl.read_parquet(path) for path in (tmp_path / "data").rglob("*.parquet")]
    assert [rows["key"].str.starts_with("new").all() for rows in files] == [True]


class LocalCatalogs:
    """The catalogs of ``SplitSettings`` as DuckLake files below one directory. A reader cannot write."""

    def __init__(self, root: Path) -> None:
        """Store the directory."""
        self.root = root

    def catalog(self, route: str, catalog: str, *, writer: bool = False) -> SimpleNamespace:
        """Return an object with the ``connect`` of a ``DuckLakeCatalog``."""
        return SimpleNamespace(connect=functools.partial(self._connect, f"{route}_{catalog}", writer=writer))

    def _connect(self, db: str, *, writer: bool) -> duckdb.DuckDBPyConnection:
        lake = duckdb.connect()
        lake.execute("INSTALL ducklake; LOAD ducklake")
        mode = "" if writer else ", READ_ONLY"
        lake.execute(f"ATTACH 'ducklake:{self.root}/{db}.db' AS ducklake (DATA_PATH '{self.root}/{db}'{mode})")
        return lake


class FakeVault:
    """Answers the rotation and the HMAC calls of OpenBao, with another digest for each key version."""

    def __init__(self) -> None:
        """Start with version 1 of the key."""
        self.version = 1
        self.rotates = True

    def client(self, _host: str) -> httpx.Client:
        """Return a client that asks this vault."""
        return httpx.Client(transport=httpx.MockTransport(self.answer), base_url="http://kluis/v1/")

    def answer(self, request: httpx.Request) -> httpx.Response:
        """Rotate the key, or return the digests."""
        token = request.headers.get("X-Vault-Token")
        if request.url.path == "/v1/transit/keys/hr-pseudoniem/rotate":
            if (request.method, token) != ("POST", "beheer"):
                return httpx.Response(403)
            self.version += 1
            return httpx.Response(200)
        body = json.loads(request.content)
        if token != "pipeline" or body["key_version"] > self.version:  # noqa: S105 - a made-up token
            return httpx.Response(403)
        key = b"k%d" % (body["key_version"] if self.rotates else 1)
        results = [
            {"hmac": f"vault:v{body['key_version']}:{base64.b64encode(digest).decode()}"}
            for digest in (hmac.digest(key, base64.b64decode(item["input"]), "sha256") for item in body["batch_input"])
        ]
        return httpx.Response(200, json={"data": {"batch_results": results}})


class LocalRun(SimpleNamespace):
    """A ``SplitLoader`` on local files, with its settings, its vault and the rows of each ODS."""

    root: Path
    loader: "loading.SplitLoader"
    vault: FakeVault
    ods: dict[str, Tables]
    builds: dict[str, tuple[dict[str, float], bool]]


def make_local_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalRun:
    """Replace the Postgres databases and OpenBao by local ones, and keep the lake real."""
    spike = loading.SpikeSettings(pg_password="x", kluis_token="beheer", pipeline_token="pipeline")  # noqa: S106 - made-up secrets
    catalogs, vault, projected = LocalCatalogs(tmp_path), FakeVault(), {}

    def postgres_tables(settings: SimpleNamespace) -> dict[str, SimpleNamespace]:
        if settings.db in projected:
            tables = projected[settings.db]
        else:
            with closing(duckdb.connect(tmp_path / f"{settings.db}.db", read_only=True)) as db:
                tables = {name: db.table(name).pl() for (name,) in db.execute("SHOW TABLES").fetchall()}
        return {name: SimpleNamespace(columns=rows.columns, rows=rows.rows()) for name, rows in tables.items()}

    def local_storage(route: str, catalog: str) -> storage.Storage:
        return storage.storage(route, catalog)._replace(data_path=tmp_path / f"{route}_{catalog}")

    monkeypatch.setattr(loading, "connect", lambda settings: SimpleNamespace(db=settings.db, close=lambda: None))
    monkeypatch.setattr(loading, "project_rows", lambda conn, rows: projected.update({conn.db: rows}))
    for module in (loading, split_checks):
        monkeypatch.setattr(module, "postgres_tables", postgres_tables)
        monkeypatch.setattr(module, "storage", local_storage)
        monkeypatch.setattr(module, "vault_client", vault.client)
    loader = loading.SplitLoader(spike, catalogs)
    return LocalRun(root=tmp_path, loader=loader, spike=spike, catalogs=catalogs, vault=vault, ods=projected, builds={})


@pytest.fixture
def local_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalRun:
    return make_local_run(tmp_path, monkeypatch)


def load_local(run: LocalRun, route: str) -> None:
    """Fill bronze and build silver. The batch route skips dlt."""
    if route == "cdc":
        run.loader.load_cdc()
    else:
        with closing(run.catalogs.catalog(route, "werk", writer=True).connect()) as lake:
            write_tables(lake, "bronze", bronze(*cdc_route.split_sources()))
    run.loader.build_silver(route)


def test_build_judges_the_stored_platinum(local_run: LocalRun, monkeypatch: pytest.MonkeyPatch) -> None:
    load_local(local_run, "batch")
    build = loading.build_platinum
    monkeypatch.setattr(loading, "build_platinum", lambda *args: build(*args).with_columns(pl.col("total_fte") + 1))
    assert local_run.loader.build("batch", fake_hmac)[1] is False


def test_broken_split_keeps_the_ods(local_run: LocalRun, monkeypatch: pytest.MonkeyPatch) -> None:
    """A row without a counterpart stops the build before the ODS of the split changes."""
    load_local(local_run, "batch")
    split_gold = loading.split_gold

    def lose_identities(gold: Tables, keys: Tables) -> split.SplitGold:
        parts = split_gold(gold, keys)
        fewer = parts.identity["hr_employee_identity"].head(5)
        return parts._replace(identity=parts.identity | {"hr_employee_identity": fewer})

    monkeypatch.setattr(loading, "split_gold", lose_identities)
    with pytest.raises(split.SplitError):
        local_run.loader.build("batch", fake_hmac)
    assert set(local_run.ods) == {"batch_ods_direct"}


ROTATE_CHECKS = {
    "rotate-control", "rotate-new-keys", "rotate-ods-equal", "rotate-bronze-rows", "rotate-no-old-key",
    "rotate-platinum-equal",
}  # fmt: skip


def failed(caplog: pytest.LogCaptureFixture) -> set[str]:
    return {name for name, line in result_lines(caplog).items() if line["outcome"] == "fails"}


def after_build(run: LocalRun, change: Callable[[], None]) -> None:
    """Make the next build of the loader end with ``change``."""
    build = run.loader.build

    def changed_build(route: str, hmac_batch: Callable) -> tuple[dict[str, float], bool]:
        found = build(route, hmac_batch)
        change()
        return found

    run.loader.build = changed_build


class FakeLoader:
    """The calls of ``SplitLoader`` that a rotation makes, in memory. Each build adds one file per table of gold."""

    def __init__(self, run: LocalRun) -> None:
        """Store the run, whose ODS and catalog database a build fills."""
        self.run = run
        self.bronze = pl.DataFrame({"employee_id": ["1"]})
        self.files: list[Path] = []
        self.stored: split.SplitGold | None = None

    def build(self, _route: str, hmac_batch: Callable[[list[str]], list[bytes]]) -> tuple[dict[str, float], bool]:
        """Split the gold of the batch route, and store it."""
        silver, gold = batch()
        self.stored = split.split_gold(gold, split.build_keys(silver, hmac_batch))
        self.run.ods |= {"batch_ods_split": split.join_ods(self.stored), "batch_gold": self.stored.gold}
        data = self.run.root / "batch_gold"
        data.mkdir(exist_ok=True)
        for name, rows in self.stored.gold.items():
            self.files.append(data / f"{name}-{len(self.files)}.parquet")
            rows.write_parquet(self.files[-1])
        return {}, True

    def parts(self, _route: str) -> split.SplitGold:
        """Return the parts of the last build."""
        return self.stored

    def layer(self, _route: str, catalog: str, schema: str) -> Tables:
        """Return bronze, or the tables of gold."""
        if catalog == "werk":
            return {"hr_employee": self.bronze}
        return self.stored.gold if schema == "gold" else {}

    def ods_tables(self, route: str, kind: str) -> Tables:
        """Return the ODS of the last build."""
        return self.run.ods[f"{route}_ods_{kind}"]

    def expire(self, _route: str) -> None:
        """Remove the files of the earlier builds."""
        for path in self.files[: -len(self.stored.gold)]:
            path.unlink(missing_ok=True)


@pytest.fixture
def fake_run(local_run: LocalRun) -> LocalRun:
    """Build the batch route once with a fake loader."""
    local_run.loader = FakeLoader(local_run)
    local_run.loader.build("batch", loading.BaoHmac(local_run.vault.client("kluis"), "pipeline"))
    return local_run


def add_bronze_row(run: LocalRun) -> None:
    run.loader.bronze = pl.concat([run.loader.bronze, run.loader.bronze])


def change_ods(run: LocalRun) -> None:
    rows = run.ods["batch_ods_split"]
    run.ods["batch_ods_split"] = rows | {"hr_contract": rows["hr_contract"].with_columns(pl.col("fte") + 1)}


def break_nothing(_run: LocalRun) -> None:
    """Leave the rotation as it is."""


def keep_the_key(run: LocalRun) -> None:
    run.vault.rotates = False


def keep_snapshots(run: LocalRun) -> None:
    run.loader.expire = lambda _route: None


def differ_in_platinum(run: LocalRun) -> None:
    build = run.loader.build
    run.loader.build = lambda route, hmac_batch: (build(route, hmac_batch)[0], False)


def hide_the_catalog(run: LocalRun) -> None:
    """Read the catalog database of ``gold`` as an empty one."""
    run.ods["batch_gold"] = {}


def assert_rotation(run: LocalRun, caplog: pytest.LogCaptureFixture, failures: set[str]) -> None:
    """Rotate, and check that exactly the given checks fail."""
    with caplog.at_level(logging.INFO):
        assert loading.rotate(run.loader, run.spike) is not bool(failures)
    lines = result_lines(caplog)
    assert set(lines) == ROTATE_CHECKS
    assert failed(caplog) == failures
    # 200 employees and 212 contracts are valid in the source.
    assert lines["rotate-control"]["detail"]["old_keys"] == 412
    assert not re.search(r"(persnr|contract|verzuim)_[0-9a-f]", caplog.text)


@pytest.mark.parametrize(
    ("sabotage", "failures"),
    [
        (break_nothing, set()),
        (keep_snapshots, {"rotate-no-old-key"}),
        (lambda run: after_build(run, lambda: run.loader.expire("batch")), {"rotate-control"}),
    ],
    ids=["nothing", "no-expire", "early-expire"],
)
def test_rotation_on_real_files(
    local_run: LocalRun, caplog: pytest.LogCaptureFixture, sabotage: Callable[[LocalRun], None], failures: set[str]
) -> None:
    """Only DuckLake itself shows which files an old snapshot keeps."""
    load_local(local_run, "batch")
    local_run.loader.build("batch", loading.BaoHmac(local_run.vault.client("kluis"), "pipeline"))
    sabotage(local_run)
    assert_rotation(local_run, caplog, failures)


@pytest.mark.parametrize(
    ("sabotage", "failures"),
    [
        (keep_the_key, {"rotate-new-keys", "rotate-no-old-key"}),
        (lambda run: after_build(run, lambda: add_bronze_row(run)), {"rotate-bronze-rows"}),
        (lambda run: after_build(run, lambda: change_ods(run)), {"rotate-ods-equal"}),
        (differ_in_platinum, {"rotate-platinum-equal"}),
        (lambda run: after_build(run, lambda: hide_the_catalog(run)), {"rotate-no-old-key"}),
    ],
    ids=["same-key", "bronze", "ods", "platinum", "blind-search"],
)
def test_rotation_finds_each_fault(
    fake_run: LocalRun, caplog: pytest.LogCaptureFixture, sabotage: Callable[[LocalRun], None], failures: set[str]
) -> None:
    """Rotate with a fake loader, with one fault at a time. Every other check passes."""
    sabotage(fake_run)
    assert_rotation(fake_run, caplog, failures)


def test_rotation_of_nothing_fails(local_run: LocalRun, caplog: pytest.LogCaptureFixture) -> None:
    """Empty tables, no files and an empty catalog prove nothing."""
    empty = split.SplitGold(*({name: rows.clear() for name, rows in tables.items()} for tables in split_batch()))
    loader = SimpleNamespace(
        parts=lambda _route: empty,
        layer=lambda _route, _catalog, _schema: {},
        ods_tables=lambda _route, _kind: {},
        build=lambda _route, _hmac: ({}, True),
        expire=lambda _route: None,
    )
    local_run.ods["batch_gold"] = {}
    with caplog.at_level(logging.INFO):
        assert loading.rotate(loader, local_run.spike) is False
    assert failed(caplog) == ROTATE_CHECKS - {"rotate-platinum-equal"}


def test_refused_rotation_stops(fake_run: LocalRun) -> None:
    """Without the rotation there is no key version 2 to build with."""
    refused = fake_run.spike.model_copy(update={"kluis_token": fake_run.spike.pipeline_token})
    built = len(fake_run.loader.files)
    with pytest.raises(loading.VaultError, match="403"):
        loading.rotate(fake_run.loader, refused)
    assert len(fake_run.loader.files) == built


SECRETS = source.secret_values(*cdc_route.split_sources())


@pytest.mark.parametrize("catalog", ["gold", "identity", "sensitive"])
@pytest.mark.parametrize("route", [batch, cdc])
def test_each_part_holds_only_its_kinds(route, catalog: str) -> None:
    silver, gold = route()
    tables = getattr(split.split_gold(gold, split.build_keys(silver, fake_hmac)), catalog)
    text = "\n".join(map(scan.frame_text, tables.values()))
    passed, detail = split_checks.judge_kinds(text, SECRETS, split_checks.EXPECTED[catalog])
    assert passed, detail


@pytest.mark.parametrize(
    ("text", "expected", "passed"),
    [("", set(), False), ("schoon", set(), True), ("persnr", set(), False), ("persnr", {"persnr"}, True),
     ("persnr", {"persnr", "bsn"}, False), ("schoon", {"persnr"}, False), ("persnr", {"salaris"}, False)],
)  # fmt: skip
def test_kinds_are_judged_both_ways(text: str, expected: set[str], *, passed: bool) -> None:
    text = text.replace("persnr", min(SECRETS.employee_ids))
    assert split_checks.judge_kinds(text, SECRETS, frozenset(expected))[0] is passed


def test_a_blind_scan_proves_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(split_checks, "find_kinds", lambda _text, _secrets: {})
    assert split_checks.judge_kinds("schoon", SECRETS, frozenset())[0] is False


def test_absence_dates_are_a_kind() -> None:
    start, end = next(dates for dates in SECRETS.absences.values() if dates[1] is not None and dates[1] != dates[0])
    assert split_checks.find_kinds(f"a {start} b {end}T00:00:00", SECRETS) == {"verzuimdatum": 2}
    assert split_checks.find_kinds(str(REFERENCE_DATE), SECRETS) == {}


def test_only_unique_profiles_link() -> None:
    gold = pl.DataFrame({"unit": ["a", "a", "b", "c"]})
    ods = pl.DataFrame({"unit": ["a", "b", "c", "c"]})
    assert split_checks.linkable_share(gold, ods) == 0.25


def test_empty_profile_values_link() -> None:
    rows = pl.DataFrame({"unit": ["a", "a", "b"], "fte": [None, 1.0, 1.0]})
    assert split_checks.linkable_share(rows, rows.reverse()) == 1.0


def test_profiles_hold_only_active_persons() -> None:
    """The fte counts active contracts only, and the history counts every current contract."""
    start = date(2020, 1, 1)
    employees = pl.DataFrame(
        {"person": ["p", "q"], "employment_status": ["A", "U"], "primary_org_unit_id": ["X", "Y"],
         "first_start_date": [start, start]}
    )  # fmt: skip
    contracts = pl.DataFrame(
        {"person": ["p", "p", "q"], "fte": [0.5, 0.25, 1.0], "start_date": [start] * 3,
         "end_date": [None, date(2021, 1, 1), None], "day": [date(2022, 2, 2), date(2021, 1, 1), start],
         "moment": [datetime(2022, 2, 2, 1, tzinfo=UTC), datetime(2021, 1, 1, 1, tzinfo=UTC),
                    datetime(2020, 1, 1, tzinfo=UTC)]}
    )  # fmt: skip
    found = {name: rows.rows() for name, rows in split_checks.profiles(employees, contracts).items()}
    assert found == {
        "unit-fte-start": [("X", 0.5, start)],
        "with-dates": [("X", 0.5, start, "2021-01-01,2022-02-02")],
        "with-moments": [("X", 0.5, start, "1609462800000000,1643763600000000")],
    }


def test_no_active_person_gives_no_share() -> None:
    """Without anyone to link, the share says nothing."""
    parts = split_batch()
    gold = parts.gold | {"hr_employee": parts.gold["hr_employee"].with_columns(employment_status=pl.lit("U"))}
    ods = chain.ods_rows(batch()[1])
    stored = ods | {"hr_employee": ods["hr_employee"].with_columns(employment_status=pl.lit("U"))}
    loader = SimpleNamespace(parts=lambda _route: parts._replace(gold=gold), ods_tables=lambda _route, _kind: stored)
    assert split_checks._measure_shares(loader, "batch") == (False, {"persons": [0]})


@pytest.mark.parametrize(
    ("change", "passed"),
    [(lambda ids: ids, True), (lambda _ids: ["100001"], False), (lambda _ids: [" 100001 "], False),
     (lambda _ids: [], False), (lambda _ids: [" ", None], False)],
    ids=["rejected", "leak", "leak-with-spaces", "none", "blank"],
)  # fmt: skip
def test_rejected_ids_stay_out(change: Callable[[list[str]], list[str | None]], *, passed: bool) -> None:
    """The contract of the deleted person is in the quarantine and in gold, and does not count."""
    quarantine = chain.build_quarantine(cdc()[0], "run")
    persons = quarantine["hr_person"]
    ids = pl.DataFrame(
        {"employee_id": change(persons["employee_id"].to_list())}, schema={"employee_id": pl.String}
    ).with_columns(pl.lit("bsn_missing").alias("rejection_rule"))
    found = split_checks.judge_rejected(quarantine | {"hr_person": ids}, split_route(cdc).identity)
    assert found[0] is passed
    assert found[1]["hr_employment"] == {"rejected": 3, "in_identity": 0}


def add_a_rejected_contract(parts: split.SplitGold) -> split.SplitGold:
    """Add a closed row of a contract that has no identity to ``gold`` and ``sensitive``."""
    key = pl.lit(f"contract_{'0' * 32}").alias("contract_key")
    extra = {
        name: pl.concat([rows, rows.head(1).with_columns(key, is_current=pl.lit(value=False))])
        for name, rows in (parts.gold | parts.sensitive).items()
        if name in ("hr_contract", "hr_contract_salary")
    }
    return parts._replace(
        gold=parts.gold | {"hr_contract": extra["hr_contract"]},
        sensitive=parts.sensitive | {"hr_contract_salary": extra["hr_contract_salary"]},
    )


def drop_the_closed_rows(parts: split.SplitGold) -> split.SplitGold:
    kept = {
        name: rows if name in ("hr_employee", "hr_organisation") else rows.filter("is_current")
        for name, rows in (parts.gold | parts.sensitive).items()
    }
    return parts._replace(
        gold={name: kept[name] for name in parts.gold}, sensitive={name: kept[name] for name in parts.sensitive}
    )


def repeat_a_version(parts: split.SplitGold) -> split.SplitGold:
    rows = parts.gold["hr_employee"]
    return parts._replace(gold=parts.gold | {"hr_employee": pl.concat([rows, rows.head(1)])})


def move_a_version(parts: split.SplitGold) -> split.SplitGold:
    """Give one absence another start of its validity, as in a part of another run."""
    rows = with_value(parts.sensitive, "hr_absence", pl.int_range(pl.len()) == 0, valid_from=pl.lit(date(2000, 1, 1)))
    return parts._replace(sensitive=rows)


def close_a_version(parts: split.SplitGold) -> split.SplitGold:
    """Mark one current contract as closed, with the same dates."""
    first = pl.col("contract_key") == parts.gold["hr_contract"].filter("is_current")["contract_key"][0]
    return parts._replace(gold=with_value(parts.gold, "hr_contract", first, is_current=pl.lit(value=False)))


def read_in_another_zone(parts: split.SplitGold) -> split.SplitGold:
    """Give the moments of ``identity`` in a zone where most of them fall on the next day."""
    moved = pl.col("valid_from", "valid_to").dt.convert_time_zone("Pacific/Kiritimati")
    return parts._replace(identity={name: rows.with_columns(moved) for name, rows in parts.identity.items()})


def empty_the_absences(parts: split.SplitGold) -> split.SplitGold:
    """Empty both sides, so that there is nothing to compare."""
    return parts._replace(
        identity=parts.identity | {"hr_absence_identity": parts.identity["hr_absence_identity"].clear()},
        sensitive=parts.sensitive | {"hr_absence": parts.sensitive["hr_absence"].clear()},
    )


@pytest.mark.parametrize(
    ("change", "differing"),
    [
        (lambda parts: parts, {}),
        (add_a_rejected_contract, {"gold.hr_contract": 1, "sensitive.hr_contract_salary": 1}),
        (repeat_a_version, {"gold.hr_employee": 1}),
        (move_a_version, {"sensitive.hr_absence": 2}),
        (close_a_version, {"gold.hr_contract": 2}),
        (read_in_another_zone, {}),
    ],
    ids=["nothing", "rejected-contract", "repeated", "other-day", "closed", "other-zone"],
)
@both_routes
def test_versions_equal_the_identity(
    route: Route, change: Callable[[split.SplitGold], split.SplitGold], differing: dict[str, int]
) -> None:
    passed, detail = split_checks.judge_versions(change(split_route(route)))
    assert passed is not bool(differing)
    assert {table: counts["differing"] for table, counts in detail.items() if counts["differing"]} == differing
    assert not re.search(r"(persnr|contract|verzuim)_[0-9a-f]", str(detail))


@both_routes
def test_lost_closed_rows_fail(route: Route) -> None:
    """The current rows are complete, so the ODS and every search still pass."""
    parts = split_route(route)
    closed = parts.identity["hr_contract_identity"].filter(~pl.col("is_current")).height
    passed, detail = split_checks.judge_versions(drop_the_closed_rows(parts))
    assert passed is False
    assert closed > 0
    assert detail["gold.hr_contract"]["differing"] == detail["sensitive.hr_contract_salary"]["differing"] == closed


def test_versions_need_rows() -> None:
    passed, detail = split_checks.judge_versions(empty_the_absences(split_batch()))
    assert passed is False
    assert detail["sensitive.hr_absence"] == {"rows": 0, "differing": 0}


@pytest.mark.parametrize(
    ("rows", "passed"),
    [([f"k{number}" for number in range(100, 200)], True), ([f"k{number}" for number in range(200, 100, -1)], False),
     (["k1"], False), (None, False)],
    ids=["sorted", "reversed", "without-a-file", "without-a-table"],
)  # fmt: skip
def test_order_is_read_from_the_files(tmp_path: Path, rows: list[str] | None, *, passed: bool) -> None:
    catalogs = LocalCatalogs(tmp_path)
    good = pl.DataFrame({"key": [f"k{number}" for number in range(100, 200)]})
    for catalog in ("gold", "identity", "sensitive"):
        with closing(catalogs.catalog("batch", catalog, writer=True).connect()) as lake:
            if catalog != "identity":
                write_tables(lake, catalog, {"hr_employee": good})
            elif rows is not None:
                write_tables(lake, catalog, {"hr_employee": pl.DataFrame({"key": rows})})
    assert split_checks.judge_order(loading.SplitLoader(None, catalogs), "batch")[0] is passed


class LocalOds:
    """Runs the queries of the data API on the rows of a local ODS."""

    def __init__(self, tables: Tables) -> None:
        """Store the rows."""
        self.tables = tables

    def frame(self, query: str, params: dict[str, object]) -> pl.DataFrame:
        """Return the rows of a query with ``psycopg2`` parameters."""
        with duckdb.connect() as db:
            for name, rows in self.tables.items():
                db.register(name, rows)
            found = db.execute(re.sub(r"%\((\w+)\)s", r"$\1", query), params)
            names = [name for name, *_ in found.description]
            return pl.DataFrame(found.fetchall(), schema=names, orient="row", infer_schema_length=None)


@pytest.fixture(scope="module")
def built_run(tmp_path_factory: pytest.TempPathFactory) -> LocalRun:
    """Build both routes once. The tests may not change these files."""
    with pytest.MonkeyPatch.context() as patch:
        run = make_local_run(tmp_path_factory.mktemp("built"), patch)
        for route in ("batch", "cdc"):
            load_local(run, route)
            run.builds[route] = run.loader.build(route, loading.BaoHmac(run.vault.client("kluis"), "pipeline"))
    return run


@pytest.fixture
def check_run(built_run: LocalRun, monkeypatch: pytest.MonkeyPatch) -> LocalRun:
    run = make_local_run(built_run.root, monkeypatch)
    run.ods.update(built_run.ods)
    run.builds.update(built_run.builds)
    pool = SimpleNamespace(closeall=lambda: None)
    monkeypatch.setattr(
        split_checks, "open_pool", lambda settings: lambda: SimpleNamespace(**vars(pool), db=settings.db)
    )
    monkeypatch.setattr(split_checks, "OdsReader", lambda pool, _slots: LocalOds(run.ods[pool().db]))
    return run


@pytest.mark.parametrize("route", ["batch", "cdc"])
def test_build_fills_every_catalog(check_run: LocalRun, route: str) -> None:
    loader = check_run.loader
    times, equal = check_run.builds[route]
    assert tuple(times) == loading.STEPS
    assert equal is True
    parts = loader.parts(route)._asdict()
    assert {f"{part}.{name}": rows.columns for part, tables in parts.items() for name, rows in tables.items()} == OUTPUT
    assert set(loader.layer(route, "gold", "platinum")) == {"fte_per_ou"}
    assert loader.layer(route, "werk", "gold") == {}
    assert set(loader.layer(route, "werk", "quarantine")) == {
        "hr_person", "hr_organisation", "hr_employment", "hr_absence"
    }  # fmt: skip
    assert loader.layer(route, "werk", "silver")["hr_person_key"].columns == ["employee_id", "person_key"]
    direct, joined = (loader.ods_tables(route, kind) for kind in ("direct", "split"))
    assert all(rows.height for rows in direct.values())
    assert_same_ods(joined, direct)


def change_layer(run: LocalRun, place: tuple[str, str, str], change: Callable[[Tables], Tables]) -> None:
    """Let the loader return other tables for one schema."""
    layer = run.loader.layer
    run.loader.layer = lambda *asked: change(layer(*asked)) if asked == place else layer(*asked)


def add_to_gold(run: LocalRun, route: str, value: str) -> None:
    def change(tables: Tables) -> Tables:
        return tables | {"hr_employee": tables["hr_employee"].with_columns(pl.lit(value).alias("extra"))}

    change_layer(run, (route, "gold", "gold"), change)


def leak_in_an_old_file(run: LocalRun) -> None:
    pl.DataFrame({"reason": [min(SECRETS.reasons)]}).write_parquet(run.root / "batch_gold" / "leak.parquet")


def empty_a_gold_table(run: LocalRun) -> None:
    change_layer(run, ("cdc", "gold", "platinum"), lambda tables: {name: rows.clear() for name, rows in tables.items()})


def break_the_lake(run: LocalRun) -> None:
    def fail(_tables: Tables) -> Tables:
        raise duckdb.IOException(min(SECRETS.reasons))

    change_layer(run, ("batch", "gold", "gold"), fail)


def add_key_to_both_ods(run: LocalRun) -> None:
    for name in ("cdc_ods_direct", "cdc_ods_split"):
        rows = run.ods[name]
        run.ods[name] = rows | {"hr_contract": rows["hr_contract"].with_columns(pl.lit("k").alias("person_key"))}


def empty_both_ods(run: LocalRun) -> None:
    for name in ("cdc_ods_direct", "cdc_ods_split"):
        run.ods[name] = {table: rows.clear() for table, rows in run.ods[name].items()}


def change_a_key(run: LocalRun) -> None:
    def change(tables: Tables) -> Tables:
        first = pl.int_range(pl.len()) == 0
        return with_value(tables, "hr_employee", first, person_key=pl.lit(f"persnr_{'0' * 32}"))

    change_layer(run, ("cdc", "gold", "gold"), change)


def hold_wrong_values(run: LocalRun) -> None:
    """Break eight checks with values that may not be there."""
    add_to_gold(run, "batch", min(SECRETS.names))
    add_to_gold(run, "cdc", min(scan.person_ids(["100001"])))
    leak_in_an_old_file(run)
    change_ods(run)
    add_key_to_both_ods(run)
    change_a_key(run)


def hold_nothing(run: LocalRun) -> None:
    """Break the checks of places without content."""
    hide_the_catalog(run)
    empty_a_gold_table(run)
    empty_both_ods(run)


def break_the_services(run: LocalRun) -> None:
    """Break the lake for one schema, and cut the connection to OpenBao."""

    def answer(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(min(SECRETS.reasons))

    break_the_lake(run)
    run.vault.answer = answer


CHECKS = {
    f"{route}-{name}"
    for route in ("batch", "cdc")
    for name in (
        *(f"{catalog}-{place}" for catalog in ("werk", "gold", "identity", "sensitive")
          for place in ("tabellen", "bestanden", "catalogus")),
        "gold-personid", "ods", "api", "ods-equal", "order", "rejected", "versions", "linkable-share",
    )
} | {"same-keys", "hmac-finds-everyone", "hmac-needs-token"}  # fmt: skip


@pytest.mark.parametrize(
    ("sabotage", "failures"),
    [
        (break_nothing, set()),
        (hold_wrong_values, {"batch-gold-tabellen", "batch-gold-bestanden", "cdc-gold-personid", "batch-ods-equal",
                             "cdc-ods-equal", "cdc-versions", "same-keys", "hmac-finds-everyone"}),
        (hold_nothing, {"batch-gold-catalogus", "batch-gold-personid", "cdc-gold-tabellen", "cdc-gold-personid",
                        "cdc-ods", "cdc-api", "cdc-ods-equal", "cdc-linkable-share"}),
        (break_the_services, {"batch-gold-tabellen", "batch-gold-personid", "batch-versions", "batch-linkable-share",
                              "same-keys", "hmac-finds-everyone", "hmac-needs-token"}),
    ],
    ids=["nothing", "wrong-values", "no-content", "broken-services"],
)  # fmt: skip
def test_check_finds_the_faults(
    check_run: LocalRun, caplog: pytest.LogCaptureFixture, sabotage: Callable[[LocalRun], None], failures: set[str]
) -> None:
    """Check two real builds on local files. A group of faults breaks exactly its own checks."""
    sabotage(check_run)
    try:
        with caplog.at_level(logging.INFO):
            assert split_checks.check_split(check_run.spike, check_run.loader) is not bool(failures)
    finally:
        (check_run.root / "batch_gold" / "leak.parquet").unlink(missing_ok=True)
    lines = result_lines(caplog)
    assert set(lines) == CHECKS
    assert failed(caplog) == failures
    assert split_checks.find_kinds(caplog.text, SECRETS) == {}
    assert not re.search(r"(persnr|contract|verzuim)_[0-9a-f]", caplog.text)
    if not failures:
        assert lines["batch-linkable-share"]["outcome"] == "measured"
        assert lines["batch-linkable-share"]["detail"]["persons"] == 186
        assert lines["cdc-linkable-share"]["detail"]["persons"] == 185


@pytest.mark.parametrize(
    ("statuses", "passed"),
    [((400, 403, 200), True), ((403, 403, 200), True), ((200, 403, 200), False), ((403, 200, 200), False),
     ((400, 400, 400), False), ((503, 503, 200), False)],
)  # fmt: skip
def test_only_a_refusal_proves_the_token(statuses: tuple[int, int, int], *, passed: bool) -> None:
    """A path that refuses the real token too proves nothing."""
    without, invented, real = statuses

    def answer(request: httpx.Request) -> httpx.Response:
        token = request.headers.get("X-Vault-Token")
        return httpx.Response(without if token is None else real if token == "pipeline" else invented)  # noqa: S105 - a made-up token

    http = httpx.Client(transport=httpx.MockTransport(answer), base_url="http://kluis/v1/")
    assert split_checks.judge_token(http, "pipeline")[0] is passed


REFUSED = [f"{r}_{c}" for r in ("batch", "cdc") for c in ("werk", "identity", "sensitive", "ods_direct", "ods_split")]
GOOD = dict.fromkeys(REFUSED, "denied") | {"batch_gold": "open", "cdc_gold": "open", "postgres": "denied"}


@pytest.mark.parametrize(
    ("change", "passed"),
    [({}, True), ({"postgres": "open"}, False), ({"batch_identity": "error"}, False),
     ({"batch_gold": "error"}, False), ({"batch_gold": "denied"}, False)],
)  # fmt: skip
def test_only_a_refusal_proves_the_rights(change: dict[str, str], *, passed: bool) -> None:
    assert analyst.judge_databases(GOOD | change)[0] is passed


def test_unlisted_database_fails() -> None:
    outcomes = {name: outcome for name, outcome in GOOD.items() if name != "cdc_identity"}
    assert analyst.judge_databases(outcomes)[0] is False


def test_guessing_finds_only_weak_keys() -> None:
    numbers = [str(number) for number in range(100_000, 100_300)]
    strong = split.build_keys(batch()[0], fake_hmac)["hr_person_key"]["person_key"].to_list()
    weak = [f"persnr_{key}" for key in analyst.weak_keys(["100042"])]
    assert len(set(weak)) == 7
    assert analyst.guess_keys(strong, numbers) == 0
    assert analyst.guess_keys([*strong, *weak], numbers) == 7


def test_weak_keys_are_the_known_hashes() -> None:
    """The first values are the uuid5 of the demo and the MD5 of the number, from another tool."""
    keys = list(analyst.weak_keys(["100042"]))
    assert keys[0] == str(uuid.uuid5(uuid.UUID("bf338ab9-5755-4c18-8d87-fc716194b69b"), "100042")).replace("-", "")
    assert hashlib.md5(b"100042").hexdigest() in keys  # noqa: S324 - the weak hash is the subject
    assert hashlib.sha256(b"persnr:100042").hexdigest()[:32] in keys


def test_split_log_scan_reads_every_file(tmp_path: Path) -> None:
    audit = tmp_path / "audit.log"
    audit.write_text("schoon")
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "split.log").write_text("schoon")
    assert split_checks.scan_split_logs(logs, audit, SECRETS) is True
    (logs / "analist.log").write_text(min(SECRETS.reasons))
    assert split_checks.scan_split_logs(logs, audit, SECRETS) is False


@pytest.mark.parametrize("fault", ["no-logs", "empty-log", "no-audit", "date-in-audit", "same-name"])
def test_split_log_scan_needs_every_log(tmp_path: Path, fault: str) -> None:
    """An absence date is a source value too, and no log hides another log of the same name."""
    day = str(next(iter(SECRETS.absences.values()))[0])
    logs, audit = tmp_path / "logs", tmp_path / "audit.log"
    logs.mkdir()
    if fault != "no-logs":
        (logs / "split.log").write_text("" if fault == "empty-log" else "schoon")
    if fault == "same-name":
        (logs / "audit.log").write_text(day)
    if fault != "no-audit":
        audit.write_text(day if fault == "date-in-audit" else "schoon")
    assert split_checks.scan_split_logs(logs, audit, SECRETS) is False


@pytest.fixture
def closed_dir(tmp_path: Path) -> Iterator[Path]:
    """Yield a directory that nobody may read, with a source value in a file and a readable file next to it."""
    if os.geteuid() == 0:
        pytest.skip("root can read every directory")
    closed = tmp_path / "places" / "closed"
    closed.mkdir(parents=True)
    (tmp_path / "places" / "split.log").write_text("schoon")
    (closed / "leak.log").write_text(min(SECRETS.reasons))
    closed.chmod(0)
    yield closed
    closed.chmod(0o700)


def test_unreadable_log_directory_fails(closed_dir: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The audit log is still searched, and the error becomes a line."""
    audit = tmp_path / "audit.log"
    audit.write_text("schoon")
    with caplog.at_level(logging.INFO):
        assert split_checks.scan_split_logs(closed_dir.parent, audit, SECRETS) is False
    lines = result_lines(caplog)
    assert lines["log-files"]["detail"] == {"error": "PermissionError"}
    assert failed(caplog) == {"log-files"}
    assert "openbao-audit.log" in lines


def test_rotation_needs_every_directory(closed_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A directory that cannot be read can hold an old key, although every other file is clean."""
    found = storage.storage("batch", "gold")._replace(data_path=closed_dir.parent)
    monkeypatch.setattr(loading, "storage", lambda _route, _catalog: found)
    assert loading._gold_files() == ""
    closed_dir.chmod(0o700)
    assert "schoon" in loading._gold_files()


def test_unreadable_data_directory_fails(
    closed_dir: Path, check_run: LocalRun, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    found = storage.storage("batch", "gold")._replace(data_path=closed_dir.parent)
    monkeypatch.setattr(split_checks, "storage", lambda _route, _catalog: found)
    text = split_checks._read_catalog(check_run.spike, check_run.loader, "batch", "gold")["bestanden"]
    assert split_checks.judge_kinds(text, SECRETS, frozenset())[0] is False
    assert "Cannot read batch-gold-bestanden: PermissionError" in caplog.text


def test_analyst_needs_every_gold_directory(
    closed_dir: Path, analyst_world: "AnalystWorld", monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    (closed_dir.parent / "rows.parquet").touch()
    local_storage = analyst.storage

    def closed_storage(route: str, catalog: str) -> storage.Storage:
        found = local_storage(route, catalog)
        return found._replace(data_path=closed_dir.parent) if catalog == "gold" else found

    monkeypatch.setattr(analyst, "storage", closed_storage)
    with caplog.at_level(logging.INFO):
        assert analyst.run_analyst(analyst_world.settings) is False
    assert failed(caplog) == {"analyst-files"}


class AnalystWorld(SimpleNamespace):
    """What the analyst meets: its settings, the error per role and database, the open hosts and the paths."""

    errors: dict[tuple[str, str], str]
    hosts: set[str]


@pytest.fixture
def analyst_world(built_run: LocalRun, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AnalystWorld:
    """Let the roles of gold open only their own database, and let only ``lake-db`` answer."""
    names = list(GOOD)
    readers = ("batch_gold_reader", "cdc_gold_reader")
    errors = {
        (user, db): f'FATAL:  permission denied for database "{db}"'
        for user in readers
        for db in names
        if user != f"{db}_reader"
    }
    world = AnalystWorld(errors=errors, hosts={"lake-db"}, tmp_path=tmp_path)
    catalogs = LocalCatalogs(built_run.root)
    world.settings = SimpleNamespace(
        analyst_password=SimpleNamespace(get_secret_value=lambda: "x"),
        gold=lambda route: catalogs.catalog(route, "gold"),
    )

    def connect(settings: SimpleNamespace) -> SimpleNamespace:
        if (settings.user, settings.db) in world.errors:
            raise psycopg2.OperationalError(world.errors[settings.user, settings.db])
        return SimpleNamespace(close=lambda: None)

    def dial(address: tuple[str, int], timeout: float) -> SimpleNamespace:
        if address[0] not in world.hosts:
            message = "no such host"
            raise OSError(message)
        return SimpleNamespace(close=lambda: None)

    def local_storage(route: str, catalog: str) -> storage.Storage:
        found = storage.storage(route, catalog)
        path = built_run.root / f"{route}_gold" if catalog == "gold" else tmp_path / route / catalog
        return found._replace(data_path=path)

    monkeypatch.setattr(analyst, "connect", connect)
    monkeypatch.setattr(analyst, "list_databases", lambda _settings: names)
    monkeypatch.setattr(analyst, "storage", local_storage)
    monkeypatch.setattr(analyst.socket, "create_connection", dial)
    monkeypatch.setattr(analyst, "NUMBERS", range(100_000, 100_300))
    # The machine of the test can have these directories.
    closed = tuple(tmp_path / path.relative_to("/") for path in analyst._CLOSED_DIRS)
    monkeypatch.setattr(analyst, "_CLOSED_DIRS", closed)
    for name in ("venv", "uv", "extensions"):
        (tmp_path / "cache" / name).mkdir(parents=True)
    monkeypatch.setattr(analyst, "_CACHE", tmp_path / "cache")
    return world


def lose_one_connection(world: AnalystWorld) -> None:
    """One role gets no answer on a database, and the other role is refused."""
    world.errors["batch_gold_reader", "postgres"] = "could not translate host name"


def open_another_database(world: AnalystWorld) -> None:
    del world.errors["cdc_gold_reader", "batch_identity"]


def weaken_a_key(world: AnalystWorld) -> None:
    """Return the MD5 of the control number as a key of gold, so that only the first count shows it."""
    weak = f"persnr_{hashlib.md5(b'100042').hexdigest()}"  # noqa: S324 - the weak hash is the subject
    rows = pl.DataFrame({"person_key": [weak]})
    replace_gold(world, rows)


def change_the_key_format(world: AnalystWorld) -> None:
    replace_gold(world, pl.DataFrame({"person_key": ["A" * 32]}))


def empty_the_gold(world: AnalystWorld) -> None:
    replace_gold(world, pl.DataFrame({"person_key": []}, schema={"person_key": pl.String}))


def replace_gold(world: AnalystWorld, rows: pl.DataFrame) -> None:
    catalogs = LocalCatalogs(world.tmp_path)
    for route in ("batch", "cdc"):
        with closing(catalogs.catalog(route, "gold", writer=True).connect()) as lake:
            write_tables(lake, "gold", {"hr_employee": rows})
            write_tables(lake, "platinum", {"fte_per_ou": pl.DataFrame({"org_unit_id": ["X"]})})
    world.settings.gold = lambda route: catalogs.catalog(route, "gold")


@pytest.mark.parametrize(
    ("sabotage", "failures"),
    [
        (lambda _world: None, set()),
        (open_another_database, {"analyst-databases"}),
        (lose_one_connection, {"analyst-databases"}),
        (lambda world: (world.tmp_path / "cdc" / "werk").mkdir(parents=True), {"analyst-files"}),
        (lambda world: (world.tmp_path / "lake").mkdir(), {"analyst-files"}),
        (lambda world: (world.tmp_path / "work").mkdir(), {"analyst-files"}),
        (lambda world: (world.tmp_path / "cache" / ".dlt").mkdir(), {"analyst-files"}),
        (lambda world: shutil.rmtree(world.tmp_path / "cache"), {"analyst-files"}),
        (lambda world: world.hosts.add("kluis"), {"analyst-network"}),
        (lambda world: world.hosts.clear(), {"analyst-network"}),
        (weaken_a_key, {"analyst-guess"}),
        (change_the_key_format, {"analyst-guess"}),
        (empty_the_gold, {"analyst-gold", "analyst-guess"}),
    ],
    ids=["nothing", "open-database", "no-connection", "other-files", "lake", "work", "cache-entry", "no-cache", "vault",
         "no-network", "weak-key", "key-format", "empty-gold"],
)  # fmt: skip
def test_analyst_finds_each_fault(
    analyst_world: AnalystWorld,
    caplog: pytest.LogCaptureFixture,
    sabotage: Callable[[AnalystWorld], None],
    failures: set[str],
) -> None:
    sabotage(analyst_world)
    with caplog.at_level(logging.INFO):
        assert analyst.run_analyst(analyst_world.settings) is not bool(failures)
    assert set(result_lines(caplog)) == {
        "analyst-databases", "analyst-gold", "analyst-files", "analyst-network", "analyst-guess"
    }  # fmt: skip
    assert failed(caplog) == failures
    assert split_checks.find_kinds(caplog.text, SECRETS) == {}


def test_analyst_loads_without_other_secrets() -> None:
    """The module imports in a process that has only the password of the analyst."""
    paths = [REPO_ROOT / "src", REPO_ROOT / "projects" / "hr" / "src", RUNNER]
    env = {"PYTHONPATH": ":".join(map(str, paths)), "SPLIT_SPIKE_ANALYST_PASSWORD": "x", "HOME": "/nonexistent"}
    code = "import ps_split_analyst as a; print(a.AnalystSettings().analyst_password.get_secret_value())"
    found = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=False)  # noqa: S603 - our own code
    assert (found.returncode, found.stdout) == (0, "x\n"), found.stderr


@pytest.mark.parametrize(
    ("down", "passed"), [(None, True), ("kluis", False), ("klantkluis", False), ("hr-source", False)]
)
def test_runner_reaches_the_closed_hosts(monkeypatch: pytest.MonkeyPatch, down: str | None, *, passed: bool) -> None:
    """The control of ``analyst-network``: a service that is down proves nothing about the network."""

    def dial(address: tuple[str, int], timeout: float) -> SimpleNamespace:
        if address[0] == down or address not in {("kluis", 8200), ("klantkluis", 8200), ("hr-source", 5432)}:
            raise ConnectionRefusedError
        return SimpleNamespace(close=lambda: None)

    monkeypatch.setattr(analyst.socket, "create_connection", dial)
    outcomes = {"kluis": "open", "klantkluis": "open", "hr-source": "open"}
    expected = outcomes | ({down: "ConnectionRefusedError"} if down else {})
    assert analyst.judge_reachable() == (passed, expected)


@pytest.fixture
def split_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set only made-up secrets."""
    for name in [name for name in os.environ if name.startswith(("OPENBAO_SPIKE_", "SPLIT_SPIKE_"))]:
        monkeypatch.delenv(name)
    for name in ("OPENBAO_SPIKE_PG_PASSWORD", "OPENBAO_SPIKE_PIPELINE_TOKEN"):
        monkeypatch.setenv(name, "test")
    for role in ("WRITER", "READER", "ANALYST"):
        monkeypatch.setenv(f"SPLIT_SPIKE_{role}_PASSWORD", "test")


@pytest.fixture
def phase_calls(split_secrets: None, monkeypatch: pytest.MonkeyPatch) -> list[tuple]:
    """Replace the work of the phases, and return the calls that they make."""
    calls: list[tuple] = []
    loader = SimpleNamespace(
        load_batch=lambda: calls.append(("load_batch",)),
        load_cdc=lambda: calls.append(("load_cdc",)),
        build_silver=lambda route: calls.append(("build_silver", route)),
    )

    def measure_builds(used: SimpleNamespace, route: str, hmac_batch: object) -> bool:
        calls.append(("measure_builds", used is loader, route, type(hmac_batch).__name__))
        return route == "batch"

    monkeypatch.setattr(entry, "SplitLoader", lambda _spike, _split: loader)
    monkeypatch.setattr(entry, "measure_builds", measure_builds)
    monkeypatch.setattr(entry, "prepare_storage", lambda _spike, _split: calls.append(("prepare_storage",)))
    monkeypatch.setattr(entry, "rotate", lambda used, _spike: calls.append(("rotate", used is loader)))
    monkeypatch.setattr(entry.psycopg2, "connect", lambda _dsn: SimpleNamespace(close=lambda: None))
    for name in ("load_source", "apply_changes"):
        monkeypatch.setattr(
            entry,
            name,
            lambda _conn, rows, name=name: calls.append(
                (name, rows.employees.height, rows.absences["startdatum"].min().year)
            ),
        )
    return calls


@pytest.mark.parametrize(
    ("argv", "code", "call"),
    [
        (["prepare"], 0, ("prepare_storage",)),
        (["bronze", "batch"], 0, ("load_batch",)),
        (["bronze", "cdc"], 0, ("load_cdc",)),
        (["silver", "cdc"], 0, ("build_silver", "cdc")),
        (["build", "batch"], 0, ("measure_builds", True, "batch", "BaoHmac")),
        (["build", "cdc"], 1, ("measure_builds", True, "cdc", "BaoHmac")),
        (["rotate"], 1, ("rotate", True)),
    ],
    ids=["prepare", "bronze-batch", "bronze-cdc", "silver", "build-batch", "build-cdc", "rotate"],
)
def test_phase_does_its_work(phase_calls: list[tuple], argv: list[str], code: int, call: tuple) -> None:
    """The exit code follows the outcome of the phase."""
    assert entry.main(argv) == code
    assert phase_calls == [call]


@pytest.mark.parametrize(
    ("phase", "function", "employees"), [("source", "load_source", 201), ("change", "apply_changes", 1)]
)
def test_source_has_the_shifted_dates(phase_calls: list[tuple], phase: str, function: str, employees: int) -> None:
    """The absences start 5200 weeks later, so that their dates occur nowhere else."""
    assert entry.main([phase]) == 0
    ((called, rows, first_year),) = phase_calls
    assert (called, rows) == (function, employees)
    assert first_year > 2100


@pytest.mark.parametrize("argv", [["build"], ["build", "all"], ["check", "batch"], ["unknown"]], ids=" ".join)
def test_unknown_phase_or_target_stops(phase_calls: list[tuple], argv: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        entry.main(argv)
    assert stopped.value.code == 2
    assert phase_calls == []


@pytest.mark.usefixtures("split_secrets")
@pytest.mark.parametrize("name", sorted(entry.PHASES.keys() - {"analist"}))
def test_other_phases_need_every_secret(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the password of the writers, no phase starts its work."""
    phase = entry.PHASES[name]
    monkeypatch.delenv("SPLIT_SPIKE_WRITER_PASSWORD")
    with pytest.raises(ValidationError):
        phase.run(phase.targets[0])


def test_analyst_phase_needs_no_other_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [name for name in os.environ if name.startswith(("OPENBAO_SPIKE_", "SPLIT_SPIKE_"))]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("SPLIT_SPIKE_ANALYST_PASSWORD", "test")
    monkeypatch.setattr(entry, "run_analyst", lambda _settings: True)
    assert entry.main(["analist"]) == 0


@pytest.mark.parametrize(
    "error", [psycopg2.DataError, duckdb.ConversionException, RuntimeError, ValueError, pl.exceptions.PanicException]
)
def test_error_hides_its_message(
    phase_calls: list[tuple],
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    error: type[BaseException],
) -> None:
    """The message, and that of the cause, can hold a row value. The type and the place cannot."""

    def stop(_spike: object, _split: object) -> None:
        message, cause = "row of Zorvik", ValueError("bsn 12345678")
        raise error(message) from cause

    monkeypatch.setattr(entry, "prepare_storage", stop)
    assert entry.main(["prepare"]) == 1
    shown = caplog.text + "".join(capfd.readouterr())
    assert re.search(rf"prepare: {error.__name__} at split\.py:\d+", shown)
    assert "Zorvik" not in shown
    assert "12345678" not in shown
    assert phase_calls == []


def test_split_error_shows_its_message(
    phase_calls: list[tuple], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The message names the table, the column and the count. The cause stays hidden."""

    def stop(_spike: object, _split: object) -> None:
        message = "hr_contract.contract_id: no key for 3 value(s)"
        raise split.SplitError(message) from ValueError("bsn 12345678")

    monkeypatch.setattr(entry, "prepare_storage", stop)
    assert entry.main(["prepare"]) == 1
    assert re.search(
        r"prepare: SplitError at split\.py:\d+: hr_contract\.contract_id: no key for 3 value\(s\)$", caplog.messages[-1]
    )
    assert "12345678" not in caplog.text
    assert phase_calls == []


@pytest.mark.usefixtures("phase_calls")
@pytest.mark.parametrize("error", [RuntimeError, split.SplitError])
def test_failing_handler_hides_the_cause(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], error: type[Exception]
) -> None:
    """A log handler with a closed stream prints a traceback, without the error of the phase."""

    def stop(_spike: object, _split: object) -> None:
        message = "no key"
        raise error(message) from ValueError("bsn 12345678")

    closed = io.StringIO()
    closed.close()
    handler = logging.StreamHandler(closed)
    monkeypatch.setattr(entry, "prepare_storage", stop)
    monkeypatch.setattr(entry.logger, "handlers", [handler])
    assert entry.main(["prepare"]) == 1
    shown = capsys.readouterr().err
    assert "I/O operation on closed file" in shown
    assert "12345678" not in shown


@pytest.mark.usefixtures("split_secrets")
@pytest.mark.parametrize(("split_passes", "reachable"), [(True, True), (True, False), (False, True)])
def test_check_needs_both_judgements(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, *, split_passes: bool, reachable: bool
) -> None:
    monkeypatch.setattr(entry, "check_split", lambda _spike, _loader: split_passes)
    monkeypatch.setattr(entry, "judge_reachable", lambda: (reachable, {}))
    with caplog.at_level(logging.INFO):
        assert entry.main(["check"]) == (0 if split_passes and reachable else 1)
    assert result_lines(caplog)["closed-hosts-reachable"]["phase"] == "check"
    assert failed(caplog) == (set() if reachable else {"closed-hosts-reachable"})


AUDIT_ENTRY = {
    "type": "request",
    "request": {
        "path": "transit/hmac/hr-pseudoniem",
        "data": {"batch_input": [{"input": f"hmac-sha256:{'0' * 64}"}]},
    },
}
READABLE_ENTRY = {
    "type": "request",
    "request": {
        "path": "transit/hmac/hr-pseudoniem",
        "data": {"batch_input": [{"input": base64.b64encode(b"persnr:100042").decode()}]},
    },
}


VAULT_LINE = "2026-12-25T03:09:12.310Z [INFO]  core: post-unseal setup complete\n"
COMPOSE_WARNING = 'time="2026-12-25T03:09:12+01:00" level=warning msg="The OPENBAO_SPIKE_X variable is not set."\n'


@pytest.mark.usefixtures("split_secrets")
@pytest.mark.parametrize(
    ("change", "failures"),
    [
        (lambda _root: None, set()),
        (lambda root: (root / "logs" / "analist.log").unlink(), {"required-logs"}),
        (lambda root: (root / "logs" / "openbao.log").write_text(""), {"required-logs", "openbao.log"}),
        (lambda root: (root / "logs" / "openbao.log").write_text(COMPOSE_WARNING), {"required-logs"}),
        (lambda root: (root / "logs" / "split.log").write_text(min(SECRETS.reasons)), {"split.log"}),
        (lambda root: (root / "audit.log").write_text(json.dumps(READABLE_ENTRY)), {"audit-log"}),
        (
            lambda root: [path.unlink() for path in (*(root / "logs").iterdir(), root / "audit.log")],
            {"required-logs", "openbao-audit.log", "audit-log"},
        ),
    ],
    ids=["nothing", "no-analyst-log", "empty-vault-log", "compose-warning", "leak", "readable-audit", "no-files"],
)
def test_scan_logs_runs_every_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    change: Callable[[Path], object],
    failures: set[str],
) -> None:
    """One failure hides no other. The input in the audit log is base64, which the scan for values cannot read."""
    (tmp_path / "logs").mkdir()
    for name in ("setup", "split", "analist"):
        (tmp_path / "logs" / f"{name}.log").write_text("schoon")
    (tmp_path / "logs" / "openbao.log").write_text(COMPOSE_WARNING + VAULT_LINE)
    (tmp_path / "audit.log").write_text(json.dumps(AUDIT_ENTRY))
    change(tmp_path)
    monkeypatch.setattr(entry, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(entry, "AUDIT_LOG", tmp_path / "audit.log")
    with caplog.at_level(logging.INFO):
        assert entry.main(["scan-logs"]) == (1 if failures else 0)
    assert {"required-logs", "openbao-audit.log", "audit-log"} <= set(result_lines(caplog))
    assert failed(caplog) == failures


def recipe(name: str) -> str:
    """Return the text of a just recipe, from its header to the first empty line."""
    match = re.search(rf"^{re.escape(name)}[ :].*?(?=\n\s*\n|\Z)", JUSTFILE.read_text(), re.MULTILINE | re.DOTALL)
    assert match, f"recipe {name} not found"
    return match[0]


def test_split_run_starts_from_empty_volumes() -> None:
    body = recipe("spike-pseudo-split-run")
    assert body.index("down -v --remove-orphans") < body.index("up -d")
    assert body.index('chmod 600 "$secrets"') < body.index("OPENBAO_SPIKE_SPLIT_")


def test_split_run_uses_every_phase() -> None:
    body = recipe("spike-pseudo-split-run")
    assert {name for name in entry.PHASES if not re.search(rf"^\s*run\w* {name}\b", body, re.MULTILINE)} == set()


def test_split_run_returns_the_failure() -> None:
    body = recipe("spike-pseudo-split-run")
    assert "set -euo pipefail" in body
    assert body.rstrip().endswith('exit "$rc"')
    later = [line.strip() for line in body[body.index("rc=0") :].splitlines() if re.match(r"\s*run\w* ", line)]
    assert later
    assert [line for line in later if not line.endswith("|| rc=1")] == []


FAKE_DOCKER = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$CALLS"
case "$*" in
  *init-klant) echo OPENBAO_SPIKE_KLANT_TOKEN=klant-geheim ;;
  *init-kluis) echo OPENBAO_SPIKE_PIPELINE_TOKEN=kluis-geheim ;;
  *) echo "output of ${*: -1}"; echo "error of ${*: -1}" >&2 ;;
esac
case "$*" in *"$FAILS") exit 1 ;; esac
"""
SPLIT_PHASES = [
    "prepare", "source", "bronze batch", "change", "bronze batch", "bronze cdc", "silver batch", "silver cdc",
    "build batch", "build cdc", "check", "analist", "rotate", "scan-logs",
]  # fmt: skip


class RecipeRun(SimpleNamespace):
    """The result of a recipe with a fake ``docker``: its exit code, output, calls, logs and secret file."""

    code: int
    output: str
    calls: list[str]
    logs: Path
    secrets: Path


def run_split_recipe(root: Path, fails: str) -> RecipeRun:
    """Run the recipe, with a ``docker`` that fails for the call that ends with ``fails``."""
    (root / "bin").mkdir()
    (root / "spikes" / "openbao-pseudonimisering").mkdir(parents=True)
    docker, secrets, logs, calls = root / "bin" / "docker", root / "spike.secrets", root / "logs", root / "calls"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    secrets.write_text("OPENBAO_SPIKE_PG_PASSWORD=pg-geheim\nOPENBAO_SPIKE_SPLIT_WRITER_PASSWORD=oud-geheim\n")
    secrets.chmod(0o644)
    script = textwrap.dedent(recipe("spike-pseudo-split-run").partition("\n")[2])
    edit = subprocess.run(
        ["just", "--evaluate", "_secrets_edit"],  # noqa: S607 - just of the machine
        cwd=REPO_ROOT, capture_output=True, text=True, check=True,
    )  # fmt: skip
    values = {
        "{{_spike_cube_docker}}": ":",
        "{{_secrets_edit}}": edit.stdout,
        "{{quote(spike_openbao_secrets)}}": str(secrets),
        '{{quote(justfile_directory() / ".data" / "openbao-spike")}}': str(logs),
    }
    for expression, value in values.items():
        assert expression in script
        script = script.replace(expression, value)
    assert "{{" not in script
    env = {"PATH": f"{root / 'bin'}:{os.environ['PATH']}", "CALLS": str(calls), "FAILS": fails}
    found = subprocess.run(  # noqa: S603 - our own recipe
        ["bash", "-c", script],  # noqa: S607 - bash of the machine
        cwd=root, env=env, capture_output=True, text=True, check=False,
    )  # fmt: skip
    output = found.stdout + found.stderr
    lines = calls.read_text().splitlines()
    return RecipeRun(code=found.returncode, output=output, calls=lines, logs=logs, secrets=secrets)


def called_phases(run: RecipeRun) -> list[str]:
    """Return the phases of ``split.py`` that the recipe ran, in order."""
    found = [re.search(r"(?:SPIKE_SCRIPT=split\.py runner|--no-deps -T analist) (.+)$", call) for call in run.calls]
    return [match[1] for match in found if match]


def test_split_recipe_runs_in_order(tmp_path: Path) -> None:
    """The logs of the vaults are written after the last phase that uses them, and before the scan."""
    run = run_split_recipe(tmp_path, "no call")
    assert run.code == 0, run.output
    assert called_phases(run) == SPLIT_PHASES
    ends = [call.split()[-1] for call in run.calls]
    assert ends.index("rotate") < ends.index("klantkluis", ends.index("rotate")) < ends.index("scan-logs")
    assert {path.name for path in run.logs.iterdir()} == {"setup.log", "split.log", "analist.log", "openbao.log"}
    for name, phase in {"analist": "analist", "split": "rotate"}.items():
        text = (run.logs / f"{name}.log").read_text()
        assert f"output of {phase}\n" in text
        assert f"error of {phase}\n" in text


def test_split_recipe_keeps_home_out_of_the_cache(tmp_path: Path) -> None:
    """The analyst mounts ``/cache``, so no phase of ``split.py`` may have its home there."""
    calls = [call for call in run_split_recipe(tmp_path, "no call").calls if "SPIKE_SCRIPT=split.py" in call]
    assert len(calls) == len(SPLIT_PHASES) - 1
    assert [call for call in calls if "-e HOME=/work " not in call] == []
    mounts = compose()["services"]
    assert "work:/work" in mounts["runner"]["volumes"]
    assert not [volume for volume in mounts["analist"]["volumes"] if volume.startswith("work:")]


def test_split_recipe_hides_its_secrets(tmp_path: Path) -> None:
    run = run_split_recipe(tmp_path, "no call")
    secrets = dict(line.split("=", 1) for line in run.secrets.read_text().splitlines())
    split_names = {f"OPENBAO_SPIKE_SPLIT_{role}_PASSWORD" for role in ("WRITER", "READER", "ANALYST")}
    assert secrets.keys() == split_names | {
        "OPENBAO_SPIKE_PG_PASSWORD", "OPENBAO_SPIKE_KLANT_TOKEN", "OPENBAO_SPIKE_PIPELINE_TOKEN"
    }  # fmt: skip
    assert len({secrets[name] for name in split_names}) == 3
    assert all(re.fullmatch("[0-9a-f]{48}", secrets[name]) for name in split_names)
    assert run.secrets.stat().st_mode & 0o777 == 0o600
    shown = run.output + "\n".join(run.calls) + "".join(path.read_text() for path in run.logs.iterdir())
    assert [name for name, value in secrets.items() if value in shown] == []


@pytest.mark.parametrize("fails", ["build batch", "build cdc", "check", "analist", "rotate", "scan-logs"])
def test_split_recipe_goes_on_after_a_check(tmp_path: Path, fails: str) -> None:
    """A failed check does not hide a later one, and the recipe fails."""
    run = run_split_recipe(tmp_path, fails)
    assert run.code == 1
    assert called_phases(run) == SPLIT_PHASES


def test_split_recipe_stops_without_data(tmp_path: Path) -> None:
    run = run_split_recipe(tmp_path, "silver batch")
    assert run.code == 1
    assert called_phases(run)[-1] == "silver batch"


# The phase `bronze batch` with one local row for each table, and a load job that fails on a row value.
FAILING_LOAD = """
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import dlt
import duckdb
import ps_split_load
import split
from dlt.destinations.impl.duckdb.duck import DuckDbCopyJob


def stop(_job):
    (root / "job-ran").touch()
    raise duckdb.ConversionException("Could not convert string 'Zorvik' to INT32")


root = Path(sys.argv[1])
target = SimpleNamespace(destination=dlt.destinations.duckdb(str(root / "lake.duckdb")))
row = {"id": "1", "mutatiedatum": datetime(2026, 1, 1, tzinfo=UTC)}
DuckDbCopyJob.run = stop
split.SplitSettings.catalog = lambda *_args, **_options: None
ps_split_load.dlt_destination = lambda _catalog: target
ps_split_load.postgres_pages = lambda _dsn: lambda _table, _last_value: iter([[dict(row)]])
ps_split_load._WORKDIR = root / "work"
sys.exit(split.main(["bronze", "batch"]))
"""


def test_failed_load_job_hides_its_message(tmp_path: Path) -> None:
    """Dlt logs the error of a job with its own logger, so the setting comes from the call of the recipe."""
    run = run_split_recipe(tmp_path, "no call")
    call = next(call for call in run.calls if call.endswith("bronze batch"))
    given = dict(setting.split("=", 1) for setting in re.findall(r"-e (\S+)", call))
    paths = [REPO_ROOT / "src", REPO_ROOT / "projects" / "hr" / "src", RUNNER]
    secrets = {f"SPLIT_SPIKE_{role}_PASSWORD": "x" for role in ("WRITER", "READER", "ANALYST")}
    # The home of the recipe exists only in the container.
    env = given | {"PYTHONPATH": ":".join(map(str, paths)), "HOME": str(tmp_path), "RUNTIME__DLTHUB_TELEMETRY": "false"}
    found = subprocess.run(  # noqa: S603 - our own code
        [sys.executable, "-c", FAILING_LOAD, str(tmp_path)],
        env=env | secrets | {"OPENBAO_SPIKE_PG_PASSWORD": "x"},
        cwd=tmp_path, capture_output=True, text=True, check=False,
    )  # fmt: skip
    output = found.stdout + found.stderr
    assert found.returncode == 1
    assert (tmp_path / "job-ran").exists()
    assert re.search(r"Phase bronze: PipelineStepFailed at ps_ingest\.py:\d+", output), output
    assert [line for line in output.splitlines() if "Zorvik" in line] == []
