# SPDX-License-Identifier: MPL-2.0
"""Offline tests of the OpenBao pseudonymisation spike (#380)."""

import base64
import hmac
import importlib
import json
import re
import sys
import traceback
import zlib
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import dlt
import duckdb
import httpx
import polars as pl
import pytest
from dlt.pipeline.exceptions import PipelineStepFailed
from faker.providers.person.nl_NL import Provider as DutchPerson

from seed.bad_rows import BAD_CONTRACTS
from seed.generate import CONTRACT_SCHEMA, EMPLOYEE_SCHEMA, ORG_UNIT_SCHEMA, generate

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNNER = REPO_ROOT / "spikes" / "openbao-pseudonimisering" / "runner"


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
