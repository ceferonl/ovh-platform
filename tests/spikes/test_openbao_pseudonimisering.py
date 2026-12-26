# SPDX-License-Identifier: MPL-2.0
"""Offline tests of the OpenBao pseudonymisation spike (#380)."""

import base64
import gzip
import hmac
import importlib
import importlib.util
import json
import logging
import re
import subprocess
import sys
import traceback
import uuid
import zlib
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from zoneinfo import ZoneInfo

import anyio
import dlt
import duckdb
import httpx
import polars as pl
import pytest
import yaml
from dlt.extract.utils import digest_dedup_value
from dlt.pipeline.exceptions import PipelineStepFailed
from faker.providers.person.nl_NL import Provider as DutchPerson
from fastapi import FastAPI

from hr_model.rules import PERSON_ID_NAMESPACE
from seed.bad_rows import BAD_CONTRACTS
from seed.generate import CONTRACT_SCHEMA, EMPLOYEE_SCHEMA, ORG_UNIT_SCHEMA, REFERENCE_DATE, generate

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
spike_ingest = load("ps_ingest")
chain = load("ps_chain")
spike_api = load("ps_api")
results_log = load("ps_results")
vault = load("ps_vault")
settings = load("ps_settings")
loading = load("ps_load")
places = load("ps_places")
checks = load("ps_checks")
measure = load("ps_measure")
byok = load("ps_byok")


def load_spike() -> ModuleType:
    """Import the entry point under its own name, because other spikes also have a ``spike.py``."""
    spec = importlib.util.spec_from_file_location("openbao_spike", RUNNER / "spike.py")
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


spike = load_spike()

MUTATED = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
EMPLOYEE = {
    "employee_id": "100042",
    "voornaam": "Anna",
    "tussenvoegsel": "van",
    "achternaam": "Zorvik",
    "status": "A",
    "mutatiedatum": MUTATED,
    "bsn": "12345678",
}
CONTRACT = {
    "contract_id": "100042-1",
    "employee_id": "100042",
    "org_unit_id": "TEC-ICT",
    "kostenplaats": "4110",
    "contracttype": "V",
    "fte": 0.6,
    "startdatum": date(2019, 9, 1),
    "einddatum": None,
    "mutatiedatum": MUTATED,
    "salaris": Decimal("3456.37"),
    "schaal": next(iter(treatment.SCALES)),
}
ORG_UNIT = {
    "org_unit_id": "TEC",
    "naam": "Techniek",
    "afkorting": "TEC",
    "parent_id": "DH",
    "type": "faculty",
    "kostenplaats": "4100",
    "leidinggevende_id": "100042",
    "mutatiedatum": MUTATED,
}
ABSENCE = {
    "verzuim_id": "V-0001",
    "bsn": "12345678",
    "startdatum": date(2026, 3, 2),
    "einddatum": date(2026, 3, 13),
    "mutatiedatum": MUTATED,
    "reden": "kwibbelgriep",
}
NAME_COLUMNS = {"voornaam": "FIRST_NAMES", "tussenvoegsel": "PREFIXES", "achternaam": "SURNAMES"}


def fake_hmac(values):
    return [hmac.digest(b"k", v.encode(), "sha256") for v in values]


def treat_one(table, row):
    (treated,) = treatment.treat_page(table, [row], fake_hmac)
    return treated


def test_every_source_column_has_a_treatment() -> None:
    assert set(treatment.TREATMENTS["employee"]) == {*EMPLOYEE_SCHEMA, "bsn"}
    assert set(treatment.TREATMENTS["contract"]) == {*CONTRACT_SCHEMA, "salaris", "schaal"}
    assert set(treatment.TREATMENTS["organisation_unit"]) == set(ORG_UNIT_SCHEMA)
    assert set(treatment.TREATMENTS["verzuim"]) == {
        "verzuim_id", "bsn", "startdatum", "einddatum", "mutatiedatum", "reden"}  # fmt: skip


def test_unknown_column_stops() -> None:
    with pytest.raises(treatment.TreatmentError, match=r"employee.*iban") as error:
        treatment.treat_page("employee", [{**EMPLOYEE, "iban": "NL00SECRET"}], fake_hmac)
    assert "NL00SECRET" not in str(error.value)


def test_unknown_table_stops() -> None:
    with pytest.raises(treatment.TreatmentError, match="payroll"):
        treatment.treat_page("payroll", [EMPLOYEE], fake_hmac)


@pytest.mark.parametrize("bsn", ["012345678", "12345678", "  12345678 "])
def test_bsn_forms_share_a_pseudonym(bsn: str) -> None:
    row = treat_one("employee", {**EMPLOYEE, "bsn": bsn})
    assert row["bsn"] == treatment.pseudonym("bsn", fake_hmac(["bsn:012345678"])[0])
    assert re.fullmatch(r"bsn_[0-9a-f]{32}", row["bsn"])


@pytest.mark.parametrize("blank", [None, "  "])
def test_blank_value_stays_blank(blank: str | None) -> None:
    """``None`` stays ``None`` and spaces become the empty string, also for names."""
    row = treat_one("employee", {**EMPLOYEE, "bsn": blank, "tussenvoegsel": blank})
    expected = None if blank is None else ""
    assert row["bsn"] == expected
    assert row["tussenvoegsel"] == expected


def test_domains_differ() -> None:
    employee = treat_one("employee", {**EMPLOYEE, "employee_id": "100042", "bsn": "100042"})
    absence = treat_one("verzuim", {**ABSENCE, "verzuim_id": "100042"})
    digests = {
        employee["employee_id"].removeprefix("persnr_"),
        employee["bsn"].removeprefix("bsn_"),
        absence["verzuim_id"].removeprefix("verzuim_"),
    }
    assert len(digests) == 3


def test_contract_id_keeps_its_number() -> None:
    row = treat_one("contract", CONTRACT)
    assert row["contract_id"] == f"{row['employee_id']}-1"


@pytest.mark.parametrize("value", ["100042", "100042-geheim", "100042-1-2"])
def test_odd_contract_id_leaves_nothing(value: str) -> None:
    row = treat_one("contract", {**CONTRACT, "contract_id": value})
    assert re.fullmatch(r"persnr_[0-9a-f]{32}", row["contract_id"])


def test_names_come_from_the_lists() -> None:
    """Spaces and capitals in the source do not change the fictitious name."""
    rows = [{**EMPLOYEE, **dict.fromkeys(NAME_COLUMNS, value)} for value in ("  Anna ", "ANNA", "Anna")]
    treated = treatment.treat_page("employee", rows, fake_hmac)
    for column, names in NAME_COLUMNS.items():
        assert treated[0][column] in getattr(treatment, names)
        assert {row[column] for row in treated} == {treated[0][column]}


@pytest.mark.parametrize(
    ("names", "column", "pools"),
    [
        ("FIRST_NAMES", "voornaam", ("first_names", "first_names_male", "first_names_female")),
        ("SURNAMES", "achternaam", ("last_names",)),
    ],
)
def test_fictitious_names_are_not_source_names(names: str, column: str, pools: tuple[str, ...]) -> None:
    """No name of the list occurs in the generated source or in the Faker pool it draws from."""
    source = {name for pool in pools for name in getattr(DutchPerson, pool, ())}
    assert source
    source |= set(generate().employees[column])
    fictitious = {name.casefold() for name in getattr(treatment, names)}
    assert not fictitious & {name.strip().casefold() for name in source}


def test_new_name_changes_the_result() -> None:
    old = treat_one("employee", EMPLOYEE)
    new = treat_one("employee", {**EMPLOYEE, "achternaam": "Quellby"})
    assert new["achternaam"] != old["achternaam"]
    assert new["voornaam"] == old["voornaam"]


@pytest.mark.parametrize("scale", sorted(treatment.SCALES))
def test_salary_stays_in_scale(scale: str) -> None:
    rows = [{**CONTRACT, "schaal": scale, "salaris": Decimal(f"{2000 + i}.37")} for i in range(100)]
    low, high = treatment.SCALES[scale]
    salaries = [row["salaris"] for row in treatment.treat_page("contract", rows, fake_hmac)]
    assert all(salary == int(salary) and low <= salary <= high for salary in salaries)
    assert len(set(salaries)) > 1


def test_empty_salary_stays_empty() -> None:
    assert treat_one("contract", {**CONTRACT, "salaris": None, "schaal": None})["salaris"] is None


def test_unknown_scale_stops() -> None:
    with pytest.raises(treatment.TreatmentError, match=r"contract.*schaal.*1 value") as error:
        treatment.treat_page("contract", [CONTRACT, {**CONTRACT, "schaal": "X99"}], fake_hmac)
    assert "3456" not in str(error.value)
    assert "X99" not in str(error.value)


@pytest.mark.parametrize(
    ("table", "row", "column"),
    [("contract", CONTRACT, "salaris"), ("verzuim", ABSENCE, "startdatum")],
)
def test_wrong_type_stops(table: str, row: dict, column: str) -> None:
    """A salary or date as text stops with the column name and without the text."""
    with pytest.raises(treatment.TreatmentError, match=rf"{table}.*{column}") as error:
        treatment.treat_page(table, [{**row, column: "SECRET"}], fake_hmac)
    assert "SECRET" not in str(error.value)


def test_absence_shifts_whole_weeks() -> None:
    row = treat_one("verzuim", ABSENCE)
    shift = row["startdatum"] - ABSENCE["startdatum"]
    assert shift.days % 7 == 0
    assert 28 <= abs(shift.days) <= 182
    assert row["einddatum"] - ABSENCE["einddatum"] == shift
    assert row["mutatiedatum"] - ABSENCE["mutatiedatum"] == shift
    assert "reden" not in row


@pytest.mark.parametrize("bsn", [None, "", "  "])
def test_absence_without_bsn_still_shifts(bsn: str | None) -> None:
    row = treat_one("verzuim", {**ABSENCE, "bsn": bsn})
    assert row["startdatum"] != ABSENCE["startdatum"]
    assert not row["bsn"]


def test_shift_covers_both_directions() -> None:
    rows = [{**ABSENCE, "bsn": str(100_000_000 + i)} for i in range(1000)]
    treated = treatment.treat_page("verzuim", rows, fake_hmac)
    weeks = {(row["startdatum"] - ABSENCE["startdatum"]).days // 7 for row in treated}
    assert weeks == {*range(-26, -3), *range(4, 27)}


@pytest.mark.parametrize(
    ("table", "row", "changed"),
    [
        ("organisation_unit", ORG_UNIT, {"leidinggevende_id"}),
        ("employee", EMPLOYEE, {"employee_id", "bsn", "voornaam", "tussenvoegsel", "achternaam"}),
        ("contract", CONTRACT, {"contract_id", "employee_id", "salaris"}),
    ],
)
def test_other_columns_stay_equal(table: str, row: dict, changed: set[str]) -> None:
    treated = treat_one(table, row)
    assert list(treated) == list(row)
    assert {column for column in row if treated[column] != row[column]} == changed


def test_page_sends_equal_input_once() -> None:
    """One call for the whole page, without duplicate values."""
    calls = []

    def recording(values):
        calls.append(list(values))
        return fake_hmac(values)

    treatment.treat_page("contract", [CONTRACT, CONTRACT], recording)
    (values,) = calls
    assert sorted(values) == ["persnr:100042", "salaris:100042-1:3456.37"]


@pytest.mark.parametrize(
    ("table", "row", "expected"),
    [
        ("employee", {"employee_id": " 100042", "achternaam": " Zorvik "}, {"naam:achternaam:100042:zorvik"}),
        ("verzuim", {"bsn": "12345678", "startdatum": date(2026, 3, 2)}, {"verschuiving:012345678"}),
        ("verzuim", {"verzuim_id": "V-1", "startdatum": date(2026, 3, 2)}, {"verschuiving:verzuim:V-1"}),
    ],
)
def test_derivation_input(table: str, row: dict, expected: set[str]) -> None:
    """Each derivation sends the fixed HMAC input of its domain."""
    sent = []

    def recording(values):
        sent.extend(values)
        return fake_hmac(values)

    treatment.treat_page(table, [row], recording)
    assert expected <= set(sent)


def test_failed_hmac_names_the_column() -> None:
    """Only the BSN values fail: the message names table, column and count."""

    def failing(values):
        reason = "item error"
        raise treatment.HmacError(reason, tuple(i for i, v in enumerate(values) if v.startswith("bsn:")))

    with pytest.raises(treatment.TreatmentError, match=r"employee.*bsn.*1 value") as error:
        treatment.treat_page("employee", [EMPLOYEE], failing)
    assert "12345678" not in str(error.value)
    assert "12345678" not in str(error.value.__cause__)
    assert "voornaam" not in str(error.value)


def test_failed_batch_names_all_columns() -> None:
    """Without failed positions, the whole batch counts as failed."""

    def failing(values):
        reason = "sealed"
        raise treatment.HmacError(reason, ())

    with pytest.raises(treatment.TreatmentError, match=r"contract.*contract_id.*salaris.*3 value.*sealed"):
        treatment.treat_page("contract", [{**CONTRACT, "employee_id": "100043"}], failing)


TOKEN = "s.zeergeheim"  # noqa: S105 - fake token
INPUTS = ["bsn:123456782", "naam:achternaam:1:zorvik"]


class FakeBao:
    """A transit endpoint that signs with the key of ``fake_hmac`` and records the requests."""

    def __init__(self, failing_at: int | None = None, error_status: int = 200, version: int = 1) -> None:
        """Fail the value at position ``failing_at``, with ``error_status`` for its call."""
        self.failing_at = failing_at
        self.error_status = error_status
        self.version = version
        self.requests: list[dict] = []
        self.paths: list[str] = []
        self.tokens: list[str] = []
        self.seen = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer one request."""
        body = json.loads(request.content)
        self.requests.append(body)
        self.paths.append(request.url.path)
        self.tokens.append(request.headers["X-Vault-Token"])
        results = []
        for item in body["batch_input"]:
            value = base64.b64decode(item["input"]).decode()
            if self.seen == self.failing_at:
                results.append({"error": f"cannot sign {value}"})
            else:
                digest = base64.b64encode(fake_hmac([value])[0]).decode()
                results.append({"hmac": f"vault:v{self.version}:{digest}"})
            self.seen += 1
        status = self.error_status if any("error" in result for result in results) else 200
        return httpx.Response(status, json={"data": {"batch_results": results}})


def bao_client(handler: Callable[[httpx.Request], httpx.Response]) -> Callable[[list[str]], list[bytes]]:
    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://kluis:8200/v1/")
    return bao.BaoHmac(http, TOKEN)


def replying(response: httpx.Response) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _request: response


def raising(error: type[httpx.TransportError]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        message = f"failed for {TOKEN} {INPUTS}"
        raise error(message, request=request)

    return handler


def results(*items: dict[str, str]) -> dict[str, object]:
    return {"data": {"batch_results": list(items)}}


def test_batches_keep_their_order() -> None:
    server = FakeBao()
    values = [f"bsn:{n:09d}" for n in range(1001)]
    assert bao_client(server)(values) == fake_hmac(values)
    assert [len(r["batch_input"]) for r in server.requests] == [400, 400, 201]


def test_request_pins_the_key_version() -> None:
    server = FakeBao()
    bao_client(server)(["bsn:1"])
    assert server.requests[0]["key_version"] == 1
    assert server.paths == ["/v1/transit/hmac/hr-pseudoniem"]
    assert server.tokens == [TOKEN]


@pytest.mark.parametrize("status", [200, 400])
def test_item_error_gives_its_position(status: int) -> None:
    """An error in the second batch counts from the start of the list."""
    with pytest.raises(treatment.HmacError) as error:
        bao_client(FakeBao(failing_at=402, error_status=status))([f"bsn:{n}" for n in range(500)])
    assert error.value.failed == (402,)
    assert error.value.reason == "item error"


def assert_call_fails(handler: Callable[[httpx.Request], httpx.Response], reason: str) -> None:
    with pytest.raises(treatment.HmacError) as error:
        bao_client(handler)(INPUTS)
    assert error.value.reason == reason
    assert error.value.failed == (0, 1)


def test_sealed_vault_stops() -> None:
    assert_call_fails(replying(httpx.Response(503, json={"errors": ["Vault is sealed"]})), "HTTP 503")


def test_unreachable_vault_stops() -> None:
    assert_call_fails(raising(httpx.ConnectError), "ConnectError")


def test_short_reply_stops() -> None:
    assert_call_fails(replying(httpx.Response(200, json=results())), "expected 2 results, got 0")


def test_other_key_version_stops() -> None:
    assert_call_fails(FakeBao(version=2), "unexpected key version")


@pytest.mark.parametrize(
    "response",
    [
        pytest.param(httpx.Response(400, json={"errors": ["bad"]}), id="no-results"),
        pytest.param(httpx.Response(400, json=results(*[{"hmac": "vault:v1:"}] * 2)), id="no-item-error"),
    ],
)
def test_bad_request_stops(response: httpx.Response) -> None:
    assert_call_fails(replying(response), "HTTP 400")


@pytest.mark.parametrize(
    "items",
    [
        pytest.param([{}, {}], id="empty-result"),
        pytest.param([{"hmac": "vault:v1:!"}] * 2, id="not-base64"),
        pytest.param([{"hmac": "vault:v1:"}] * 2, id="no-digest"),
    ],
)
def test_unreadable_result_stops(items: list[dict[str, str]]) -> None:
    assert_call_fails(replying(httpx.Response(200, json=results(*items))), "invalid reply")


def test_unreadable_reply_stops() -> None:
    assert_call_fails(replying(httpx.Response(200, text="<html>")), "invalid reply")


@pytest.mark.parametrize(
    "handler",
    [
        pytest.param(FakeBao(failing_at=0), id="item-error"),
        pytest.param(replying(httpx.Response(503, text=f"{TOKEN} {INPUTS}")), id="status"),
        pytest.param(
            replying(httpx.Response(200, json={"data": {"batch_results": f"{TOKEN} {INPUTS}"}})), id="wrong-shape"
        ),
        pytest.param(
            replying(httpx.Response(200, json=results(*[{"hmac": f"{TOKEN} {INPUTS}"}] * 2))), id="wrong-hmac"
        ),
        pytest.param(raising(httpx.LocalProtocolError), id="transport"),
    ],
)
def test_no_error_shows_a_value(handler: Callable[[httpx.Request], httpx.Response]) -> None:
    """Neither the error nor its shown cause holds an input, its base64 form or the token."""
    with pytest.raises(treatment.HmacError) as error:
        bao_client(handler)(INPUTS)
    shown = "".join(traceback.format_exception(error.value)) + repr(error.value) + repr(error.value.__cause__)
    for secret in (TOKEN, *INPUTS, *(base64.b64encode(v.encode()).decode() for v in INPUTS)):
        assert secret not in shown


BAD_AT = datetime(2026, 12, 1, tzinfo=UTC)
CHANGED_AT = datetime(2026, 12, 2, tzinfo=UTC)


def test_every_bsn_fails_the_eleven_test() -> None:
    weights = (9, 8, 7, 6, 5, 4, 3, 2, -1)
    bsns = source.build_source().employees["bsn"].to_list()
    assert len(set(bsns)) == len(bsns)
    assert all(len(b) == 9 and sum(w * int(d) for w, d in zip(weights, b, strict=True)) % 11 for b in bsns)


def test_source_salaries_end_on_37_cents() -> None:
    rows = source.build_source().contracts.iter_rows(named=True)
    assert all(r["salaris"] % 1 == Decimal("0.37") and r["schaal"] in treatment.SCALES for r in rows)


def test_words_occur_nowhere_else() -> None:
    values = source.secret_values(source.build_source(), source.build_changes())
    words = {w.casefold() for w in values.names | values.reasons}
    listed = " ".join((*treatment.FIRST_NAMES, *treatment.SURNAMES)).casefold()
    code = " ".join(p.read_text() for p in RUNNER.glob("*.py")).casefold()
    assert all(w == w.strip() for w in words)
    assert not [w for w in words if w in listed or w in code]
    assert not [w for w in words for other in words if w != other and w in other]


def test_every_word_is_used_once() -> None:
    """Each employee and each absence has its own words, without digits."""
    built = source.build_source()
    words = [
        word.strip().casefold()
        for column in (built.employees["voornaam"], built.employees["achternaam"], built.absences["reden"])
        for word in column
    ]
    assert len(set(words)) == len(words)
    assert all(word.isalpha() for word in words)
    assert len({len(word) for word in words}) == 1


def test_names_keep_spaces_and_capitals() -> None:
    built = source.build_source().employees.head(200)
    for column in ("voornaam", "achternaam"):
        for original, made_up in zip(generate().employees[column], built[column], strict=True):
            assert made_up.replace(made_up.strip(), "#") == original.replace(original.strip(), "#")
            assert made_up.strip().isupper() == original.strip().isupper()


def test_every_absence_belongs_to_an_employee() -> None:
    built = source.build_source()
    cleaned = {b.strip().zfill(9) for b in built.absences["bsn"]}
    assert cleaned <= set(built.employees["bsn"])


def test_absences_cover_enough_people() -> None:
    absences = source.build_source().absences
    assert absences.height >= 100
    assert absences["bsn"].str.strip_chars().str.zfill(9).n_unique() >= 60
    assert 0 < absences["einddatum"].null_count() < absences.height
    assert absences.columns == ["verzuim_id", "bsn", "startdatum", "einddatum", "mutatiedatum", "reden"]


def test_absence_ids_are_unique_letters() -> None:
    ids = [*source.build_source().absences["verzuim_id"], *source.build_changes().absences["verzuim_id"]]
    assert len(set(ids)) == len(ids)
    assert all(re.fullmatch(r"VZ-[A-Z]{4}", value) for value in ids)


def test_source_is_stable() -> None:
    for build in (source.build_source, source.build_changes):
        assert all(first.equals(second) for first, second in zip(build(), build(), strict=True))


def test_dirty_bsns_are_present() -> None:
    built = source.build_source()
    known = set(built.employees["bsn"])
    bsns = built.absences["bsn"].to_list()
    assert sum(b != b.strip() for b in bsns) >= 5
    assert sum(len(b.strip()) == 8 and f"0{b.strip()}" in known for b in bsns) >= 5


def test_bad_rows_are_present() -> None:
    built = source.build_source()
    contracts = built.contracts.filter(mutatiedatum=BAD_AT)
    assert contracts["contract_id"].to_list() == [bad.injected.contract_id for bad in BAD_CONTRACTS]
    assert contracts["salaris"].null_count() == contracts["schaal"].null_count() == 0
    ((employee_id, status),) = built.employees.filter(mutatiedatum=BAD_AT).select("employee_id", "status").rows()
    assert (employee_id, status) == ("100201", "X")
    assert employee_id not in built.contracts["employee_id"]
    ((start, end),) = built.absences.filter(mutatiedatum=BAD_AT).select("startdatum", "einddatum").rows()
    assert end < start


def test_split_separates_the_added_rows() -> None:
    """The base part is the generated source, apart from the made-up names."""
    built = source.build_source()
    base, added = source.split_source(built)
    generated = generate()
    assert base.organisation_units.equals(generated.organisation_units)
    assert base.contracts.equals(generated.contracts)
    assert base.employees.drop("voornaam", "achternaam").equals(generated.employees.drop("voornaam", "achternaam"))
    assert (added.employees.height, added.contracts.height) == (1, len(BAD_CONTRACTS))
    assert added.absences.equals(built.absences)


def test_changes_are_newer() -> None:
    built, changes = source.build_source(), source.build_changes()
    assert changes.organisation_units.is_empty()
    (employee,) = changes.employees.to_dicts()
    (contract,) = changes.contracts.to_dicts()
    (absence,) = changes.absences.to_dicts()
    (old_employee,) = built.employees.filter(employee_id="100050").to_dicts()
    (old_contract,) = built.contracts.filter(contract_id="100050-1").to_dicts()
    assert {row["mutatiedatum"] for row in (employee, contract, absence)} == {CHANGED_AT}
    assert {k for k in employee if employee[k] != old_employee[k]} == {"achternaam", "mutatiedatum"}
    assert {k for k in contract if contract[k] != old_contract[k]} == {"salaris", "mutatiedatum"}
    assert contract["salaris"] % 1 == Decimal("0.37")
    assert absence["verzuim_id"] not in built.absences["verzuim_id"]


def test_secret_values_cover_both_bsn_forms() -> None:
    built = source.build_source()
    values = source.secret_values(built)
    with_zero = [bsn for bsn in built.employees["bsn"] if bsn.startswith("0")]
    assert with_zero
    assert {*with_zero, *(bsn[1:] for bsn in with_zero)} <= values.bsns
    assert all(bsn == bsn.strip() for bsn in values.bsns)


def test_secret_values_cover_both_builds() -> None:
    built, changes = source.build_source(), source.build_changes()
    values = source.secret_values(built, changes)
    assert set(built.employees["employee_id"]) <= values.employee_ids
    assert len(values.salaries) > len(source.secret_values(built).salaries)
    assert len(values.absences) == built.absences.height + 1
    assert changes.employees["achternaam"].item().strip() in values.names
    first = built.absences.row(0, named=True)
    assert values.absences[first["verzuim_id"]] == (first["startdatum"], first["einddatum"])
    assert all(re.fullmatch(r"\d+\.37", salary) for salary in values.salaries)


SECRETS = source.SecretValues(
    names=frozenset({"Vexobadolu"}),
    reasons=frozenset({"Rezqomifa"}),
    bsns=frozenset({"012345678", "12345678"}),
    employee_ids=frozenset({"100042", "100043"}),
    salaries=frozenset({"3456.37"}),
    absences={},
)
ALL_KINDS = {"naam": 1, "reden": 1, "bsn": 1, "persnr": 1, "salaris": 1}


@pytest.mark.parametrize(
    "text",
    [
        "100042-1", "nummer 100042.", "100042,100043", '"100042"', "x100042y", "12345678", "012345678",
        "VEXOBADOLU", "de vexobadolu's", "rezqomifa", "3456.37", "3456,37", "3456.370000000",
    ],
)  # fmt: skip
def test_scan_finds_a_leak(text: str) -> None:
    assert scan.find_values(text, SECRETS)


@pytest.mark.parametrize(
    "text",
    [
        "12:00:01.100042", "100042.5", "2100042", "1000421", "3456.00", "13456.37", "3456.371",
        "persnr_" + "100042" + "a" * 26, "hmac-sha256:ab100042cd", "bf338ab9-5755-4c18-8d87-fc100042b69b",
    ],
)  # fmt: skip
def test_scan_ignores_noise(text: str) -> None:
    assert scan.find_values(text, SECRETS) == {}


@pytest.mark.parametrize(
    "value",
    [
        memoryview(b"Vexobadolu"),
        b"Vexobadolu",
        ["Vexobadolu"],
        {"a": "Vexobadolu"},
        {"Vexobadolu": None},
        [{"a": (memoryview(b"Vexobadolu"),)}],
    ],
)
def test_binary_and_nested_values_are_read(value: object) -> None:
    """DuckLake keeps small tables as BYTEA in the catalog."""
    assert scan.find_values(scan.to_text(value), SECRETS) == {"naam": 1}


def test_frame_values_are_read() -> None:
    """Every column counts, also binary, decimal, nested and the column names."""
    frame = pl.DataFrame(
        {
            "raw": [b"Vexobadolu"],
            "salary": [Decimal("3456.370000000")],
            "nested": [{"bsn": "012345678", "ids": ["100042"]}],
            "Rezqomifa": [date(2026, 3, 2)],
        }
    )
    assert scan.find_values(scan.frame_text(frame), SECRETS) == ALL_KINDS


def test_truncated_pseudonym_is_not_removed() -> None:
    assert scan.find_values("persnr_100042", SECRETS) == {"persnr": 1}


def test_distinct_values_are_counted() -> None:
    """Other spellings of one value count once, and two personnel numbers count twice."""
    text = "Vexobadolu VEXOBADOLU 012345678 12345678 3456.37 3456,37 100042 100042 100043"
    assert scan.find_values(text, SECRETS) == {"naam": 1, "bsn": 1, "persnr": 2, "salaris": 1}


def test_decode_state_reads_dlt() -> None:
    state = json.dumps({"last_value": "Vexobadolu"})
    packed = base64.b64encode(zlib.compress(state.encode())).decode()
    assert scan.decode_state(packed) == state


@pytest.mark.parametrize("text", ["", "100041.", "12:00:01.", "persnr_" + "a" * 32])
def test_planted_values_are_found(text: str) -> None:
    """All five kinds are found, whatever the text ends with."""
    planted = scan.plant(text, SECRETS)
    assert planted.startswith(text)
    assert scan.find_values(planted, SECRETS) == ALL_KINDS


@pytest.mark.parametrize(
    ("start", "end", "real_end", "expected"),
    [
        (date(2026, 3, 2), date(2026, 4, 1), date(2026, 3, 13), 1),
        (date(2026, 4, 1), date(2026, 3, 13), date(2026, 3, 13), 1),
        (date(2026, 3, 2), date(2026, 3, 13), date(2026, 3, 13), 1),
        (date(2026, 4, 1), date(2026, 4, 2), date(2026, 3, 13), 0),
        (date(2026, 4, 1), None, None, 0),
    ],
)
def test_one_equal_date_is_a_leak(start: date, end: date | None, real_end: date | None, expected: int) -> None:
    """A row counts once, and two empty end dates are not equal."""
    real = {"V-1": (date(2026, 3, 2), real_end)}
    assert scan.count_real_dates([("V-1", start, end)], real) == expected


def test_unknown_absence_row_stops() -> None:
    with pytest.raises(KeyError):
        scan.count_real_dates([("V-2", date(2026, 3, 2), None)], {})


def test_result_holds_no_value() -> None:
    result = str(scan.find_values(scan.plant("", SECRETS), SECRETS)).casefold()
    values = (SECRETS.names, SECRETS.reasons, SECRETS.bsns, SECRETS.employee_ids, SECRETS.salaries)
    assert not [value for kind in values for value in kind if value.casefold() in result]


NEWEST = MUTATED + timedelta(days=2)
NEWER_ABSENCE = {**ABSENCE, "verzuim_id": "V-0004", "mutatiedatum": NEWEST + timedelta(days=1)}
FAKE_PAGE_ROWS = 2

type Rows = list[dict[str, object]]
type Treat = Callable[[str, Rows], Rows]


def treat_with_fake_hmac(table: str, rows: Rows) -> Rows:
    return treatment.treat_page(table, rows, fake_hmac)


def fail_on(failing_table: str) -> Treat:
    """Treat every table, but let the HMAC fail for ``failing_table``."""

    def failing(_values: list[str]) -> list[bytes]:
        reason = "sealed"
        raise treatment.HmacError(reason, ())

    def treat(table: str, rows: Rows) -> Rows:
        return treatment.treat_page(table, rows, failing if table == failing_table else fake_hmac)

    return treat


class Lake:
    """A DuckDB destination, with a source in memory that records the cursor of each read."""

    def __init__(self, path: Path) -> None:
        """Fill the source with one row per table, and three absences."""
        self.path = path / "lake.duckdb"
        self.workdir = path / "work"
        self.rows: dict[str, Rows] = {
            "organisation_unit": [dict(ORG_UNIT)],
            "employee": [dict(EMPLOYEE)],
            "contract": [{**CONTRACT, "einddatum": date(2027, 1, 1)}],
            "verzuim": [
                {**ABSENCE, "verzuim_id": f"V-000{n + 1}", "bsn": "012345678", "mutatiedatum": MUTATED + timedelta(n)}
                for n in range(3)
            ],
        }
        self.last_values: dict[str, list[datetime | None]] = {table: [] for table in self.rows}

    def read(self, table: str, last_value: datetime | None) -> Iterator[Rows]:
        """Yield the rows newer than the cursor in small pages, newest first, as Postgres gives no order."""
        self.last_values[table].append(last_value)
        newer = [dict(r) for r in self.rows[table] if last_value is None or r["mutatiedatum"] > last_value][::-1]
        for start in range(0, len(newer), FAKE_PAGE_ROWS):
            yield newer[start : start + FAKE_PAGE_ROWS]

    def ingest(self, treat: Treat = treat_with_fake_hmac, run: str = "pseudo", workdir: Path | None = None) -> None:
        """Load with a new pipeline object, as a new runner process does."""
        destination = dlt.destinations.duckdb(str(self.path))
        pipeline = spike_ingest.make_pipeline(run, destination, workdir or self.workdir)
        spike_ingest.ingest(pipeline, self.read, treat)

    def query(self, sql: str) -> list[tuple]:
        """Return the rows of a query on the lake."""
        with duckdb.connect(str(self.path)) as conn:
            return conn.execute(sql).fetchall()

    def count(self, table: str) -> int:
        """Count the rows of a bronze table."""
        ((rows,),) = self.query(f"SELECT count(*) FROM bronze.{table}")
        return rows

    def columns(self, table: str) -> set[str]:
        """Return the source columns of a bronze table."""
        found = self.query(f"SELECT column_name FROM (DESCRIBE bronze.{table})")
        return {name for (name,) in found if not name.startswith("_dlt")}

    def states(self) -> list[str]:
        """Return the dlt states in bronze and in the work directory."""
        stored = [scan.decode_state(state) for (state,) in self.query("SELECT state FROM bronze._dlt_pipeline_state")]
        return [*stored, *places.workdir_states(self.workdir)]

    def tables(self) -> list[tuple]:
        """Return the schema and name of every table in the lake."""
        return self.query("SELECT table_schema, table_name FROM information_schema.tables")


@pytest.fixture
def lake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lake:
    """A lake without dlt telemetry and with all dlt files in ``tmp_path``."""
    monkeypatch.setenv("RUNTIME__DLTHUB_TELEMETRY", "false")
    monkeypatch.setenv("DLT_DATA_DIR", str(tmp_path / "dlt"))
    return Lake(tmp_path)


def test_cursor_uses_the_real_date(lake: Lake) -> None:
    """A shifted ``mutatiedatum`` skips no rows and loads none twice."""
    lake.ingest()
    lake.ingest()
    assert lake.count("hr_verzuim") == 3
    lake.rows["verzuim"].append(NEWER_ABSENCE)
    lake.ingest()
    assert lake.count("hr_verzuim") == 4
    assert lake.last_values["verzuim"] == [None, NEWEST, NEWEST]
    loaded = {value for (value,) in lake.query("SELECT mutatiedatum FROM bronze.hr_verzuim")}
    assert not loaded & {row["mutatiedatum"] for row in lake.rows["verzuim"]}


def test_state_holds_no_hash(lake: Lake) -> None:
    """Every state of two treated loads holds the cursor, and nothing that comes from the rest of a row."""
    lake.ingest()
    lake.rows["verzuim"].append(NEWER_ABSENCE)
    lake.ingest()
    assert len(lake.query("SELECT state FROM bronze._dlt_pipeline_state")) == 2
    assert {hashes for state in lake.states() for hashes in re.findall(r'"unique_hashes": ?(\[.*?\])', state)} == {"[]"}
    assert checks.judge_states(lake.states()) == (True, "0 row hashes in 16 cursors")


def test_changed_row_loads_once(lake: Lake) -> None:
    """A new version of an employee loads in the next load, and not again in the load after that."""
    lake.ingest()
    lake.rows["employee"] = [{**EMPLOYEE, "achternaam": "Kwartel", "mutatiedatum": NEWEST}]
    lake.ingest()
    assert [lake.count(f"hr_{table}") for table in source.TABLES] == [1, 2, 1, 3]
    lake.ingest()
    assert [lake.count(f"hr_{table}") for table in source.TABLES] == [1, 2, 1, 3]


def test_default_cursor_reveals_a_number(lake: Lake, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the default range of dlt, a reader of bronze finds the manager without a key. The check fails then."""
    monkeypatch.setattr(spike_ingest, "CURSOR_RANGE", "closed")
    lake.ingest()
    assert checks.judge_states(lake.states()) == (False, "8 row hashes in 8 cursors")
    names = sorted(lake.columns("hr_organisation_unit"))
    ((*values,),) = lake.query(f"SELECT {', '.join(names)} FROM bronze.hr_organisation_unit")
    readable = dict(zip(names, values, strict=True))
    assert readable["leidinggevende_id"].startswith("persnr_")
    state = "".join(lake.states())
    numbers = [str(number) for number in range(100_000, 100_100)]
    assert [n for n in numbers if digest_dedup_value({**readable, "leidinggevende_id": n}) in state] == ["100042"]


def test_only_treated_tables_reach_bronze(lake: Lake) -> None:
    """The reading resources are not loaded, and no source value is in the loaded rows."""
    lake.ingest()
    names = {name for _, name in lake.tables() if not name.startswith("_dlt")}
    assert names == {f"hr_{table}" for table in source.TABLES}
    assert "reden" not in lake.columns("hr_verzuim")
    assert all(bsn.startswith("bsn_") for (bsn,) in lake.query("SELECT bsn FROM bronze.hr_verzuim"))


def test_failure_in_a_later_table_loads_nothing(lake: Lake) -> None:
    """OpenBao fails for the last table. The next load still gets every row."""
    with pytest.raises(PipelineStepFailed) as error:
        lake.ingest(treat=fail_on("verzuim"))
    assert lake.tables() == []
    shown = "".join(traceback.format_exception(error.value))
    assert "HMAC failed" in str(error.value)
    assert not [value for value in ("012345678", "kwibbelgriep", "Zorvik") if value in shown]
    lake.ingest()
    assert [lake.count(f"hr_{table}") for table in source.TABLES] == [1, 1, 1, 3]


def test_untreated_load_keeps_every_column(lake: Lake) -> None:
    lake.ingest(treat=spike_ingest.keep_page, run="bron")
    for table in source.TABLES:
        assert lake.columns(f"hr_{table}") == set(lake.rows[table][0])
    assert lake.query("SELECT DISTINCT bsn FROM bronze.hr_verzuim") == [("012345678",)]


def test_runs_have_their_own_state(lake: Lake, tmp_path: Path) -> None:
    """Two runs in two work directories both read from the start."""
    lake.ingest(run="bron", treat=spike_ingest.keep_page, workdir=tmp_path / "bron")
    lake.ingest(run="pseudo", workdir=tmp_path / "pseudo")
    assert lake.last_values["verzuim"] == [None, None]


LAYERS = ("bronze", "silver", "quarantine", "gold", "ods")
BRONZE_NUMBER = pl.Decimal(38, 9)
UTC_TIME = pl.Datetime("us", "UTC")

type Tables = dict[str, pl.DataFrame]


def bronze_of(treat: Treat, *loads: source.SpikeSource) -> Tables:
    """Load the sources one after the other, and return the tables as DuckLake returns them.

    A number is a wide decimal, a time has the zone of the session, and a column without any value does not exist.
    """
    bronze = {}
    for table, *frames in zip(source.TABLES, *loads, strict=True):
        rows = [
            {**row, "_dlt_load_id": f"load-{load}", "_dlt_id": f"{table}-{load}-{number}"}
            for load, frame in enumerate(frames)
            for number, row in enumerate(treat(table, frame.to_dicts()))
        ]
        frame = pl.DataFrame(rows, infer_schema_length=None)
        numbers = [name for name in ("fte", "salaris") if name in frame.columns]
        bronze[f"hr_{table}"] = frame.select(
            column.name for column in frame if column.null_count() < frame.height
        ).with_columns(
            pl.col(numbers).cast(BRONZE_NUMBER), pl.col("mutatiedatum").dt.convert_time_zone("Europe/Amsterdam")
        )
    return bronze


def chain_of(treat: Treat, *loads: source.SpikeSource) -> Tables:
    """Run the whole chain and return each table as ``<layer>.<table>``. Without ``loads``, load the source once."""
    bronze = bronze_of(treat, *(loads or (source.build_source(),)))
    silver = chain.build_silver(bronze)
    gold = chain.build_gold(silver, REFERENCE_DATE)
    layers = (bronze, silver, chain.build_quarantine(silver, "run-1"), gold, chain.ods_rows(gold))
    return {
        f"{layer}.{name}": frame for layer, tables in zip(LAYERS, layers, strict=True) for name, frame in tables.items()
    }


def rejections(tables: Tables) -> dict[str, dict[str, int]]:
    """Count the rejected rows per table and rule."""
    return {
        name: dict(frame.group_by("rejection_rule").len().sort("rejection_rule").rows())
        for name, frame in tables.items()
        if name.endswith("_rejected")
    }


def unit_sizes(employees: pl.DataFrame) -> dict[str | None, int]:
    """Count the current employees per primary unit."""
    return dict(employees.filter("is_current").group_by("primary_org_unit_id").len().rows())


BOTH_TREATMENTS = pytest.mark.parametrize(
    "treat", [spike_ingest.keep_page, treat_with_fake_hmac], ids=["bron", "pseudo"]
)


def test_pseudonyms_change_no_counts() -> None:
    plain, pseudo = chain_of(spike_ingest.keep_page), chain_of(treat_with_fake_hmac)
    assert {k: v.height for k, v in plain.items()} == {k: v.height for k, v in pseudo.items()}
    assert rejections(plain) == rejections(pseudo)


@BOTH_TREATMENTS
def test_rejections_follow_the_planted_rows(treat: Treat) -> None:
    """Each planted bad row is rejected by its own rule, and reaches the quarantine."""
    tables = chain_of(treat)
    assert rejections(tables) == {
        "silver.hr_person_rejected": {"status_unknown": 1},
        "silver.hr_organisation_rejected": {},
        "silver.hr_employment_rejected": {"cost_centre_unknown": 1, "end_before_start": 1, "fte_missing": 1},
        "silver.hr_absence_rejected": {"end_before_start": 1},
    }
    quarantined = {name: frame.height for name, frame in tables.items() if name.startswith("quarantine.")}
    assert quarantined == {
        "quarantine.hr_person": 1,
        "quarantine.hr_organisation": 0,
        "quarantine.hr_employment": 3,
        "quarantine.hr_absence": 1,
    }
    assert tables["quarantine.hr_absence"]["run_id"].to_list() == ["run-1"]


@BOTH_TREATMENTS
def test_absences_join_on_the_bsn(treat: Treat) -> None:
    """Also a BSN with spaces or without its leading zero finds its employee."""
    built = source.build_source()
    valid = built.absences.filter(pl.col("mutatiedatum") != BAD_AT)
    wanted = {bsn.strip().zfill(9) for bsn in valid["bsn"]}
    absences = chain_of(treat, built)["gold.hr_absence"]
    assert absences.height == valid.height
    assert absences["employee_id"].null_count() == 0
    assert absences["employee_id"].n_unique() == len(wanted)


def test_absence_belongs_to_the_right_person() -> None:
    built = source.build_source()
    bsn_of = dict(built.employees.select("employee_id", "bsn").rows())
    absences = chain_of(spike_ingest.keep_page, built)["gold.hr_absence"]
    assert all(bsn_of[employee_id] == bsn for employee_id, bsn in absences.select("employee_id", "bsn").rows())


def test_primary_unit_stays_equal() -> None:
    """With an equal fte and start date, the contract number still chooses the same primary unit."""
    built = source.build_source()
    tied = built._replace(contracts=built.contracts.with_columns(pl.lit(0.5).alias("fte")))
    plain, pseudo = chain_of(spike_ingest.keep_page, tied), chain_of(treat_with_fake_hmac, tied)
    assert unit_sizes(plain["gold.hr_employee"]) == unit_sizes(pseudo["gold.hr_employee"])


def test_untreated_chain_shows_the_values() -> None:
    """Every layer holds all five kinds, otherwise finding none after the treatment proves nothing."""
    secrets = source.secret_values(source.build_source())
    tables = chain_of(spike_ingest.keep_page)
    for layer in LAYERS:
        text = "\n".join(scan.frame_text(frame) for name, frame in tables.items() if name.startswith(f"{layer}."))
        assert set(scan.find_values(text, secrets)) == set(ALL_KINDS), layer


def test_treated_chain_shows_none() -> None:
    secrets = source.secret_values(source.build_source())
    tables = chain_of(treat_with_fake_hmac)
    found = {name: scan.find_values(scan.frame_text(frame), secrets) for name, frame in tables.items()}
    assert found == {name: {} for name in tables}


def changed_source() -> source.SpikeSource:
    """Build the later version of employee 100050 and contract 100050-1, with another BSN, scale and salary."""
    changes = source.build_changes()
    return changes._replace(
        employees=changes.employees.with_columns(pl.lit("900000001").alias("bsn")),
        contracts=changes.contracts.with_columns(
            pl.lit("S9").alias("schaal"), pl.lit(Decimal("9999.37")).cast(pl.Decimal(10, 2)).alias("salaris")
        ),
    )


def test_new_version_keeps_the_bsn() -> None:
    """Each version of a person and of a contract has the values of its own source row."""
    built = source.build_source()
    (old_person,) = built.employees.filter(employee_id="100050").to_dicts()
    (old_contract,) = built.contracts.filter(contract_id="100050-1").to_dicts()
    tables = chain_of(spike_ingest.keep_page, built, changed_source())
    persons = tables["gold.hr_employee"].filter(employee_id="100050").sort("valid_from")
    assert persons.select("bsn", "is_current").rows() == [(old_person["bsn"], False), ("900000001", True)]
    contracts = tables["gold.hr_contract"].filter(contract_id="100050-1").sort("valid_from")
    assert contracts.select("scale", "salary", "is_current").rows() == [
        (old_contract["schaal"], old_contract["salaris"], False),
        ("S9", Decimal("9999.37"), True),
    ]


def test_same_moment_gives_one_version() -> None:
    """Of two rows with one ``mutatiedatum``, Gold keeps the last load, with the values of that row."""
    first, last = source.build_changes(), changed_source()
    tables = chain_of(spike_ingest.keep_page, source.build_source(), first, last)
    persons = tables["gold.hr_employee"].filter(employee_id="100050").sort("valid_from")
    contracts = tables["gold.hr_contract"].filter(contract_id="100050-1").sort("valid_from")
    absences = tables["gold.hr_absence"].filter(absence_id=first.absences["verzuim_id"].item())
    assert (persons.height, contracts.height, absences.height) == (2, 2, 1)
    assert persons["bsn"][-1] == "900000001"
    assert contracts["salary"][-1] == Decimal("9999.37")


@BOTH_TREATMENTS
def test_added_columns_have_fixed_types(treat: Treat) -> None:
    """The ODS makes its columns from these types, also when Bronze has no ``reden``."""
    tables = chain_of(treat)
    assert dict(tables["gold.hr_absence"].schema) == {
        "absence_id": pl.String,
        "employee_id": pl.String,
        "bsn": pl.String,
        "start_date": pl.Date,
        "end_date": pl.Date,
        "reason": pl.String,
        "modified_at": UTC_TIME,
        "valid_from": UTC_TIME,
        "valid_to": UTC_TIME,
        "is_current": pl.Boolean,
    }
    assert tables["gold.hr_employee"].schema["bsn"] == pl.String
    assert tables["gold.hr_contract"].schema["scale"] == pl.String
    assert tables["gold.hr_contract"].schema["salary"] == pl.Decimal(10, 2)


def test_absent_bronze_columns_stay_empty() -> None:
    """Bronze has no ``einddatum`` when all absences are open, and no ``reden`` after the treatment."""
    built = source.build_source()
    still_open = built._replace(absences=built.absences.filter(pl.col("einddatum").is_null()))
    assert not {"einddatum", "reden"} & set(bronze_of(treat_with_fake_hmac, still_open)["hr_verzuim"].columns)
    absences = chain_of(treat_with_fake_hmac, still_open)["gold.hr_absence"]
    assert absences.select("end_date", "reason").null_count().row(0) == (14, 14)
    assert (absences.height, absences.schema["end_date"]) == (14, pl.Date)


def test_ods_holds_only_current_versions() -> None:
    """The ODS has one row per key, as its primary key demands, without the validity interval."""
    tables = chain_of(spike_ingest.keep_page, source.build_source(), changed_source())
    for name, table in chain.ODS_TABLES.items():
        rows = tables[f"ods.{name}"]
        assert table.name == name
        assert rows[table.key].is_unique().all()
        assert not {"valid_from", "valid_to", "is_current"} & set(rows.columns)
    assert tables["ods.hr_employee"].filter(employee_id="100050")["bsn"].to_list() == ["900000001"]


PERSONS = pl.DataFrame({"bsn": ["012345678", None]})


def split_absence(changes: Mapping[str, object]) -> tuple[Rows, Rows]:
    """Clean one absence and return its valid and its rejected rows."""
    row = {**ABSENCE, "_dlt_load_id": "load-0", "_dlt_id": "row-0", **changes}
    schema = {"bsn": pl.String, "einddatum": pl.Date}
    split = chain.clean_absences(pl.DataFrame([row], schema_overrides=schema), PERSONS)
    return split.valid.to_dicts(), split.rejected.to_dicts()


@pytest.mark.parametrize("bsn", ["012345679", "", "  ", None])
def test_unknown_bsn_is_rejected(bsn: str | None) -> None:
    """An empty BSN does not match a person without a BSN. The row keeps its source values."""
    valid, (rejected,) = split_absence({"bsn": bsn})
    assert valid == []
    assert rejected["rejection_rule"] == "bsn_unknown"
    assert (rejected["bsn"], rejected["reden"]) == (bsn, "kwibbelgriep")


def test_absence_ending_early_is_rejected() -> None:
    valid, (rejected,) = split_absence({"einddatum": date(2026, 3, 1)})
    assert valid == []
    assert rejected["rejection_rule"] == "end_before_start"


def test_unknown_bsn_goes_before_early_end() -> None:
    _, (rejected,) = split_absence({"bsn": "012345679", "einddatum": date(2026, 3, 1)})
    assert rejected["rejection_rule"] == "bsn_unknown"


@pytest.mark.parametrize("end", [date(2026, 3, 2), None])
def test_short_or_open_absence_is_valid(end: date | None) -> None:
    """An absence of one day or without an end date is valid, and gets a clean BSN."""
    (valid,), rejected = split_absence({"bsn": " 12345678 ", "einddatum": end})
    assert rejected == []
    assert (valid["bsn"], valid["end_date"]) == ("012345678", end)


def test_blank_bsns_do_not_match() -> None:
    """Employees without a BSN do not get the absences without a BSN."""
    built = source.build_source()
    blank = pl.when(pl.int_range(pl.len()) < 2).then(pl.lit("  ")).otherwise("bsn").alias("bsn")
    absences = built.absences.filter(pl.col("mutatiedatum") != BAD_AT).with_columns(blank)
    tables = chain_of(
        spike_ingest.keep_page, built._replace(employees=built.employees.with_columns(blank), absences=absences)
    )
    assert tables["gold.hr_employee"]["bsn"].null_count() == 2
    rejected = tables["silver.hr_absence_rejected"].filter(bsn="  ")
    assert rejected["rejection_rule"].to_list() == ["bsn_unknown", "bsn_unknown"]


def test_shared_bsn_stops() -> None:
    """A BSN of two employees would give an absence twice."""
    built = source.build_source()
    shared = built.employees["bsn"][0]
    employees = built.employees.with_columns(pl.lit(shared).alias("bsn"))
    absences = built.absences.head(1)
    with pytest.raises(pl.exceptions.ComputeError) as error:
        chain_of(spike_ingest.keep_page, built._replace(employees=employees, absences=absences))
    assert shared not in str(error.value)


class FakeOds:
    """Runs the queries of the API on ODS frames in DuckDB, which reads the same SQL as Postgres."""

    def __init__(self, tables: Tables) -> None:
        """Store the ODS frames by table name."""
        self.tables = tables

    def frame(self, query: str, params: Mapping[str, object]) -> pl.DataFrame:
        """Run a query with ``%(name)s`` parameters, and build the frame as ``OdsReader`` does."""
        with duckdb.connect() as conn:
            for name, rows in self.tables.items():
                conn.register(name, rows.to_arrow())
            found = conn.execute(re.sub(r"%\((\w+)\)s", r"$\1", query), dict(params))
            names = [column[0] for column in found.description]
            return pl.DataFrame(found.fetchall(), schema=names, orient="row", infer_schema_length=None)


def get(app: FastAPI, path: str, params: Mapping[str, int]) -> httpx.Response:
    """Send one request to the app in this process."""

    async def run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            return await client.get(path, params=params)

    return anyio.run(run)


def api_of(treat: Treat) -> FastAPI:
    """Build the API on the ODS rows of one chain."""
    tables = chain_of(treat)
    ods = {name.removeprefix("ods."): frame for name, frame in tables.items() if name.startswith("ods.")}
    return spike_api.create_app(FakeOds(ods))


def all_pages(app: FastAPI, path: str, page_size: int) -> list[Rows]:
    """Follow ``has_next`` from page 1 and return the rows of each page."""
    pages: list[Rows] = []
    more = True
    while more:
        response = get(app, path, {"page": len(pages) + 1, "page_size": page_size})
        assert response.status_code == 200
        body = response.json()
        assert body["page"] == len(pages) + 1
        pages.append(body["items"])
        more = body["has_next"]
    return pages


@pytest.mark.parametrize(
    ("path", "key", "page_size", "sizes"),
    [
        ("/persons", "employee_id", 100, [100, 100]),
        ("/persons", "employee_id", 90, [90, 90, 20]),
        ("/absences", "absence_id", 50, [50, 50, 20]),
    ],
)
def test_api_pages_through_all_rows(path: str, key: str, page_size: int, sizes: list[int]) -> None:
    """Every row occurs once, and a full last page has no next page."""
    pages = all_pages(api_of(spike_ingest.keep_page), path, page_size)
    assert [len(page) for page in pages] == sizes
    assert len({row[key] for page in pages for row in page}) == sum(sizes)


def test_api_rows_have_the_agreed_fields() -> None:
    app = api_of(spike_ingest.keep_page)
    persons = [row for page in all_pages(app, "/persons", 100) for row in page]
    (absences, *_) = all_pages(app, "/absences", 100)
    assert set(persons[0]) == {
        "employee_id", "given_name", "surname_prefix", "surname", "display_name", "bsn", "contracts"}  # fmt: skip
    assert set(absences[0]) == {"absence_id", "employee_id", "bsn", "start_date", "end_date", "reason"}
    contracts = [(row["employee_id"], contract) for row in persons for contract in row["contracts"]]
    assert len(contracts) == 212
    assert all(set(contract) == {"contract_id", "scale", "salary"} for _, contract in contracts)
    assert all(contract["contract_id"].startswith(f"{employee_id}-") for employee_id, contract in contracts)


@pytest.mark.parametrize(
    ("treat", "kinds"),
    [(spike_ingest.keep_page, set(ALL_KINDS)), (treat_with_fake_hmac, set())],
    ids=["bron", "pseudo"],
)
def test_api_shows_values_only_untreated(treat: Treat, kinds: set[str]) -> None:
    app = api_of(treat)
    text = json.dumps([all_pages(app, path, 100) for path in ("/persons", "/absences")])
    assert set(scan.find_values(text, source.secret_values(source.build_source()))) == kinds


def test_page_after_the_last_is_empty() -> None:
    response = get(api_of(spike_ingest.keep_page), "/persons", {"page": 9, "page_size": 100})
    assert response.json() == {"items": [], "page": 9, "has_next": False}


@pytest.mark.parametrize("params", [{"page": 0}, {"page_size": 0}, {"page_size": 101}])
def test_api_refuses_other_pages(params: dict[str, int]) -> None:
    app = spike_api.create_app(FakeOds({}))
    assert [get(app, path, params).status_code for path in ("/persons", "/absences")] == [422, 422]


def compose() -> dict[str, dict]:
    """Load the Compose file of the spike."""
    return yaml.safe_load((SPIKE / "compose.yml").read_text())


def vault_config(name: str) -> str:
    """Return the text of the OpenBao configuration of one vault."""
    return (SPIKE / name / "config.hcl").read_text()


def recipe(name: str) -> str:
    """Return the text of a just recipe, from its header to the first empty line."""
    match = re.search(rf"^{re.escape(name)}[ :].*?(?=\n\s*\n|\Z)", JUSTFILE.read_text(), re.MULTILINE | re.DOTALL)
    assert match, f"recipe {name} not found"
    return match[0]


def test_compose_project_is_separate() -> None:
    """The spike runs as its own Compose project, apart from the demo stack."""
    assert compose()["name"] == "srdp-openbao-spike"


def test_compose_publishes_no_ports() -> None:
    assert [name for name, service in compose()["services"].items() if "ports" in service] == []


def test_services_set_no_new_privileges() -> None:
    services = compose()["services"]
    assert [n for n, s in services.items() if "no-new-privileges:true" not in s.get("security_opt", [])] == []


@pytest.mark.parametrize("name", ["kluis", "klantkluis"])
def test_vaults_drop_all_capabilities(name: str) -> None:
    assert compose()["services"][name]["cap_drop"] == ["ALL"]


def test_vault_is_unsealed_by_the_customer_vault() -> None:
    assert re.search(r'seal "transit" \{\s+address\s+= "http://klantkluis:8200"', vault_config("kluis"))
    assert not re.search(r"^seal", vault_config("klantkluis"), re.MULTILINE)


def test_config_holds_no_token() -> None:
    """The configurations name no credential, and Compose takes each one from the secret file."""
    assert not re.search("token|password|secret", vault_config("kluis") + vault_config("klantkluis"), re.IGNORECASE)
    values = {
        str(value)
        for service in compose()["services"].values()
        for name, value in service.get("environment", {}).items()
        if re.search("TOKEN|PASSWORD|KEY|ACCESSOR", name)
    }
    assert values
    assert [value for value in values if not re.fullmatch(r"\$\{OPENBAO_SPIKE_\w+:[-?]\}", value)] == []


def test_runner_gets_every_setting() -> None:
    """Each field of the settings has a variable in the runner."""
    environment = compose()["services"]["runner"]["environment"]
    wanted = {f"OPENBAO_SPIKE_{name.upper()}" for name in settings.SpikeSettings.model_fields}
    assert {name for name in environment if name.startswith("OPENBAO_SPIKE_")} == wanted


def test_runner_gets_only_the_secrets_it_reads() -> None:
    """The recovery key stays in the secret file, because no phase needs it."""
    code = "".join(path.read_text() for path in RUNNER.glob("*.py"))
    unread = {name for name in settings.SpikeSettings.model_fields if f'required("{name}")' not in code}
    assert unread == {"pg_password"}
    assert "RECOVERY" not in (SPIKE / "compose.yml").read_text()


def test_run_starts_from_empty_volumes() -> None:
    body = recipe("spike-openbao-run")
    assert body.index("down -v --remove-orphans") < body.index("up -d")


def test_runner_has_the_user_of_openbao() -> None:
    """Podman gives an empty volume to the user of each container that mounts it, and ``kluis`` writes ``audit``."""
    services = compose()["services"]
    assert "user" not in services["kluis"]
    assert services["runner"]["user"] == "1000:1000"


def test_secret_file_is_private() -> None:
    body = recipe("_spike-openbao-secret")
    assert body.index("umask 077") < body.index("OPENBAO_SPIKE_PG_PASSWORD")


def test_down_removes_the_secret_file() -> None:
    body = recipe("spike-openbao-down")
    assert "rm -f {{quote(spike_openbao_secrets)}}" in body
    assert "rm -rf .data/openbao-spike" in body
    assert body.index("down -v --remove-orphans") < body.index("rm -f")


def result_lines(caplog: pytest.LogCaptureFixture) -> dict[str, dict]:
    """Return the logged RESULT lines by name."""
    lines = [json.loads(m.removeprefix("RESULT ")) for m in caplog.messages if m.startswith("RESULT ")]
    return {line["name"]: line for line in lines}


@pytest.mark.parametrize(("outcome", "passed"), [("ok", True), ("measured", True), ("fails", False)])
def test_record_returns_false_on_failure(caplog: pytest.LogCaptureFixture, outcome: str, *, passed: bool) -> None:
    with caplog.at_level(logging.INFO):
        assert results_log.record("load", "pairs", outcome, {"rows": 3}) is passed
    assert result_lines(caplog) == {
        "pairs": {"phase": "load", "name": "pairs", "outcome": outcome, "detail": {"rows": 3}}
    }


def health_client(monkeypatch: pytest.MonkeyPatch, *answers: int | None) -> httpx.Client:
    """Answer each health request with the next status, or refuse the connection for ``None``."""
    monkeypatch.setattr(vault.time, "sleep", lambda _seconds: None)
    waiting = iter(answers)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/sys/health"
        status = next(waiting)
        if status is None:
            message = "refused"
            raise httpx.ConnectError(message, request=request)
        return httpx.Response(status, json={})

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://kluis:8200/v1/")


def test_wait_until_listening_accepts_a_sealed_vault(monkeypatch: pytest.MonkeyPatch) -> None:
    assert vault.wait_until_listening(health_client(monkeypatch, None, 503))


def test_wait_until_open_needs_an_active_vault(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sealed and standby are not enough."""
    http = health_client(monkeypatch, None, 503, 429, 200)
    assert vault.wait_until_open(http)
    with pytest.raises(StopIteration):
        http.get("sys/health")


def test_waiting_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not vault.wait_until_listening(health_client(monkeypatch, None), seconds=0)
    assert not vault.wait_until_open(health_client(monkeypatch, 503), seconds=0)


def test_reply_repr_hides_the_body() -> None:
    assert "hunter2" not in repr(vault.Reply(200, b'{"root_token": "hunter2"}'))


class FakeVault:
    """An OpenBao that starts uninitialised, records its requests and opens after ``opens_at``."""

    def __init__(self, opens_at: str, replies: Mapping[str, dict[str, object]]) -> None:
        """Answer the paths of ``replies`` with their body, and every other write with status 204."""
        self.opens_at = opens_at
        self.replies = replies
        self.calls: dict[str, dict] = {}

    def client(self) -> httpx.Client:
        """Return a client that talks to this vault."""
        return httpx.Client(transport=httpx.MockTransport(self), base_url="http://vault:8200/v1/")

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer one request."""
        path = request.url.path.removeprefix("/v1/")
        if path == "sys/health":
            return httpx.Response(200 if self.opens_at in self.calls else 501, json={})
        self.calls[path] = json.loads(request.content)
        return httpx.Response(200, json=self.replies[path]) if path in self.replies else httpx.Response(204)


CREATED_TOKEN = {"auth": {"client_token": "s.created", "accessor": "created-accessor"}}


def test_customer_vault_gives_a_seal_token() -> None:
    fake = FakeVault(
        "sys/unseal",
        {
            "sys/init": {"keys_base64": ["unseal"], "root_token": "s.root"},
            "sys/unseal": {"sealed": False},
            "auth/token/create-orphan": CREATED_TOKEN,
        },
    )
    assert vault.init_klant(fake.client()) == {
        "KLANT_TOKEN": "s.root",
        "KLANT_UNSEAL_KEY": "unseal",
        "SEAL_TOKEN": "s.created",
        "SEAL_ACCESSOR": "created-accessor",
    }
    assert fake.calls["sys/init"] == {"secret_shares": 1, "secret_threshold": 1}
    assert fake.calls["sys/unseal"] == {"key": "unseal"}
    assert fake.calls["auth/token/create-orphan"]["period"] == "24h"
    assert "transit/keys/ontsluit" in fake.calls
    (policy,) = fake.calls["auth/token/create-orphan"]["policies"]
    assert fake.calls[f"sys/policies/acl/{policy}"] == {"policy": vault.SEAL_POLICY}


def test_vault_gives_a_pipeline_token() -> None:
    """The pipeline token has one policy, and not the default one."""
    fake = FakeVault(
        "sys/init",
        {
            "sys/init": {"recovery_keys_base64": ["recovery"], "root_token": "s.root"},
            "auth/token/create-orphan": CREATED_TOKEN,
        },
    )
    assert vault.init_kluis(fake.client()) == {
        "KLUIS_TOKEN": "s.root",
        "KLUIS_RECOVERY_KEY": "recovery",
        "PIPELINE_TOKEN": "s.created",
    }
    assert fake.calls["sys/init"] == {"recovery_shares": 1, "recovery_threshold": 1}
    assert fake.calls["transit/keys/hr-pseudoniem"] == {"type": "hmac", "key_size": 32}
    token = fake.calls["auth/token/create-orphan"]
    assert token["no_default_policy"] is True
    (policy,) = token["policies"]
    assert fake.calls[f"sys/policies/acl/{policy}"] == {"policy": vault.PIPELINE_POLICY}


def test_init_stops_when_the_vault_stays_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Raft gets no leader, so the phase stops before it writes a key."""
    monkeypatch.setattr(vault, "wait_until_open", lambda _http: False)
    fake = FakeVault("never", {"sys/init": {"recovery_keys_base64": ["recovery"], "root_token": "s.root"}})
    with pytest.raises(vault.VaultError, match="not open"):
        vault.init_kluis(fake.client())
    assert list(fake.calls) == ["sys/init"]


def test_refusal_names_no_secret() -> None:
    """The error has the path and the status, and not the reply."""
    reply = httpx.Response(400, json={"errors": ["hunter2"]})
    http = httpx.Client(transport=httpx.MockTransport(replying(reply)), base_url="http://kluis:8200/v1/")
    with pytest.raises(vault.VaultError, match=r"sys/init: HTTP 400") as error:
        vault.init_kluis(http)
    assert "hunter2" not in "".join(traceback.format_exception(error.value))


def test_odd_reply_names_no_secret() -> None:
    """A reply without the expected fields does not show the fields that it has."""
    reply = httpx.Response(200, json={"root_token": "hunter2"})
    http = httpx.Client(transport=httpx.MockTransport(replying(reply)), base_url="http://kluis:8200/v1/")
    with pytest.raises(ValueError, match="recovery_keys_base64") as error:
        vault.init_kluis(http)
    assert "hunter2" not in "".join(traceback.format_exception(error.value))


def test_init_prints_only_assignments(capsys: pytest.CaptureFixture[str]) -> None:
    """Stdout goes to the secret file, so any other line breaks that file."""
    spike.print_secrets({"KLUIS_TOKEN": "hunter2"})
    assert capsys.readouterr().out == "OPENBAO_SPIKE_KLUIS_TOKEN=hunter2\n"


def test_policies_give_only_the_needed_paths() -> None:
    assert re.findall(r'path "([^"]+)"', vault.PIPELINE_POLICY) == ["transit/hmac/hr-pseudoniem"]
    assert re.findall(r'path "([^"]+)"', vault.SEAL_POLICY) == ["transit/encrypt/ontsluit", "transit/decrypt/ontsluit"]
    assert set(re.findall(r"capabilities = (\[.*?\])", vault.PIPELINE_POLICY + vault.SEAL_POLICY)) == {'["update"]'}


def spike_settings(**tokens: str) -> object:
    return settings.SpikeSettings(pg_password="hunter2", **tokens)  # noqa: S106 - fake password


def test_settings_repr_hides_the_secrets() -> None:
    assert "hunter2" not in repr(spike_settings(kluis_token="hunter2"))  # noqa: S106 - fake token


def test_missing_token_names_the_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compose passes an unset token as an empty string."""
    monkeypatch.setenv("OPENBAO_SPIKE_PIPELINE_TOKEN", "")
    with pytest.raises(ValueError, match="OPENBAO_SPIKE_PIPELINE_TOKEN is not set"):
        spike_settings().required("pipeline_token")


@pytest.mark.parametrize("run", ["bron", "pseudo", "storing"])
def test_runs_share_no_storage(run: str) -> None:
    paths = settings.run_paths(run)
    assert paths == (f"catalog_{run}", f"ods_{run}", Path(f"/lake/{run}"), Path(f"/work/{run}"))


def test_unknown_run_stops() -> None:
    """The name goes into a path that is emptied, so only the fixed names are allowed."""
    with pytest.raises(ValueError, match="unknown run"):
        settings.run_paths("../lake")


PAIRS = frozenset({("verzuim_1", "bsn_1"), ("verzuim_2", "bsn_2")})


class FakeLoader:
    """A loader without a lake, which returns planned timings, pairs and row counts."""

    def __init__(self, pairs: Sequence[frozenset] = (), counts: Sequence[dict[str, int]] = ()) -> None:
        """Plan the pairs after each load, and the counts before and after each load."""
        self.steps: list[str] = []
        self.pairs = iter(pairs)
        self.counts = iter(counts)

    def reset_run(self, run: str) -> None:
        """Record the reset."""
        self.steps.append(f"reset {run}")

    def load_run(self, run: str, _read: object, _treat: object) -> dict[str, float]:
        """Record the load. It takes 1, 4 and 2 seconds for the first three loads."""
        seconds = (1.0, 4.0, 2.0)[self.steps.count(f"load {run}")]
        self.steps.append(f"load {run}")
        return dict.fromkeys(loading.LAYERS, seconds)

    def absence_pairs(self, _run: str) -> frozenset[tuple[str, str]]:
        """Return the next planned pairs."""
        return next(self.pairs)

    def bronze_rows(self, _run: str) -> dict[str, int]:
        """Return the next planned counts."""
        return next(self.counts)


def test_full_load_starts_empty_each_time(caplog: pytest.LogCaptureFixture) -> None:
    """Three loads from empty storage give the median per layer."""
    loader = FakeLoader()
    with caplog.at_level(logging.INFO):
        assert loading.measure_loads(loader, "bron", None, None)
    assert loader.steps == ["reset bron", "load bron"] * 3
    lines = result_lines(caplog)
    assert set(lines) == {"bron-bronze", "bron-silver", "bron-gold", "bron-ods"}
    assert {line["outcome"] for line in lines.values()} == {"measured"}
    assert {line["detail"]["median_seconds"] for line in lines.values()} == {2.0}


@pytest.mark.parametrize(
    ("last", "outcome"),
    [
        (PAIRS, "ok"),
        (frozenset({("verzuim_1", "bsn_2"), ("verzuim_2", "bsn_1")}), "fails"),
        (frozenset(), "fails"),
    ],
    ids=["equal", "swapped", "empty"],
)
def test_pseudonyms_must_stay_equal(caplog: pytest.LogCaptureFixture, last: frozenset, outcome: str) -> None:
    with caplog.at_level(logging.INFO):
        passed = loading.measure_loads(FakeLoader(pairs=[PAIRS, PAIRS, last]), "pseudo", None, None)
    line = result_lines(caplog)["pseudo-same-pseudonyms"]
    assert (line["outcome"], passed) == (outcome, outcome == "ok")
    assert "bsn_1" not in caplog.text


def test_three_empty_loads_prove_nothing() -> None:
    assert not loading.measure_loads(FakeLoader(pairs=[frozenset()] * 3), "pseudo", None, None)


BEFORE = {"hr_organisation_unit": 5, "hr_employee": 10, "hr_contract": 20, "hr_verzuim": 30}
CHANGED = {"hr_organisation_unit": 5, "hr_employee": 11, "hr_contract": 21, "hr_verzuim": 31}


@pytest.mark.parametrize(
    ("after", "last", "outcomes"),
    [
        (CHANGED, CHANGED, ("ok", "ok")),
        (BEFORE, BEFORE, ("fails", "ok")),
        ({**CHANGED, "hr_organisation_unit": 6}, {**CHANGED, "hr_organisation_unit": 6}, ("fails", "ok")),
        (CHANGED, {**CHANGED, "hr_verzuim": 32}, ("ok", "fails")),
    ],
    ids=["expected", "nothing-new", "unit-twice", "loaded-twice"],
)
def test_second_load_adds_only_the_changes(
    caplog: pytest.LogCaptureFixture, after: dict[str, int], last: dict[str, int], outcomes: tuple[str, str]
) -> None:
    loader = FakeLoader(counts=[BEFORE, after, last])
    with caplog.at_level(logging.INFO):
        passed = loading.load_changes(loader, "pseudo", None, None)
    lines = result_lines(caplog)
    assert (lines["pseudo-changed-rows"]["outcome"], lines["pseudo-no-new-rows"]["outcome"]) == outcomes
    assert passed is (outcomes == ("ok", "ok"))
    assert loader.steps == ["load pseudo", "load pseudo"]


def set_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENBAO_SPIKE_PG_PASSWORD", "hunter2")


@pytest.mark.parametrize(("passed", "code"), [(True, 0), (False, 1)])
def test_failed_result_gives_exit_code_one(monkeypatch: pytest.MonkeyPatch, code: int, *, passed: bool) -> None:
    set_password(monkeypatch)
    monkeypatch.setitem(spike.PHASES, "source", spike.Phase(lambda _settings, _target: passed))
    assert spike.main(["source"]) == code


@pytest.mark.parametrize("arguments", [["load"], ["load", "productie"], ["source", "bron"], ["wipe"]])
def test_wrong_arguments_stop(monkeypatch: pytest.MonkeyPatch, arguments: list[str]) -> None:
    set_password(monkeypatch)
    with pytest.raises(SystemExit) as error:
        spike.main(arguments)
    assert error.value.code == 2


def test_a_leak_fails_the_pseudo_run() -> None:
    place = places.Place("gold", "rij 100042", expect_in_bron=frozenset({"persnr"}))
    assert checks.judge_place(place, "pseudo", SECRETS)[0] is False
    assert checks.judge_place(place, "bron", SECRETS)[0] is True


def test_a_silent_place_fails_the_bron_run() -> None:
    place = places.Place("gold", "niets te zien", expect_in_bron=frozenset({"persnr"}))
    assert checks.judge_place(place, "bron", SECRETS)[0] is False


@pytest.mark.parametrize(
    ("text", "passed"),
    [("persnr_" + "a" * 32, True), ("niets te zien", False), ("persnr_" + "a" * 31, False)],
    ids=["full", "none", "truncated"],
)
def test_treated_data_must_hold_a_pseudonym(text: str, *, passed: bool) -> None:
    """An empty read of a place with data does not count as clean."""
    place = places.Place("gold", text, expect_in_bron=frozenset({"persnr"}))
    assert checks.judge_place(place, "pseudo", SECRETS)[0] is passed


def test_a_missing_kind_fails_the_bron_run() -> None:
    place = places.Place("gold", "rij 100042", expect_in_bron=frozenset({"persnr", "salaris"}))
    assert checks.judge_place(place, "bron", SECRETS)[0] is False


@pytest.mark.parametrize("run", ["bron", "pseudo"])
@pytest.mark.parametrize(("text", "passed"), [("cursor 2026-12-02", True), ("rij 100042", False)])
def test_a_clean_place_stays_clean_in_both_runs(run: str, text: str, *, passed: bool) -> None:
    """The logs and the dlt state may hold no source value, also without a treatment."""
    assert checks.judge_place(places.Place("runner-log", text, frozenset()), run, SECRETS)[0] is passed


@pytest.mark.parametrize("run", ["bron", "pseudo"])
def test_a_blind_scan_proves_nothing(monkeypatch: pytest.MonkeyPatch, run: str) -> None:
    """If the scan does not find the planted values, a clean place fails."""
    monkeypatch.setattr(checks, "find_values", lambda _text, _secrets: {})
    assert checks.judge_place(places.Place("runner-log", "tekst", frozenset()), run, SECRETS)[0] is False


@pytest.mark.parametrize("run", ["bron", "pseudo"])
def test_an_empty_place_always_fails(run: str) -> None:
    assert checks.judge_place(places.Place("ods", "", expect_in_bron=frozenset({"naam"})), run, SECRETS)[0] is False
    assert checks.judge_place(places.Place("openbao-log", "\n", frozenset()), run, SECRETS)[0] is False


@pytest.mark.parametrize(
    ("start", "bron_ok", "pseudo_ok"), [(date(2026, 5, 4), True, False), (date(2026, 6, 1), False, True)]
)
def test_real_dates_are_judged_both_ways(start: date, *, bron_ok: bool, pseudo_ok: bool) -> None:
    """A real date is a leak in ``pseudo`` and a required find in ``bron``."""
    real = {"VZ-ABCD": (date(2026, 5, 4), None)}
    place = places.Place("gold", "tekst", frozenset(), absences=(("VZ-ABCD", start, None),))
    assert checks.judge_dates(place, "bron", real)[0] is bron_ok
    assert checks.judge_dates(place, "pseudo", real)[0] is pseudo_ok


def test_every_untreated_row_holds_a_source_date() -> None:
    """One row with another date in ``bron`` shows that the link or the read is wrong."""
    real = {key: (date(2026, 5, 4), None) for key in ("VZ-ABCD", "VZ-ABCE")}
    rows = (("VZ-ABCD", date(2026, 5, 4), None), ("VZ-ABCE", date(2026, 6, 1), None))
    place = places.Place("gold", "tekst", frozenset(), absences=rows)
    assert checks.judge_dates(place, "bron", real)[0] is False
    assert checks.judge_dates(place, "pseudo", real)[0] is False


REAL_DATES = {"VZ-ABCD": (date(2026, 5, 4), date(2026, 5, 8))}


@pytest.mark.parametrize("run", ["bron", "pseudo"])
@pytest.mark.parametrize(
    "rows",
    [
        (),
        (("VZ-ABCD", date(2026, 5, 4), None), ("VZ-ZZZZ", date(2026, 6, 1), None)),
        (("VZ-ABCD", date(2026, 6, 1), None), ("VZ-ZZZZ", date(2026, 6, 1), None)),
        (("VZ-ABCD", date(2026, 5, 4), None), ("VZ-ABCD", datetime(2026, 5, 4, tzinfo=UTC), None)),
        (("VZ-ABCD", date(2026, 6, 1), "2026-05-08"),),
        (("VZ-ABCD", None, None),),
    ],
    ids=["no-rows", "unlinked-in-bron", "unlinked-in-pseudo", "datetime", "text", "no-start"],
)
def test_unlinked_absence_fails(run: str, rows: tuple[places.AbsenceRow, ...]) -> None:
    """A row that cannot be compared does not count as clean, and its key is not shown."""
    passed, detail = checks.judge_dates(places.Place("gold", "tekst", frozenset(), absences=rows), run, REAL_DATES)
    assert passed is False
    assert "VZ-" not in detail


REAL_MOMENT = datetime(2026, 5, 4, 8, tzinfo=UTC)
SHIFTED = REAL_MOMENT + timedelta(weeks=4)
SUMMER_TIME = timezone(timedelta(hours=2))


def judge_moment_rows(run: str, *rows: places.MomentRow) -> tuple[bool, str]:
    """Judge rows of a place against one source moment."""
    place = places.Place("gold", "tekst", frozenset(), moments=rows)
    return checks.judge_moments(place, run, {"VZ-ABCD": frozenset({REAL_MOMENT})})


@pytest.mark.parametrize("column", ["mutatiedatum", "modified_at", "valid_from", "valid_to"])
@pytest.mark.parametrize("moment", [REAL_MOMENT, REAL_MOMENT.astimezone(SUMMER_TIME)], ids=["utc", "summer-time"])
def test_real_moment_is_a_leak(column: str, moment: datetime) -> None:
    """One real moment fails ``pseudo``, in every column and time zone, also next to shifted ones."""
    assert judge_moment_rows("bron", ("VZ-ABCD", {column: moment}))[0] is True
    assert judge_moment_rows("pseudo", ("VZ-ABCD", {column: moment}))[0] is False
    mixed = {"modified_at": SHIFTED, "valid_from": SHIFTED} | {column: moment}
    assert judge_moment_rows("pseudo", ("VZ-ABCD", mixed))[0] is False


def test_repeated_hour_is_equal() -> None:
    """Python calls two equal moments in different zones unequal in the hour that the clock repeats."""
    moment = datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
    rows = [("VZ-ABCD", {"modified_at": moment.astimezone(ZoneInfo("Europe/Amsterdam"))})]
    assert scan.count_real_moments(rows, {"VZ-ABCD": frozenset({moment})}) == 1


def test_shifted_moment_is_clean() -> None:
    """One shifted moment in ``bron`` shows that the link or the read is wrong."""
    assert judge_moment_rows("pseudo", ("VZ-ABCD", {"modified_at": SHIFTED, "valid_to": None}))[0] is True
    assert judge_moment_rows("bron", ("VZ-ABCD", {"modified_at": SHIFTED}))[0] is False
    mixed = {"modified_at": REAL_MOMENT, "valid_from": SHIFTED}
    assert judge_moment_rows("bron", ("VZ-ABCD", mixed))[0] is False


@pytest.mark.parametrize("run", ["bron", "pseudo"])
@pytest.mark.parametrize(
    "rows",
    [
        (),
        (("VZ-ZZZZ", {"modified_at": SHIFTED}),),
        (("VZ-ABCD", {}),),
        (("VZ-ABCD", {"valid_to": None}),),
        (("VZ-ABCD", {"modified_at": None}),),
        (("VZ-ABCD", {"modified_at": None, "valid_from": SHIFTED}),),
        (("VZ-ABCD", {"modified_at": REAL_MOMENT.replace(tzinfo=None)}),),
        (("VZ-ABCD", {"modified_at": REAL_MOMENT.date()}),),
        (("VZ-ABCD", {"modified_at": REAL_MOMENT.isoformat()}),),
        (("VZ-ABCD", {"modified_at": SHIFTED, "valid_from": SHIFTED.date()}),),
        (("VZ-ABCD", {"modified_at": SHIFTED}), ("VZ-ABCD", {})),
    ],
    ids=[
        "no-rows", "unlinked", "no-columns", "only-empty-end", "empty", "one-empty", "naive", "date", "text", "one-date", "one-bare",
    ],
)  # fmt: skip
def test_odd_moment_always_fails(run: str, rows: tuple[places.MomentRow, ...]) -> None:
    """A value that cannot be compared does not count as shifted, and the detail shows no value."""
    passed, detail = judge_moment_rows(run, *rows)
    assert passed is False
    assert "VZ-" not in detail
    assert "2026" not in detail


ABSENCE_LAYERS = {"bronze": 121, "silver": 121, "quarantine": 1, "gold": 120, "ods": 120}


def judge_layers(treat: Treat, run: str) -> dict[str, tuple[bool, str]]:
    """Judge the absence moments of every layer of the chain."""
    built, tables = source.build_source(), chain_of(treat)
    real = source.source_moments(built)
    keys = checks.pseudonyms("verzuim", list(real), fake_hmac) if run == "pseudo" else {key: key for key in real}
    real = {keys[key]: moments for key, moments in real.items()}
    verdicts = {}
    for layer in LAYERS:
        moments = places.absence_moments(frame for name, frame in tables.items() if name.startswith(f"{layer}."))
        assert len(moments) == ABSENCE_LAYERS[layer]
        verdicts[layer] = checks.judge_moments(places.Place(layer, "tekst", frozenset(), moments=moments), run, real)
    return verdicts


def test_moments_are_judged_in_every_layer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a shift of ``mutatiedatum``, each layer of ``pseudo`` fails."""
    assert {passed for passed, _ in judge_layers(spike_ingest.keep_page, "bron").values()} == {True}
    assert {passed for passed, _ in judge_layers(treat_with_fake_hmac, "pseudo").values()} == {True}
    monkeypatch.setitem(treatment.TREATMENTS["verzuim"], "mutatiedatum", treatment.ColumnRule.KEEP)
    assert {passed for passed, _ in judge_layers(treat_with_fake_hmac, "pseudo").values()} == {False}


def test_gold_moments_have_three_columns() -> None:
    gold = chain_of(spike_ingest.keep_page)["gold.hr_absence"]
    assert {tuple(columns) for _, columns in places.absence_moments([gold])} == {
        ("modified_at", "valid_from", "valid_to")
    }


def person_id(code: str) -> str:
    """Return the ``personId`` that the demo makes from a code."""
    return str(uuid.uuid5(PERSON_ID_NAMESPACE, code))


REAL_IDS = scan.person_ids(["100042", "100043"])
OWN_IDS = scan.person_ids(["persnr_a", "persnr_b"])


def test_person_ids_are_those_of_the_demo() -> None:
    assert scan.person_ids(["100042"]) == {person_id("100042")}


@pytest.mark.parametrize(
    ("name", "code", "bron_ok", "pseudo_ok"),
    [
        ("silver", "100042", True, False),
        ("silver", "persnr_a", False, True),
        ("silver", "999999", False, False),
        ("catalogus", "100042", True, False),
        ("gold", "100042", False, False),
        ("gold", "persnr_a", True, False),
        ("gold", "999999", True, True),
    ],
)
def test_person_id_of_a_number_is_a_leak(name: str, code: str, *, bron_ok: bool, pseudo_ok: bool) -> None:
    """A ``personId`` must occur where the chain writes one, and in ``pseudo`` only that of a pseudonym."""
    for text in (f"rij {person_id(code)}", person_id(code).upper()):
        place = places.Place(name, text, frozenset())
        assert checks.judge_person_ids(place, "bron", REAL_IDS, OWN_IDS)[0] is bron_ok
        assert checks.judge_person_ids(place, "pseudo", REAL_IDS, OWN_IDS)[0] is pseudo_ok


def test_one_real_person_id_is_a_leak() -> None:
    """The ids of the pseudonyms do not hide it, and the detail holds no id."""
    place = places.Place("silver", " ".join([*OWN_IDS, person_id("100042")]), frozenset())
    passed, detail = checks.judge_person_ids(place, "pseudo", REAL_IDS, OWN_IDS)
    assert passed is False
    assert person_id("100042") not in detail


@pytest.mark.parametrize("run", ["bron", "pseudo"])
def test_person_id_check_needs_text_and_sight(monkeypatch: pytest.MonkeyPatch, run: str) -> None:
    """An empty place fails, and so does a search that misses a planted id."""
    assert checks.judge_person_ids(places.Place("gold", " ", frozenset()), run, REAL_IDS, OWN_IDS)[0] is False
    monkeypatch.setattr(checks, "count_person_ids", lambda _text, _ids: 0)
    assert checks.judge_person_ids(places.Place("gold", "tekst", frozenset()), run, REAL_IDS, OWN_IDS)[0] is False


def test_only_silver_holds_a_person_id() -> None:
    """This is why the check requires one in ``silver``, and none in the other layers."""
    ids = scan.person_ids(source.secret_values(source.build_source()).employee_ids)
    tables = chain_of(spike_ingest.keep_page)
    texts = {
        layer: "\n".join(scan.frame_text(frame) for name, frame in tables.items() if name.startswith(f"{layer}."))
        for layer in LAYERS
    }
    assert {layer for layer, text in texts.items() if scan.count_person_ids(text, ids)} == {"silver"}


def test_verdict_holds_no_value() -> None:
    """The details name kinds and counts only."""
    text = scan.plant("", SECRETS)
    place = places.Place("gold", text, frozenset(ALL_KINDS), absences=(("VZ-ABCD", date(2026, 5, 4), None),))
    details = [checks.judge_place(place, run, SECRETS)[1] for run in ("bron", "pseudo")]
    details += [checks.judge_dates(place, run, REAL_DATES)[1] for run in ("bron", "pseudo")]
    assert scan.find_values("\n".join(details), SECRETS) == {}
    assert "2026" not in "".join(details)
    assert all(kind in details[1] for kind in ALL_KINDS)


def audit_line(value: str, field: str = "data") -> str:
    """Return the audit entry of one HMAC call with one value."""
    request = {"path": "transit/hmac/hr-pseudoniem", field: {"batch_input": [{"input": value}]}}
    return json.dumps({"type": "request", "request": request})


def test_audit_counts_readable_inputs() -> None:
    assert checks.audit_summary([audit_line("hmac-sha256:ab")]) == (1, 0)
    assert checks.audit_summary([audit_line("YnNuOjEyMw==")]) == (1, 1)


def test_audit_reads_both_copies_of_the_request() -> None:
    """OpenBao logs the request a second time in ``original_data``."""
    assert checks.audit_summary([audit_line("YnNuOjEyMw==", "original_data")]) == (1, 1)


def test_audit_counts_only_hmac_requests() -> None:
    """An answer repeats its request, and other paths compute no HMAC."""
    answer = json.loads(audit_line("hmac-sha256:ab")) | {"type": "response"}
    other = {"type": "request", "request": {"path": "sys/mounts/transit", "data": {"type": "hmac-sha256:cd"}}}
    lines = [audit_line("hmac-sha256:ab"), json.dumps(answer), json.dumps(other)]
    assert checks.audit_summary(lines) == (1, 0)


@pytest.mark.parametrize(
    "request_fields",
    [{}, {"data": {}}, {"data": {"batch_input": []}}, {"data": {"items": [{"input": "hmac-sha256:ab"}]}}],
    ids=["no-data", "empty-data", "no-items", "renamed"],
)
def test_audit_entry_without_inputs_is_not_clean(request_fields: dict[str, object]) -> None:
    entry = {"type": "request", "request": {"path": "transit/hmac/hr-pseudoniem", **request_fields}}
    calls, readable = checks.audit_summary([audit_line("hmac-sha256:ab"), json.dumps(entry)])
    assert (calls, readable) == (2, 1)


@pytest.mark.parametrize(
    ("text", "outcome"),
    [
        (audit_line("hmac-sha256:ab"), "ok"),
        ('{"type": "request", "request": {"path": "transit/hmac/hr-pseudoniem", "data": "x"}}', "fails"),
        ("no json", "fails"),
        (None, "fails"),
    ],
    ids=["as-agreed", "other-shape", "no-json", "no-file"],
)
def test_changed_audit_format_fails(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, text: str | None, outcome: str
) -> None:
    path = tmp_path / "audit.log"
    if text is not None:
        path.write_text(text + "\n")
    with caplog.at_level(logging.INFO):
        assert checks.check_audit(path) is (outcome == "ok")
    assert result_lines(caplog)["audit-log"]["outcome"] == outcome


CURSOR = {"initial_value": None, "last_value": "2026-12-02", "start_value": None, "unique_hashes": []}


def state_with(*cursors: Mapping[str, object]) -> str:
    """Return a dlt state with one resource per cursor."""
    resources = {f"read_{n}": {"incremental": {"mutatiedatum": cursor}} for n, cursor in enumerate(cursors)}
    return json.dumps({"sources": {"spike": {"resources": resources}}})


class FakeReader:
    """The tables and the dlt state of both runs, without a database. The places are tested on their own."""

    state = work_state = state_with(CURSOR)

    def __init__(self, _settings: object) -> None:
        """Build both runs with both loads."""
        treats = {"bron": spike_ingest.keep_page, "pseudo": treat_with_fake_hmac}
        self.runs = {
            run: chain_of(treat, source.build_source(), source.build_changes()) for run, treat in treats.items()
        }

    def read_places(self, _run: str) -> list[places.Place]:
        """Return no places."""
        return []

    def tables(self, run: str, layer: str) -> Tables:
        """Return the tables of one layer."""
        return {n.removeprefix(f"{layer}."): f for n, f in self.runs[run].items() if n.startswith(f"{layer}.")}

    def dlt_states(self, _run: str) -> list[str]:
        """Return the planned state."""
        return [self.state]

    def workdir_states(self, _run: str) -> list[str]:
        """Return the planned state."""
        return [self.work_state]


def run_check_phase(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, audit: Path, loads: list[str]
) -> tuple[bool, dict[str, dict]]:
    """Run the whole check phase offline, and return its verdict and its lines."""
    audit.write_text("".join(f"{line}\n" for line in loads))
    signer = FakeBao()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/lookup-accessor"):
            return httpx.Response(200, json={"data": {"policies": ["seal"]}})
        if "/hmac/" in request.url.path:
            with audit.open("a") as log:
                log.write(audit_line("hmac-sha256:ab") + "\n")
            return signer(request)
        return httpx.Response(200 if request.headers["X-Vault-Token"] == "s.admin" else 403, json={})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        checks, "vault_client", lambda _host: httpx.Client(transport=transport, base_url="http://v/v1/")
    )
    monkeypatch.setattr(checks, "AUDIT_LOG", audit)
    monkeypatch.setattr(checks, "PlaceReader", FakeReader)
    tokens = {"pipeline_token": "s.pipe", "kluis_token": "s.admin", "klant_token": "s.klant", "seal_accessor": "a"}
    with caplog.at_level(logging.INFO):
        verdict = checks.check_runs(spike_settings(**tokens))
    return verdict, result_lines(caplog)


@pytest.mark.parametrize(("loads", "passed"), [([audit_line("hmac-sha256:ab")], True), ([], False)])
def test_own_calls_do_not_prove_the_audit_log(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture, loads: list[str], *, passed: bool
) -> None:
    """The check phase also computes HMACs, and those calls say nothing about the loads."""
    verdict, lines = run_check_phase(monkeypatch, caplog, tmp_path / "audit.log", loads)
    assert verdict is passed
    assert lines["audit-log"]["detail"] == {"calls": len(loads), "readable_inputs": 0}
    assert [name for name, line in lines.items() if line["outcome"] == "fails"] == ([] if passed else ["audit-log"])


@pytest.mark.parametrize(("where", "name"), [("state", "bronze"), ("work_state", "werkmap")])
def test_check_phase_reads_both_states(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture, where: str, name: str
) -> None:
    """A row hash in bronze or in the work directory of dlt fails the phase."""
    monkeypatch.setattr(FakeReader, where, state_with(CURSOR | {"unique_hashes": ["5Tzb"]}))
    verdict, lines = run_check_phase(monkeypatch, caplog, tmp_path / "audit.log", [audit_line("hmac-sha256:ab")])
    assert verdict is False
    assert [key for key, line in lines.items() if line["outcome"] == "fails"] == [f"pseudo-dlt-state-hashes-{name}"]


def placed(tables: Tables, layer: str) -> places.Place:
    """Return one layer of the chain as a place."""
    frames = [frame for name, frame in tables.items() if name.startswith(f"{layer}.")]
    text = "\n".join(map(scan.frame_text, frames))
    return places.read_place(
        layer, lambda: places.Content(text, places.absence_rows(frames), places.absence_moments(frames))
    )


@pytest.mark.parametrize(
    ("leak", "failing"),
    [(None, set()), ("moment", {"pseudo-silver-moments", "pseudo-gold-moments"}), ("id", {"pseudo-silver-personid"})],
)
def test_check_phase_judges_moments_and_ids(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture, leak: str | None, failing: set
) -> None:
    """A real ``mutatiedatum`` or ``personId`` in the treated run fails the phase."""
    if leak == "moment":
        monkeypatch.setitem(treatment.TREATMENTS["verzuim"], "mutatiedatum", treatment.ColumnRule.KEEP)

    def read_places(reader: FakeReader, run: str) -> list[places.Place]:
        """Return the places of two layers."""
        silver, gold = (placed(reader.runs[run], layer) for layer in ("silver", "gold"))
        extra = f"\n{person_id('100042')}" if (leak, run) == ("id", "pseudo") else ""
        return [silver._replace(text=silver.text + extra), gold]

    monkeypatch.setattr(FakeReader, "read_places", read_places)
    verdict, lines = run_check_phase(monkeypatch, caplog, tmp_path / "audit.log", [audit_line("hmac-sha256:ab")])
    assert {name for name, line in lines.items() if line["outcome"] == "fails"} == failing
    assert verdict is (not failing)


def test_workdir_reads_every_file_type(tmp_path: Path) -> None:
    """Parquet is read as a table, gzip is unpacked, and any other file is read as bytes."""
    (tmp_path / "loaded").mkdir()
    pl.DataFrame({"reden": ["Rezqomifa"]}).write_parquet(tmp_path / "loaded" / "rows.parquet", compression="zstd")
    (tmp_path / "rows.jsonl.gz").write_bytes(gzip.compress(b"persoon 100042"))
    (tmp_path / "trace.pickle").write_bytes(b"\x80\x04\xffVexobadolu\x00")
    text = places.workdir_content(tmp_path).text
    assert scan.find_values(text, SECRETS) == {"reden": 1, "persnr": 1, "naam": 1}


def test_workdir_gives_the_absence_rows(tmp_path: Path) -> None:
    """The dates come from the tables. A file without absences adds none, and dlt leaves out an empty column."""
    absence = {"verzuim_id": ["VZ-ABCD"], "startdatum": [date(2026, 5, 4)]}
    pl.DataFrame(absence | {"einddatum": [date(2026, 5, 8)]}).write_parquet(tmp_path / "1.parquet")
    pl.DataFrame(absence).write_parquet(tmp_path / "2.parquet")
    pl.DataFrame({"employee_id": ["100042"]}).write_parquet(tmp_path / "3.parquet")
    rows = places.workdir_content(tmp_path).absences
    assert rows == (("VZ-ABCD", date(2026, 5, 4), date(2026, 5, 8)), ("VZ-ABCD", date(2026, 5, 4), None))


def test_workdir_gives_the_moments(tmp_path: Path) -> None:
    pl.DataFrame(
        {"verzuim_id": ["VZ-ABCD"], "startdatum": [date(2026, 5, 4)], "mutatiedatum": [REAL_MOMENT]}
    ).write_parquet(tmp_path / "1.parquet")
    assert places.workdir_content(tmp_path).moments == (("VZ-ABCD", {"mutatiedatum": REAL_MOMENT}),)


def test_every_table_with_absences_counts() -> None:
    """Silver has the valid rows and the rejected rows, each with their own column names."""
    tables = chain_of(spike_ingest.keep_page)
    layers = {
        layer: {n.removeprefix(f"{layer}."): f for n, f in tables.items() if n.startswith(f"{layer}.")}
        for layer in LAYERS
    }
    found = {layer: len(places.absence_rows(frames.values())) for layer, frames in layers.items()}
    assert found == ABSENCE_LAYERS


def test_api_dates_become_dates() -> None:
    """The API gives text, which never equals a date."""
    text, rows, _ = places.api_content(api_of(spike_ingest.keep_page))
    real = source.secret_values(source.build_source()).absences
    assert len(rows) == 120
    assert {key: (start, end) for key, start, end in rows}.items() <= real.items()
    assert set(scan.find_values(text, source.secret_values(source.build_source()))) == set(ALL_KINDS)


def test_api_failure_stops() -> None:
    """An answer with an error is not a clean page."""
    app = FastAPI()
    with pytest.raises(httpx.HTTPStatusError):
        places.api_content(app)


@pytest.mark.parametrize("blank", ["openbao.log", "audit.log"])
def test_one_empty_log_empties_the_place(tmp_path: Path, blank: str) -> None:
    """The other log may not hide that one of the two holds nothing."""
    paths = [tmp_path / name for name in ("openbao.log", "audit.log")]
    for path in paths:
        path.write_text("regel")
    assert places.logs_content(*paths) == places.Content("regel\nregel")
    (tmp_path / blank).write_text("\n")
    assert places.logs_content(*paths) == places.Content("")


def test_last_state_is_the_newest(monkeypatch: pytest.MonkeyPatch) -> None:
    """A query without an order can return the newest state first."""
    states = {version: base64.b64encode(zlib.compress(f"state {version}".encode())).decode() for version in (3, 1, 2)}
    frame = pl.DataFrame({"version": list(states), "state": list(states.values())})
    reader = places.PlaceReader(spike_settings())
    monkeypatch.setattr(reader, "tables", lambda _run, _layer: {"_dlt_pipeline_state": frame})
    assert reader.dlt_states("pseudo") == ["state 1", "state 2", "state 3"]


def test_unreadable_place_has_no_text() -> None:
    """A failed read gives an empty place, which always fails, and logs no source value."""

    def broken() -> places.Content:
        message = "row 100042"
        raise OSError(message)

    place = places.read_place("gold", broken)
    assert place == places.Place("gold", "", frozenset(ALL_KINDS), absences=(), moments=())


def test_unreadable_place_logs_no_value(caplog: pytest.LogCaptureFixture) -> None:
    def broken() -> places.Content:
        message = "row 100042"
        raise ValueError(message)

    places.read_place("dlt-toestand", broken)
    assert "dlt-toestand" in caplog.text
    assert "ValueError" in caplog.text
    assert "100042" not in caplog.text


@pytest.mark.parametrize(
    ("name", "expected", "dated"),
    [
        *[(name, set(ALL_KINDS), True) for name in ("bronze", "silver", "gold", "quarantine", "ods", "api")],
        ("dlt-werkmap", set(ALL_KINDS), True),
        ("catalogus", {"naam"}, False),
        *[(name, set(), False) for name in ("dlt-toestand", "runner-log", "openbao-log")],
    ],
)
def test_places_expect_the_agreed_kinds(name: str, expected: set[str], *, dated: bool) -> None:
    place = places.read_place(name, lambda: places.Content("tekst"))
    assert place.expect_in_bron == expected
    assert (place.absences is not None) is dated
    assert (place.moments is not None) is (dated and name != "api")


def test_pseudonym_map_uses_the_treatment() -> None:
    """The scan links absences with the same pseudonyms as the loaded rows."""
    assert checks.pseudonyms("verzuim", ["V-0001"], fake_hmac) == {
        "V-0001": treat_one("verzuim", ABSENCE)["verzuim_id"]
    }


def test_unit_totals_count_active_fte() -> None:
    """The fte of a contract that ended does not count, and a former employee has no unit."""
    employees = pl.DataFrame(
        {
            "employee_id": ["a", "b", "c", "a"],
            "primary_org_unit_id": ["ICT", "ICT", None, "HR"],
            "is_current": [True, True, True, False],
        }
    )
    contracts = pl.DataFrame(
        {
            "employee_id": ["a", "a", "b", "b"],
            "fte": [Decimal("0.5"), Decimal("0.25"), Decimal("1.0"), Decimal("0.75")],
            "start_date": [date(2020, 1, 1)] * 4,
            "end_date": [None, None, None, date(2021, 1, 1)],
            "is_current": [True] * 4,
        }
    )
    totals = checks.unit_totals({"hr_employee": employees, "hr_contract": contracts}, date(2026, 9, 1))
    assert totals == {"ICT": {"persons": 2, "fte": 1.75}, "none": {"persons": 1, "fte": 0.0}}


def test_durations_ignore_the_shift() -> None:
    rows = (("VZ-A", date(2026, 5, 4), date(2026, 5, 8)), ("VZ-B", date(2026, 5, 4), None))
    assert checks.durations(rows) == {"VZ-A": 4, "VZ-B": None}


def test_salary_difference_is_relative() -> None:
    """Only the difference is shown, because an average could equal a salary."""
    bron = pl.DataFrame({"scale": ["S1", "S1", "S2"], "salary": [100.0, 300.0, 400.0], "is_current": [True] * 3})
    pseudo = pl.DataFrame({"scale": ["S1", "S1", "S2"], "salary": [200.0, 220.0, 300.0], "is_current": [True] * 3})
    assert checks.salary_differences(bron, pseudo) == {"S1": 5.0, "S2": -25.0}


@pytest.mark.parametrize(
    ("bron", "pseudo", "passed"),
    [
        ({"a": 1, "b": 0}, {"a": 1, "b": 0}, True),
        ({"a": 1}, {"a": 2}, False),
        ({"a": 0}, {"a": 0}, False),
        ({}, {}, False),
    ],
)
def test_comparison_needs_equal_numbers(
    caplog: pytest.LogCaptureFixture, bron: dict[str, int], pseudo: dict[str, int], *, passed: bool
) -> None:
    """Two empty sides prove nothing, also when their tables exist."""
    with caplog.at_level(logging.INFO):
        assert checks.record_equal("rows", bron, pseudo) is passed
    assert result_lines(caplog)["rows"]["detail"] == {"bron": bron, "pseudo": pseudo}


@pytest.mark.parametrize(
    ("employee_ids", "expected"), [(["a", "a", "b"], (2, 0)), (["a", None], (1, 1))], ids=["linked", "unlinked"]
)
def test_absent_people_are_counted(employee_ids: list[str | None], expected: tuple[int, int]) -> None:
    assert checks.absent_people(pl.DataFrame({"employee_id": employee_ids})) == expected


def gold_absences(treat: Treat) -> pl.DataFrame:
    """Build the gold absences of both loads."""
    return chain_of(treat, source.build_source(), source.build_changes())["gold.hr_absence"]


def test_absences_must_reach_the_generated_people() -> None:
    """One person less, or one absence without a person, fails."""
    bron, pseudo = gold_absences(spike_ingest.keep_page), gold_absences(treat_with_fake_hmac)
    person = pseudo["employee_id"][0]
    unlinked = pseudo.with_columns(pl.when(pl.int_range(pl.len()) > 0).then("employee_id"))
    assert checks.check_links(bron, pseudo)
    assert not checks.check_links(bron, pseudo.filter(pl.col("employee_id") != person))
    assert not checks.check_links(bron, unlinked)


def test_every_absence_keeps_its_duration() -> None:
    """One absence that lasts a day longer, or that is gone, fails."""
    bron, pseudo = gold_absences(spike_ingest.keep_page), gold_absences(treat_with_fake_hmac)
    first = pl.int_range(pl.len()) == pseudo["end_date"].is_not_null().arg_max()
    longer = pseudo.with_columns(pl.col("end_date") + pl.duration(days=first.cast(pl.Int8)))
    assert checks.check_durations(bron, pseudo, fake_hmac)
    assert not checks.check_durations(bron, longer, fake_hmac)
    assert not checks.check_durations(bron, pseudo[1:], fake_hmac)


@pytest.mark.parametrize(
    ("states", "passed"),
    [
        ([state_with(CURSOR)], True),
        ([state_with(), state_with(CURSOR)], True),
        ([state_with(CURSOR, CURSOR | {"unique_hashes": ["5Tzb"]})], False),
        ([state_with(CURSOR | {"unique_hashes": ["5Tzb"]}), state_with(CURSOR)], False),
        ([state_with({name: value for name, value in CURSOR.items() if name != "unique_hashes"})], False),
        ([state_with(CURSOR | {"row_hashes": ["5Tzb"]})], False),
        (["geen json"], False),
        ([state_with()], False),
        ([], False),
    ],
    ids=["clean", "first-is-empty", "hash", "older-hash", "no-field", "new-field", "no-json", "no-cursor", "no-state"],
)
def test_row_hash_in_a_state_fails(states: list[str], *, passed: bool) -> None:
    """A state in another format does not count as clean."""
    verdict, detail = checks.judge_states(states)
    assert verdict is passed
    assert "5Tzb" not in detail


def test_state_shows_only_its_keys() -> None:
    cursor = {"last_value": "2026-12-02", "unique_hashes": ["5Tzb"]}
    state = {"sources": {"spike": {"resources": {"read_verzuim": {"incremental": {"mutatiedatum": cursor}}}}}}
    assert checks.incremental_keys(json.dumps(state)) == {"read_verzuim": ["last_value", "unique_hashes"]}


def rights_client(statuses: Mapping[tuple[str, str], int]) -> httpx.Client:
    """An OpenBao that gives the admin 200, and the pipeline 200 on the HMAC and 403 on the rest."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1/")
        role = request.headers["X-Vault-Token"]
        default = 200 if role == "admin" or path.startswith("transit/hmac/") else 403
        return httpx.Response(statuses.get((role, path), default), json={})

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://kluis:8200/v1/")


@pytest.mark.parametrize(
    ("statuses", "passed"),
    [
        ({}, True),
        ({("pipeline", "transit/hmac/hr-pseudoniem"): 403}, False),
        ({("pipeline", "transit/export/hmac-key/hr-pseudoniem"): 400}, False),
        ({("pipeline", "transit/backup/hr-pseudoniem"): 200}, False),
        ({("pipeline", "transit/keys/hr-pseudoniem"): 200}, False),
        ({("pipeline", "transit/keys/hr-pseudoniem/config"): 200}, False),
        ({("pipeline", "transit/keys/hr-pseudoniem/rotate"): 404}, False),
        ({("admin", "transit/keys/hr-pseudoniem"): 404}, False),
    ],
    ids=["as-agreed", "no-hmac", "export", "backup", "read", "config", "rotate", "wrong-path"],
)
def test_every_right_is_checked(statuses: dict[tuple[str, str], int], *, passed: bool) -> None:
    assert checks.check_rights(rights_client(statuses), "pipeline", "admin") is passed


def test_token_policies_leave_out_the_token() -> None:
    reply = {"data": {"policies": ["default", "seal"], "accessor": "hunter2", "id": ""}}
    fake = FakeVault("never", {"auth/token/lookup-accessor": reply})
    assert vault.token_policies(fake.client(), "s.root", "created-accessor") == ["default", "seal"]
    assert fake.calls["auth/token/lookup-accessor"] == {"accessor": "created-accessor"}


@pytest.mark.parametrize(
    ("files", "passed"),
    [
        ({"byok.log": "stopped"}, True),
        ({"byok.log": "stopped", "sub/other.log": "nummer 100042"}, False),
        ({"byok.log": "stopped", "empty.log": ""}, False),
    ],
    ids=["clean", "leak", "empty"],
)
def test_log_scan_reads_every_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, files: dict[str, str], *, passed: bool
) -> None:
    for name, text in files.items():
        path = tmp_path / "logs" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    audit = tmp_path / "audit.log"
    audit.write_text(audit_line("hmac-sha256:ab"))
    with caplog.at_level(logging.INFO):
        assert checks.scan_logs(tmp_path / "logs", audit, SECRETS) is passed
    assert set(result_lines(caplog)) == {*files, "audit.log"}
    assert "100042" not in caplog.text


def test_missing_logs_fail(tmp_path: Path) -> None:
    (tmp_path / "logs").mkdir()
    audit = tmp_path / "audit.log"
    audit.write_text("tekst")
    assert not checks.scan_logs(tmp_path / "logs", audit, SECRETS)
    (tmp_path / "logs" / "byok.log").write_text("tekst")
    assert not checks.scan_logs(tmp_path / "logs", tmp_path / "gone.log", SECRETS)


def raised_by(lake: Lake, treat: Treat) -> PipelineStepFailed:
    """Return the error of a load, with every layer that dlt puts around it."""
    with pytest.raises(PipelineStepFailed) as error:
        lake.ingest(treat=treat)
    return error.value


def fail_otherwise(_table: str, _rows: Rows) -> Rows:
    message = "database is gone"
    raise OSError(message)


def test_only_an_hmac_failure_proves_the_stop(lake: Lake) -> None:
    """An unknown column, another error or no error at all does not show that a closed vault stops the load."""
    assert byok.stopped_by_hmac(raised_by(lake, fail_on("verzuim")))
    assert not byok.stopped_by_hmac(raised_by(lake, fail_otherwise))
    lake.rows["employee"] = [{**EMPLOYEE, "iban": "x"}]
    assert not byok.stopped_by_hmac(raised_by(lake, treat_with_fake_hmac))
    assert not byok.stopped_by_hmac(treatment.HmacError("sealed", ()))
    assert not byok.stopped_by_hmac(None)
    upside_down = treatment.HmacError("sealed", ())
    upside_down.__cause__ = treatment.TreatmentError("employee: no treatment for column(s) iban")
    assert not byok.stopped_by_hmac(upside_down)


class StoringLoader:
    """A loader whose load ends with ``error``, and that then holds ``tables`` in bronze."""

    def __init__(self, error: Exception | None, tables: Sequence[str]) -> None:
        """Plan the outcome of the load."""
        self.error = error
        self.tables = tables
        self.steps: list[str] = []

    def reset_run(self, run: str) -> None:
        """Record the reset."""
        self.steps.append(f"reset {run}")

    def load_run(self, run: str, _read: object, _treat: object) -> None:
        """Record the load, and raise the planned error."""
        self.steps.append(f"load {run}")
        if self.error:
            raise self.error

    def bronze_names(self, _run: str) -> list[str]:
        """Return the planned tables."""
        return list(self.tables)


@pytest.mark.parametrize(
    ("other_error", "tables", "passed"), [(False, [], True), (False, ["hr_employee"], False), (True, [], False)]
)
def test_closed_vault_must_stop_the_load(
    lake: Lake, caplog: pytest.LogCaptureFixture, tables: list[str], *, other_error: bool, passed: bool
) -> None:
    """The load starts from empty storage, and loads no table."""
    loader = StoringLoader(raised_by(lake, fail_otherwise if other_error else fail_on("verzuim")), tables)
    with caplog.at_level(logging.INFO):
        assert byok.load_with_closed_vault(loader, None, None) is passed
    assert loader.steps == ["reset storing", "load storing"]
    assert "Traceback" in caplog.text


def test_a_load_without_a_vault_must_not_succeed() -> None:
    assert not byok.load_with_closed_vault(StoringLoader(None, []), None, None)


class Clock:
    """A clock that only moves when the code sleeps."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0

    def monotonic(self) -> float:
        """Return the time."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Move the time."""
        self.now += seconds


def closed_vault(clock: Clock, health: int | None, opens_at: float) -> httpx.Client:
    """An OpenBao with a fixed health status, or none, which gives an HMAC from ``opens_at`` on."""

    def handler(request: httpx.Request) -> httpx.Response:
        if clock.now >= opens_at:
            return httpx.Response(200, json={"data": {"batch_results": [{"hmac": HMAC_TEXT}]}})
        if health is None:
            message = "refused"
            raise httpx.ConnectError(message, request=request)
        return httpx.Response(health if request.url.path.endswith("/health") else 503, json={"errors": ["sealed"]})

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://kluis:8200/v1/")


def customer_vault(health: int | None, encrypt: int) -> httpx.Client:
    """The customer vault, with a health status or none, and the status that the seal token gets."""

    def handler(request: httpx.Request) -> httpx.Response:
        if health is None:
            message = "refused"
            raise httpx.ConnectError(message, request=request)
        if request.url.path == "/v1/sys/health":
            return httpx.Response(health, json={})
        assert (request.method, request.url.path) == ("POST", "/v1/transit/encrypt/ontsluit")
        assert request.headers["X-Vault-Token"] == "s.seal"
        assert set(json.loads(request.content)) == {"plaintext"}
        return httpx.Response(encrypt, json={"errors": ["permission denied"]})

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://klantkluis:8200/v1/")


HMAC_TEXT = "vault:v1:" + base64.b64encode(bytes(32)).decode()


@pytest.mark.parametrize(
    ("health", "opens_at", "states", "passed"),
    [
        (503, 99, ["sealed"], True),
        (None, 99, ["unreachable"], True),
        (None, 14, ["open", "unreachable"], False),
        (200, 99, ["open"], False),
        (473, 99, ["HTTP 473"], False),
    ],
    ids=["sealed", "stopped", "opens-late", "open-without-hmac", "standby"],
)
def test_revoked_vault_must_stay_closed(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    health: int | None,
    opens_at: float,
    states: list[str],
    *,
    passed: bool,
) -> None:
    clock = Clock()
    monkeypatch.setattr(byok, "time", clock)
    http = closed_vault(clock, health, opens_at)
    with caplog.at_level(logging.INFO):
        assert byok.stays_closed(http, bao.BaoHmac(http, TOKEN), customer_vault(200, 403), "s.seal") is passed
    assert result_lines(caplog)["na-intrekken"]["detail"]["states"] == states
    assert clock.now >= 15


def test_working_hmac_fails_whatever_the_state(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock()
    monkeypatch.setattr(byok, "time", clock)
    assert not byok.stays_closed(closed_vault(clock, 503, 99), fake_hmac, customer_vault(200, 403), "s.seal")


@pytest.mark.parametrize(
    ("health", "encrypt", "detail", "passed"),
    [
        (200, 403, {"klantkluis": 200, "seal_encrypt": 403}, True),
        (503, 503, {"klantkluis": 503, "seal_encrypt": 503}, False),
        (503, 403, {"klantkluis": 503, "seal_encrypt": 403}, False),
        (None, 403, {"klantkluis": "unreachable", "seal_encrypt": "unreachable"}, False),
        (200, 200, {"klantkluis": 200, "seal_encrypt": 200}, False),
    ],
    ids=["revoked", "sealed-customer", "refused-while-sealed", "stopped-customer", "token-still-valid"],
)
def test_only_the_revoke_explains_the_closed_vault(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    health: int | None,
    encrypt: int,
    detail: dict[str, object],
    *,
    passed: bool,
) -> None:
    """``kluis`` also gives no HMAC when the customer vault is sealed or down."""
    clock = Clock()
    monkeypatch.setattr(byok, "time", clock)
    http = closed_vault(clock, None, 99)
    with caplog.at_level(logging.INFO):
        assert byok.stays_closed(http, bao.BaoHmac(http, TOKEN), customer_vault(health, encrypt), "s.seal") is passed
    assert detail.items() <= result_lines(caplog)["na-intrekken"]["detail"].items()


def answering(monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]) -> None:
    """Let ``handler`` answer for both vaults."""
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        byok, "vault_client", lambda host: httpx.Client(transport=transport, base_url=f"http://{host}:8200/v1/")
    )


@pytest.mark.parametrize(
    ("before", "status", "passed"),
    [(200, 204, True), (200, 400, False), (403, 204, False), (503, 204, False)],
    ids=["revoked", "not-confirmed", "never-valid", "sealed"],
)
def test_revoke_takes_a_working_token(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, before: int, status: int, *, passed: bool
) -> None:
    """The token encrypts before the revoke. Whether an HMAC still works is only a measurement."""
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "kluis":
            return httpx.Response(503, json={"errors": ["sealed"]})
        paths.append(request.url.path.removeprefix("/v1/"))
        if paths[-1] == "transit/encrypt/ontsluit":
            assert request.headers["X-Vault-Token"] == "s.seal"
            return httpx.Response(before, json={})
        assert json.loads(request.content) == {"accessor": "seal-accessor"}
        return httpx.Response(status)

    answering(monkeypatch, handler)
    tokens = {
        "klant_token": "s.klant", "seal_token": "s.seal", "seal_accessor": "seal-accessor", "pipeline_token": "s.pipe"
    }  # fmt: skip
    with caplog.at_level(logging.INFO):
        assert byok.run_case(spike_settings(**tokens), "ingetrokken") is passed
    assert paths == ["transit/encrypt/ontsluit", "auth/token/revoke-accessor"]
    lines = result_lines(caplog)
    assert lines["ingetrokken"]["detail"] == {"seal_encrypt_before": before, "revoke": status}
    assert lines["hmac-na-intrekken"]["detail"] == {"hmac_works": False}


def test_export_logs_no_key(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """The log has the statuses and the setting, and not the exported key."""
    exportable = iter([False, True])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/config"):
            return httpx.Response(200, json={"data": {"keys": {"1": "hunter2"}}})
        if "/export/" in request.url.path:
            return httpx.Response(200, json={"data": {"keys": {"1": "hunter2"}}})
        return httpx.Response(200, json={"data": {"exportable": next(exportable), "keys": {"1": 1}}})

    answering(monkeypatch, handler)
    with caplog.at_level(logging.INFO):
        assert byok.run_case(spike_settings(kluis_token="s.kluis"), "exporteerbaar")  # noqa: S106 - fake token
    detail = result_lines(caplog)["exporteerbaar"]["detail"]
    assert detail == {"exportable_before": False, "config": 200, "export": 200, "undo": 200, "exportable_after": True}
    assert "hunter2" not in caplog.text


def test_brute_force_time() -> None:
    assert measure.brute_force_seconds(90_909_091, 1_000_000) == pytest.approx(91, abs=0.1)


def test_unique_share() -> None:
    """Two of the four active employees share all three values."""
    employees = pl.DataFrame(
        {
            "primary_org_unit_id": ["ICT", "ICT", "ICT", "HR"],
            "fte": [1.0, 1.0, 0.5, 1.0],
            "first_start_date": [date(2020, 1, 1)] * 4,
        }
    )
    assert measure.unique_share(employees) == 0.5


def test_active_employees_have_their_total_fte() -> None:
    """The profile leaves out former employees, and adds up the active contracts."""
    gold = {name.removeprefix("gold."): f for name, f in chain_of(treat_with_fake_hmac).items() if "gold." in name}
    active = measure.active_employees(gold, REFERENCE_DATE)
    assert active["employee_id"].n_unique() == active.height
    assert active["fte"].null_count() == 0
    assert active.height == gold["hr_employee"].filter(pl.col("is_current"), employment_status="A").height


def test_manager_share() -> None:
    active = pl.DataFrame({"employee_id": ["a", "b", "c", "d"]})
    units = pl.DataFrame({"manager_employee_id": ["a", "a", "z", None, "b"], "is_current": [True] * 4 + [False]})
    assert measure.manager_share(active, units) == 0.25


def test_rate_counts_every_value(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock()
    monkeypatch.setattr(measure, "time", clock)

    def slow_hmac(values: Sequence[str]) -> list[bytes]:
        clock.sleep(4)
        return fake_hmac(values)

    assert measure.hmacs_per_second(slow_hmac, ["persnr:1"] * 1000) == 250


def test_run_returns_the_failure() -> None:
    """The recipe goes on after a failed check, ends with its code, and breaks the vault last."""
    body = recipe("spike-openbao-run")
    assert "set -euo pipefail" in body
    assert body.rstrip().endswith('exit "$rc"')
    assert body.index("byok exporteerbaar") < body.index("byok ingetrokken") < body.index("byok na-intrekken")
    later = body[body.index("rc=0") :]
    phases = [line.strip() for line in later.splitlines() if line.strip().startswith("run ")]
    assert phases
    assert [line for line in phases if not line.endswith("|| rc=1")] == []


def run_function(name: str, log_dir: Path) -> subprocess.CompletedProcess[str]:
    """Run one shell function of the recipe, with a phase that writes to stdout and to stderr and then fails."""
    functions = [line.strip() for line in recipe("spike-openbao-run").splitlines() if re.match(r"\s*run\w*\(\) ", line)]
    script = [
        "set -euo pipefail",
        "phase() { echo naar-stdout; echo naar-stderr >&2; return 3; }",
        "compose=(phase)",
        f"logs={log_dir}",
        *functions,
        f"{name} check check",
    ]
    return subprocess.run(["bash", "-c", "\n".join(script)], capture_output=True, text=True, check=False)  # noqa: S603, S607 - fixed script


def test_log_holds_both_streams(tmp_path: Path) -> None:
    """A library can print a source value to stdout, and then ``scan-logs`` must see it."""
    done = run_function("run", tmp_path)
    assert (done.returncode, done.stdout) == (3, "")
    for text in (done.stderr, (tmp_path / "check.log").read_text()):
        assert sorted(text.split()) == ["naar-stderr", "naar-stdout"]


def test_log_holds_no_new_secret(tmp_path: Path) -> None:
    """The stdout of an init phase is a secret, so it goes only to the file."""
    done = run_function("run_init", tmp_path)
    assert (done.returncode, done.stdout) == (3, "naar-stdout\n")
    assert done.stderr == (tmp_path / "check.log").read_text() == "naar-stderr\n"


def test_only_init_phases_keep_stdout_apart() -> None:
    lines = [line.strip() for line in recipe("spike-openbao-run").splitlines()]
    phases = [line for line in lines if re.match(r"run\w* ", line)]
    init = [line for line in phases if line.startswith("run_init ")]
    assert init == ['run_init setup init-klant >> "$secrets"', 'run_init setup init-kluis >> "$secrets"']
    assert [line for line in phases if ("init-" in line or ">>" in line) and line not in init] == []


def test_run_uses_every_byok_case() -> None:
    body = recipe("spike-openbao-run")
    assert set(re.findall(r"run byok byok (\S+)", body)) == set(spike.PHASES["byok"].targets)


def test_existing_secret_file_becomes_private() -> None:
    """A file with a wider mode gets mode 600 before the first token goes in."""
    body = recipe("spike-openbao-run")
    assert body.index('chmod 600 "$secrets"') < body.index('>> "$secrets"')
