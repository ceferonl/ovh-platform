# SPDX-License-Identifier: MPL-2.0
"""Offline tests of the split Gold in the pseudonymisation spike (#421)."""

import base64
import functools
import hmac
import importlib
import json
import logging
import re
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace

import duckdb
import httpx
import polars as pl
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
write_tables = load("ps_load").write_tables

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
        return httpx.Client(transport=httpx.MockTransport(self._answer), base_url="http://kluis/v1/")

    def _answer(self, request: httpx.Request) -> httpx.Response:
        token = request.headers["X-Vault-Token"]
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

    loader: "loading.SplitLoader"
    vault: FakeVault
    ods: dict[str, Tables]


@pytest.fixture
def local_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalRun:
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
    monkeypatch.setattr(loading, "postgres_tables", postgres_tables)
    monkeypatch.setattr(loading, "storage", local_storage)
    monkeypatch.setattr(loading, "vault_client", vault.client)
    loader = loading.SplitLoader(spike, catalogs)
    return LocalRun(loader=loader, spike=spike, catalogs=catalogs, vault=vault, ods=projected)


def load_local(run: LocalRun, route: str) -> None:
    """Fill bronze and build silver. The batch route skips dlt."""
    if route == "cdc":
        run.loader.load_cdc()
    else:
        with closing(run.catalogs.catalog(route, "werk", writer=True).connect()) as lake:
            write_tables(lake, "bronze", bronze(*cdc_route.split_sources()))
    run.loader.build_silver(route)


@pytest.mark.parametrize("route", ["batch", "cdc"])
def test_build_fills_every_catalog(local_run: LocalRun, route: str) -> None:
    load_local(local_run, route)
    loader = local_run.loader
    times, equal = loader.build(route, fake_hmac)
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


def add_bronze_row(run: LocalRun) -> None:
    with closing(run.catalogs.catalog("batch", "werk", writer=True).connect()) as lake:
        lake.execute("INSERT INTO ducklake.bronze.hr_employee SELECT * FROM ducklake.bronze.hr_employee LIMIT 1")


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


@pytest.mark.parametrize(
    ("sabotage", "failures"),
    [
        (break_nothing, set()),
        (keep_the_key, {"rotate-new-keys", "rotate-no-old-key"}),
        (keep_snapshots, {"rotate-no-old-key"}),
        (lambda run: after_build(run, lambda: run.loader.expire("batch")), {"rotate-control"}),
        (lambda run: after_build(run, lambda: add_bronze_row(run)), {"rotate-bronze-rows"}),
        (lambda run: after_build(run, lambda: change_ods(run)), {"rotate-ods-equal"}),
        (differ_in_platinum, {"rotate-platinum-equal"}),
        (hide_the_catalog, {"rotate-no-old-key"}),
    ],
    ids=["nothing", "same-key", "no-expire", "early-expire", "bronze", "ods", "platinum", "blind-search"],
)
def test_rotation_finds_each_fault(
    local_run: LocalRun, caplog: pytest.LogCaptureFixture, sabotage: Callable[[LocalRun], None], failures: set[str]
) -> None:
    """Rotate for real on local files, with one fault at a time."""
    load_local(local_run, "batch")
    local_run.loader.build("batch", loading.BaoHmac(local_run.vault.client("kluis"), "pipeline"))
    sabotage(local_run)
    with caplog.at_level(logging.INFO):
        assert loading.rotate(local_run.loader, local_run.spike) is not bool(failures)
    lines = result_lines(caplog)
    assert set(lines) == ROTATE_CHECKS
    assert failed(caplog) == failures
    # 200 employees and 212 contracts are valid in the source.
    assert lines["rotate-control"]["detail"]["old_keys"] == 412
    assert not re.search(r"(persnr|contract|verzuim)_[0-9a-f]", caplog.text)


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


def test_refused_rotation_stops(local_run: LocalRun) -> None:
    """Without the rotation there is no key version 2 to build with."""
    load_local(local_run, "batch")
    local_run.loader.build("batch", loading.BaoHmac(local_run.vault.client("kluis"), "pipeline"))
    refused = local_run.spike.model_copy(update={"kluis_token": local_run.spike.pipeline_token})
    with pytest.raises(loading.VaultError, match="403"):
        loading.rotate(local_run.loader, refused)
