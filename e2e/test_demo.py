"""Demo script steps 0 to 6 against a running Compose stack, on path A and on path D.

Step 6 runs on path D only, because it needs the CDC chain.
"""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import NamedTuple

import polars as pl
import pytest
from pydantic import SecretStr

from etl.platinum import PLATINUM_SCHEMA
from etl.quarantine import ENTITIES, QUARANTINE_ASSETS
from etl.silver import FTE_DTYPE
from hr_model.rules import EMPLOYEE_ROLE, PERSON_ID_NAMESPACE
from oeapi import (
    HTTP_OK,
    NO_ROLE_ACCOUNT,
    OEAPI_MEDIA_TYPE,
    PROBLEM_MEDIA_TYPE,
    ROLE_ACCOUNT,
    OeapiClient,
    OeapiContractError,
)
from seed.bad_rows import BAD_CONTRACTS
from seed.generate import MUTATION_CONTRACT_ID, SourceTables, generate
from seed.source import (
    CDC_STEP_CONTRACT_ID,
    CDC_STEP_EMPLOYEE_ID,
    CDC_STEP_SURNAME,
    MUTATION_FTE_AFTER,
    MUTATION_FTE_BEFORE,
)
from srdp.layers import BRONZE_SCHEMA, GOLD_SCHEMA, QUARANTINE_SCHEMA, SILVER_SCHEMA
from srdp.oeapi.identifiers import stable_uuid
from srdp.quarantine import CHECK_NAME
from stack import Chain, Clock, Runner, cdc_offsets, container_now, read_frame, seed, wait_for_cdc

CATALOG = "ducklake"
LAYER_SCHEMAS = (BRONZE_SCHEMA, SILVER_SCHEMA, GOLD_SCHEMA, PLATINUM_SCHEMA, QUARANTINE_SCHEMA)
CONTRACT_TABLE = f"{CATALOG}.{GOLD_SCHEMA}.hr_contract"
EMPLOYEE_TABLE = f"{CATALOG}.{GOLD_SCHEMA}.hr_employee"
FTE_PER_OU_TABLE = f"{CATALOG}.{PLATINUM_SCHEMA}.fte_per_ou"
QUARANTINE_KEYS = {entity: asset.key.path for entity, asset in zip(ENTITIES, QUARANTINE_ASSETS, strict=True)}
QUARANTINE_TABLES = {entity: ".".join([CATALOG, *path]) for entity, path in QUARANTINE_KEYS.items()}
EMPLOYMENT = "employment"
BAD_RULES = ("fte_missing", "end_before_start", "cost_centre_unknown")
BAD_CONTRACT_IDS = tuple(bad.injected.contract_id for bad in BAD_CONTRACTS)
OEAPI_ORGANISATION_TYPES = {"root", "faculty", "department"}
FTE_QUANTUM = Decimal(1).scaleb(-FTE_DTYPE.scale)
CHECK_SEVERITY_WARN = "WARN"
HTTP_UNAUTHORIZED = 401
HTTP_FORBIDDEN = 403
HTTP_NOT_FOUND = 404
CDC_BRONZE_ASSET = (BRONZE_SCHEMA, "hr_cdc_employee")
PERSON_DELETED_RULE = "person_deleted"
CDC_STEP_PERSON_ID = stable_uuid(PERSON_ID_NAMESPACE, pl.Series([CDC_STEP_EMPLOYEE_ID]))[0]


class DemoStack(NamedTuple):
    """The `docker` runner, the chain control, the run ids that are not foreign, the clock and the path."""

    runner: Runner
    chain: Chain
    known_run_ids: set[str]
    clock: Clock
    cdc: bool


@pytest.fixture(scope="module")
def demo_stack(runner: Runner, chain: Chain, known_run_ids: set[str], clock: Clock) -> DemoStack:
    """Bundle the stack fixtures that the steps with a seed command share, and detect path D."""
    return DemoStack(runner, chain, known_run_ids, clock, chain.has_asset(CDC_BRONZE_ASSET))


@pytest.fixture(scope="module")
def source() -> SourceTables:
    """The source rows that `seed init` loads."""
    return generate()


def _materialize(chain: Chain, known_run_ids: set[str]) -> str:
    """Run the chain job and add its run id to the ids that are not foreign."""
    run_id = chain.materialize(frozenset(known_run_ids))
    known_run_ids.add(run_id)
    return run_id


def _seed(stack: DemoStack, command: str) -> None:
    """Run a seed command and, on path D, wait until its changes are in the CDC topics."""
    if not stack.cdc:
        seed(stack.runner, command)
        return
    before = cdc_offsets(stack.runner)
    seed(stack.runner, command)
    wait_for_cdc(stack.runner, stack.clock, before)


def _placeholders(count: int) -> str:
    """Return `count` comma-separated `?` placeholders."""
    return ", ".join("?" * count)


def _count_rows(runner: Runner, table: str) -> int:
    """Count the rows of a DuckLake table."""
    return read_frame(runner, f"SELECT count(*) AS n FROM {table}", []).item()


def _fte(value: Decimal | float) -> Decimal:
    """Round an fte value to the scale of the fte column."""
    return Decimal(str(value)).quantize(FTE_QUANTUM)


def _fte_per_ou(runner: Runner) -> pl.DataFrame:
    """Read `platinum.fte_per_ou`."""
    sql = f"SELECT reference_date, org_unit_id, parent_org_unit_id, total_fte FROM {FTE_PER_OU_TABLE}"
    return read_frame(runner, sql, [])


def _fte_by_unit(frame: pl.DataFrame) -> dict[str, Decimal]:
    """Map each unit of `platinum.fte_per_ou` to its rounded `total_fte`."""
    return {row["org_unit_id"]: _fte(row["total_fte"]) for row in frame.iter_rows(named=True)}


def _unit_and_ancestors(frame: pl.DataFrame, org_unit_id: str) -> set[str]:
    """Return the unit and every unit above it, from `parent_org_unit_id`."""
    parents = dict(zip(frame["org_unit_id"].to_list(), frame["parent_org_unit_id"].to_list(), strict=True))
    found: set[str] = set()
    unit: str | None = org_unit_id
    while unit is not None and unit not in found:
        found.add(unit)
        unit = parents.get(unit)
    return found


def _codes(items: Sequence[Mapping[str, object]]) -> list[str]:
    """Return the sorted `primaryCode.code` of OEAPI items."""
    codes: list[str] = []
    for item in items:
        primary = item["primaryCode"]
        assert isinstance(primary, Mapping)
        codes.append(str(primary["code"]))
    return sorted(codes)


def _media_type(content_type: str) -> str:
    """Return the media type of a `content-type` header without its parameters."""
    return content_type.split(";", 1)[0].strip()


def _first_id(oeapi: OeapiClient, path: str, token: SecretStr, field: str) -> str:
    """Return the id of the first item of a list endpoint."""
    return str(oeapi.get(path, token).json()["items"][0][field])


@pytest.mark.usefixtures("tokens", "oeapi")
def test_step_0_reset(demo_stack: DemoStack) -> None:
    """`seed reset` leaves no table in the five schemas of the catalog.

    The fixtures check the settings, the secrets file and the tokens before the data is wiped.
    """
    _seed(demo_stack, "reset")
    sql = (
        "SELECT count(*) AS n FROM duckdb_tables() "
        f"WHERE database_name = ? AND schema_name IN ({_placeholders(len(LAYER_SCHEMAS))})"
    )
    assert read_frame(demo_stack.runner, sql, [CATALOG, *LAYER_SCHEMAS]).item() == 0


def test_step_1_init(
    demo_stack: DemoStack, oeapi: OeapiClient, tokens: dict[str, SecretStr], source: SourceTables
) -> None:
    """After `seed init` and a chain run the API serves exactly the seeded persons and units."""
    runner, chain = demo_stack.runner, demo_stack.chain
    _seed(demo_stack, "init")
    run_id = _materialize(chain, demo_stack.known_run_ids)
    token = tokens[ROLE_ACCOUNT]

    persons = oeapi.collect("/persons", token, {"affiliations": EMPLOYEE_ROLE})
    assert _codes(persons) == sorted(source.employees["employee_id"].to_list())
    assert all(person["affiliations"] == [EMPLOYEE_ROLE] for person in persons)
    organisations = oeapi.collect("/organisations", token, {})
    assert _codes(organisations) == sorted(source.organisation_units["org_unit_id"].to_list())
    assert {organisation["organisationType"] for organisation in organisations} <= OEAPI_ORGANISATION_TYPES

    person = oeapi.get(f"/persons/{persons[0]['personId']}", token)
    assert person.json() == persons[0]
    organisation = oeapi.get(f"/organisations/{organisations[0]['organisationId']}", token)
    assert organisation.json() == organisations[0]

    for entity in ENTITIES:
        assert _count_rows(runner, QUARANTINE_TABLES[entity]) == 0, entity
        check = chain.latest_check(QUARANTINE_KEYS[entity], CHECK_NAME)
        assert check.run_id == run_id, entity
        assert check.success, entity


def test_step_2_mutate(
    demo_stack: DemoStack, oeapi: OeapiClient, tokens: dict[str, SecretStr], source: SourceTables
) -> None:
    """`mutate-fte` adds a contract version, one changed person and the fte delta up the tree."""
    runner = demo_stack.runner
    before = _fte_per_ou(runner)
    since = container_now(runner)
    _seed(demo_stack, "mutate-fte")
    _materialize(demo_stack.chain, demo_stack.known_run_ids)

    sql = (
        f"SELECT org_unit_id, fte, valid_from, valid_to, is_current FROM {CONTRACT_TABLE} "
        "WHERE contract_id = ? AND (valid_to IS NULL OR valid_to > CAST(? AS TIMESTAMPTZ))"
    )
    params = [MUTATION_CONTRACT_ID, since.isoformat()]
    versions = read_frame(runner, f"{sql} ORDER BY is_current", params).to_dicts()
    assert len(versions) == 2
    old, new = versions
    assert (_fte(old["fte"]), old["is_current"]) == (_fte(MUTATION_FTE_BEFORE), False)
    assert (_fte(new["fte"]), new["is_current"]) == (_fte(MUTATION_FTE_AFTER), True)
    assert old["valid_to"] == new["valid_from"]

    contracts = source.contracts
    employee_id = contracts.filter(pl.col("contract_id") == MUTATION_CONTRACT_ID)["employee_id"].item()
    changed = {"affiliations": EMPLOYEE_ROLE, "changed_since": since.isoformat()}
    assert _codes(oeapi.collect("/persons", tokens[ROLE_ACCOUNT], changed)) == [employee_id]

    after = _fte_per_ou(runner)
    if set(before["reference_date"].to_list()) != set(after["reference_date"].to_list()):
        pytest.fail("the run crossed midnight UTC")
    raised = _unit_and_ancestors(after, new["org_unit_id"])
    delta = _fte(MUTATION_FTE_AFTER) - _fte(MUTATION_FTE_BEFORE)
    expected = {unit: fte + delta if unit in raised else fte for unit, fte in _fte_by_unit(before).items()}
    assert _fte_by_unit(after) == expected


def test_step_3_inject_bad(demo_stack: DemoStack) -> None:
    """`inject-bad` puts the three contracts in quarantine with their rule, and the check warns."""
    runner, chain = demo_stack.runner, demo_stack.chain
    _seed(demo_stack, "inject-bad")
    run_id = _materialize(chain, demo_stack.known_run_ids)

    quarantined = read_frame(runner, f"SELECT contract_id, rejection_rule FROM {QUARANTINE_TABLES[EMPLOYMENT]}", [])
    assert sorted(quarantined.rows()) == sorted(zip(BAD_CONTRACT_IDS, BAD_RULES, strict=True))
    sql = (
        f"SELECT contract_id FROM {CONTRACT_TABLE} "
        f"WHERE is_current AND contract_id IN ({_placeholders(len(BAD_CONTRACT_IDS))})"
    )
    assert read_frame(runner, sql, BAD_CONTRACT_IDS).is_empty()

    check = chain.latest_check(QUARANTINE_KEYS[EMPLOYMENT], CHECK_NAME)
    assert check.run_id == run_id
    assert check.success is False
    assert check.severity == CHECK_SEVERITY_WARN


def test_step_4_fix_bad(demo_stack: DemoStack) -> None:
    """`fix-bad` gives each contract one current gold row, empties the quarantine and the check passes."""
    runner, chain = demo_stack.runner, demo_stack.chain
    _seed(demo_stack, "fix-bad")
    run_id = _materialize(chain, demo_stack.known_run_ids)

    sql = (
        f"SELECT contract_id, is_current FROM {CONTRACT_TABLE} "
        f"WHERE is_current AND contract_id IN ({_placeholders(len(BAD_CONTRACT_IDS))}) ORDER BY contract_id"
    )
    rows = read_frame(runner, sql, BAD_CONTRACT_IDS).rows()
    assert rows == [(contract_id, True) for contract_id in sorted(BAD_CONTRACT_IDS)]
    assert _count_rows(runner, QUARANTINE_TABLES[EMPLOYMENT]) == 0

    check = chain.latest_check(QUARANTINE_KEYS[EMPLOYMENT], CHECK_NAME)
    assert check.run_id == run_id
    assert check.success is True


def test_step_5_access(oeapi: OeapiClient, tokens: dict[str, SecretStr]) -> None:
    """Each route answers 401 without a token, 403 without the role and 200 with the role."""
    token = tokens[ROLE_ACCOUNT]
    person_id = _first_id(oeapi, "/persons", token, "personId")
    organisation_id = _first_id(oeapi, "/organisations", token, "organisationId")
    paths = ("/persons", f"/persons/{person_id}", "/organisations", f"/organisations/{organisation_id}")
    accesses = (
        ("no token", None, HTTP_UNAUTHORIZED, PROBLEM_MEDIA_TYPE),
        (NO_ROLE_ACCOUNT, tokens[NO_ROLE_ACCOUNT], HTTP_FORBIDDEN, PROBLEM_MEDIA_TYPE),
        (ROLE_ACCOUNT, token, HTTP_OK, OEAPI_MEDIA_TYPE),
    )

    deviations: list[str] = []
    for path in paths:
        for access, access_token, status, media_type in accesses:
            try:
                response = oeapi.get(path, access_token)
            except OeapiContractError as err:
                deviations.append(f"{access}: {err}")
                continue
            found = (response.status_code, _media_type(response.headers.get("content-type", "")))
            if found != (status, media_type):
                deviations.append(f"{access}: GET {path} returned {found}, expected {(status, media_type)}")
    assert not deviations


@pytest.mark.integration
def test_step_6_cdc(demo_stack: DemoStack, oeapi: OeapiClient, tokens: dict[str, SecretStr]) -> None:
    """On path D `cdc-update` renames a person in the API, and `cdc-delete` removes the person."""
    if not demo_stack.cdc:
        pytest.skip("path A has no CDC chain")
    runner, token = demo_stack.runner, tokens[ROLE_ACCOUNT]
    path = f"/persons/{CDC_STEP_PERSON_ID}"

    _seed(demo_stack, "cdc-update")
    _materialize(demo_stack.chain, demo_stack.known_run_ids)
    response = oeapi.get(path, token)
    assert response.status_code == HTTP_OK
    assert response.json()["surname"] == CDC_STEP_SURNAME

    _seed(demo_stack, "cdc-delete")
    _materialize(demo_stack.chain, demo_stack.known_run_ids)
    response = oeapi.get(path, token)
    assert (response.status_code, _media_type(response.headers.get("content-type", ""))) == (
        HTTP_NOT_FOUND,
        PROBLEM_MEDIA_TYPE,
    )
    current = f"SELECT employee_id FROM {EMPLOYEE_TABLE} WHERE employee_id = ? AND is_current"
    assert read_frame(runner, current, [CDC_STEP_EMPLOYEE_ID]).is_empty()
    quarantined = read_frame(runner, f"SELECT contract_id, rejection_rule FROM {QUARANTINE_TABLES[EMPLOYMENT]}", [])
    assert (CDC_STEP_CONTRACT_ID, PERSON_DELETED_RULE) in quarantined.rows()
