# SPDX-License-Identifier: MPL-2.0
"""Contract of a catalog probe and the fixed flow of one phase of a catalog run."""

import json
import logging
import os
import time
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from typing import Literal, Protocol, Self

import httpx
from pydantic import BaseModel, Field, SecretStr
from results import Recorder, Status
from zitadel import Credentials, read_credentials

logger = logging.getLogger(__name__)

Phase = Literal["chain", "edit", "compare"]

TABLE = "gold.hr_employee"
GLOSSARY = "HR"
TERM = "Medewerker"
TERM_FQN = f"{GLOSSARY}.{TERM}"
# Names of the Dagster checks of the chain job (``etl.gold``), which the runner image cannot import.
CHAIN_CHECKS = ("employment_status_matches_source", "organisation_tree_is_valid")
DEFAULT_OUT_DIR = "/out"
CONTRACT_FILE = Path("/contracts/hr_employee.yaml")
MARKER_TIMEOUT_S = 300.0
MARKER_POLL_S = 5.0
HTTP_OK = range(200, 300)
DENIED = (401, 403)
CHAIN_OK = "SUCCESS"
EXIT_FAILED = 1
LOGINS = (("ADMIN", "catalog-admin"), ("STEWARD", "steward"), ("READER", "reader"))
Q_EDIT, Q_ROLES, Q_CONTRACT, Q_INGEST, Q_MEMORY = 1, 2, 3, 4, 5


class CatalogTable(BaseModel):
    """The fields of a table that a steward edits."""

    description: str | None = None
    owners: list[str] = Field(default_factory=list)
    glossary_terms: list[str] = Field(default_factory=list)


class OidcApp(BaseModel):
    """Client id and secret of the Zitadel app of the catalog."""

    client_id: str
    client_secret: SecretStr


class ImportReply(BaseModel):
    """HTTP status of an import call and the message of the catalog."""

    code: int
    message: str = ""


class Attempt(BaseModel):
    """One edit attempt: the result name, the run id and the manual role work before it, or None."""

    operation: str
    run_id: str
    workaround: str | None = None


class ChainRun(BaseModel):
    """The run id and the final status of one chain run."""

    run_id: str
    status: str


class RunState(BaseModel):
    """What the edit phase hands to the compare phase."""

    before: CatalogTable
    marker: str
    info: str


class CatalogProbe(Protocol):
    """The operations of the spike on one catalog."""

    export_api: str
    # Name of the catalog role that the steward gets.
    steward_role: str
    # Setting outside the stock ingestion that the table needs to reach the catalog, or None.
    ingestion_workaround: str | None

    def login(self, user: Credentials) -> httpx.Client:
        """Sign in with Zitadel and return the session."""
        ...

    def whoami(self, session: httpx.Client) -> str:
        """Return the name that the catalog gives the session."""
        ...

    def bootstrap_login(self) -> httpx.Client:
        """Return the session that creates the ingestion token."""
        ...

    def bootstrap(self, admin: httpx.Client) -> str:
        """Return the ingestion token."""
        ...

    def assign_roles(self, admin: httpx.Client, users: Mapping[str, str]) -> str | None:
        """Give each user (name to ``steward`` or ``reader``) a role. Return the manual work, or None without it."""
        ...

    def ingestion_marker(self, admin: httpx.Client, table: str) -> str:
        """Return a value that changes with each ingestion of the table."""
        ...

    def ingestion_info(self, admin: httpx.Client, table: str) -> str:
        """Return the ingestion fields of the table as text."""
        ...

    def versions(self, admin: httpx.Client) -> str:
        """Return the versions that the API of the catalog names."""
        ...

    def wait_for_table(self, admin: httpx.Client, table: str) -> None:
        """Wait until the catalog holds the table."""
        ...

    def read_table(self, session: httpx.Client, table: str) -> CatalogTable:
        """Read the editable fields of the table."""
        ...

    def edit_table(self, session: httpx.Client, table: str, change: CatalogTable) -> int:
        """Set description, owners and terms. Return the HTTP status."""
        ...

    def ensure_glossary_term(self, session: httpx.Client, glossary: str, term: str) -> int:
        """Create the glossary and the term. Return the HTTP status."""
        ...

    def asset_checks(self, session: httpx.Client, table: str) -> list[str]:
        """Return the names of the checks on the table."""
        ...

    def import_contract(self, session: httpx.Client, table: str, source: Path) -> ImportReply | None:
        """Import the ODCS contract file. Return the reply, or None if the catalog has no import endpoint."""
        ...

    def contract_fields(self, session: httpx.Client, table: str) -> list[str]:
        """Return the names of the contract fields on the table."""
        ...

    def export(self, session: httpx.Client, table: str, target: Path) -> Path:
        """Write the table and the glossary to the target file."""
        ...


class ChainRunner(Protocol):
    """Runs the chain job."""

    def run_chain(self) -> ChainRun:
        """Run the job and return its run id and status."""
        ...


class Step:
    """Context manager that turns an exception in a step into a ``faalt`` result."""

    def __init__(self, record: Recorder, question: int, operation: str) -> None:
        """Store the recorder and the label of the step."""
        self.record = record
        self.question = question
        self.operation = operation
        self.failed = False

    def __enter__(self) -> Self:
        """Start the step."""
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> bool:
        """Record an ``Exception`` as ``faalt`` and suppress it. Other exceptions pass."""
        if not isinstance(exc, Exception):
            return False
        self.failed = True
        self.record(self.question, self.operation, "faalt", f"{type(exc).__name__}: {exc}")
        return True


def out_dir() -> Path:
    """Return the folder for state and exports."""
    return Path(os.environ.get("CATALOG_SPIKE_OUT_DIR", DEFAULT_OUT_DIR))


def http_status(code: int) -> Status:
    """Map an HTTP status to a result status."""
    return "werkt" if code in HTTP_OK else "faalt"


def lost_fields(before: CatalogTable, after: CatalogTable) -> list[str]:
    """Return the names of the fields of ``before`` that are missing or different in ``after``."""

    def normal(value: object) -> object:
        return sorted(value) if isinstance(value, list) else value

    return [name for name in CatalogTable.model_fields if normal(getattr(before, name)) != normal(getattr(after, name))]


def read_state(catalog: str) -> RunState:
    """Read the state file that the edit phase wrote."""
    return RunState.model_validate_json((out_dir() / f"state-{catalog}.json").read_text())


def write_state(catalog: str, state: RunState) -> None:
    """Write the state file for the compare phase."""
    (out_dir() / f"state-{catalog}.json").write_text(state.model_dump_json(indent=2))


def run_chain_phase(record: Recorder, chain: ChainRunner) -> None:
    """Run the chain job. Exit 1 if the run does not end in SUCCESS."""
    status = "not started"
    with Step(record, Q_INGEST, "chain run"):
        run = chain.run_chain()
        status = run.status
        detail = f"status {status}, Dagster run {run.run_id}"
        record(Q_INGEST, "chain run", "werkt" if status == CHAIN_OK else "faalt", detail)
    if status != CHAIN_OK:
        raise SystemExit(EXIT_FAILED)


def sign_in(probe: CatalogProbe, record: Recorder) -> tuple[dict[str, httpx.Client], dict[str, str]]:
    """Sign in the three people. Exit 1 if the admin fails.

    Returns:
        The sessions and the catalog names, both by label, for each person that signed in.
    """
    sessions: dict[str, httpx.Client] = {}
    names: dict[str, str] = {}
    for person, label in LOGINS:
        with Step(record, Q_ROLES, f"login {label}") as step:
            session = probe.login(read_credentials(person))
            names[label] = probe.whoami(session)
            sessions[label] = session
            record(Q_ROLES, f"login {label}", "werkt", f"whoami={names[label]}")
        if step.failed and label == "catalog-admin":
            raise SystemExit(EXIT_FAILED)
    return sessions, names


def record_roles(
    probe: CatalogProbe, record: Recorder, sessions: Mapping[str, httpx.Client], names: Mapping[str, str]
) -> str | None:
    """Assign the roles after the logins and record the way per user.

    Returns:
        The manual role work that the probe names, or None without it or on a failure.
    """
    users = {names[label]: label for label in ("steward", "reader") if label in sessions}
    manual = None
    with Step(record, Q_ROLES, "assign roles"):
        manual = probe.assign_roles(sessions["catalog-admin"], users)
        status: Status = "werkt met omweg" if manual else "werkt"
        for user, role in users.items():
            record(Q_ROLES, f"role {user}", status, f"{role}: {manual or 'role from the Zitadel claim'}")
    return manual


def record_contract(probe: CatalogProbe, record: Recorder, session: httpx.Client) -> None:
    """Record the contract fields and the asset checks that the catalog holds."""
    with Step(record, Q_CONTRACT, "contract import"):
        reply = probe.import_contract(session, TABLE, CONTRACT_FILE)
        if reply is None:
            record(Q_CONTRACT, "contract import", "info", "no ODCS import endpoint in this catalog")
        else:
            status = http_status(reply.code)
            detail = f"HTTP {reply.code}" if status == "werkt" else f"HTTP {reply.code}: {reply.message}"
            record(Q_CONTRACT, "contract import", status, detail)
    with Step(record, Q_CONTRACT, "contract fields"):
        fields = probe.contract_fields(session, TABLE)
        record(Q_CONTRACT, "contract fields", "werkt" if fields else "faalt", ", ".join(fields) or "none")
    with Step(record, Q_CONTRACT, "asset checks"):
        checks = probe.asset_checks(session, TABLE)
        missing = [name for name in CHAIN_CHECKS if not any(name in check for check in checks)]
        detail = ", ".join(checks) or "none"
        if missing:
            detail = f"{detail}; missing: {', '.join(missing)}"
        record(Q_CONTRACT, "asset checks", "faalt" if missing else "werkt", detail)


def record_glossary_term(
    probe: CatalogProbe, record: Recorder, sessions: Mapping[str, httpx.Client], role_note: str
) -> None:
    """Create the glossary term as steward. If the catalog refuses, create it as admin and record a workaround.

    The role note, such as ``, steward role Editor set by hand``, ends each detail.
    """
    code = probe.ensure_glossary_term(sessions["steward"], GLOSSARY, TERM)
    if code not in DENIED:
        record(Q_EDIT, "ensure glossary term", http_status(code), f"HTTP {code}{role_note}")
        return
    admin_code = probe.ensure_glossary_term(sessions["catalog-admin"], GLOSSARY, TERM)
    status: Status = "werkt met omweg" if admin_code in HTTP_OK else "faalt"
    detail = f"steward HTTP {code}, catalog-admin HTTP {admin_code}{role_note}"
    record(Q_EDIT, "ensure glossary term", status, detail)


def record_steward_edits(
    probe: CatalogProbe, record: Recorder, sessions: Mapping[str, httpx.Client], attempt: Attempt
) -> None:
    """Create the glossary term and edit description, owner and term as steward.

    The status is the measured one. The detail names the steward role when the probe set the roles by hand.
    """
    change = CatalogTable(
        description=f"Steward description {attempt.run_id}", owners=["steward"], glossary_terms=[TERM_FQN]
    )
    if "steward" not in sessions:
        return
    role_note = f", steward role {probe.steward_role} set by hand" if attempt.workaround else ""
    with Step(record, Q_EDIT, "ensure glossary term"):
        record_glossary_term(probe, record, sessions, role_note)
    with Step(record, Q_EDIT, attempt.operation):
        code = probe.edit_table(sessions["steward"], TABLE, change)
        record(Q_EDIT, attempt.operation, http_status(code), f"HTTP {code}{role_note}")


def record_reader_edit(
    probe: CatalogProbe, record: Recorder, sessions: Mapping[str, httpx.Client], attempt: Attempt
) -> None:
    """Try a new description as reader. A refusal is ``werkt``, or ``werkt met omweg`` after manual role work."""
    if "reader" not in sessions:
        record(Q_ROLES, attempt.operation, "faalt", "reader login failed, so a refusal proves nothing")
        return
    with Step(record, Q_ROLES, attempt.operation):
        change = CatalogTable(description=f"Reader description {attempt.run_id}")
        code = probe.edit_table(sessions["reader"], TABLE, change)
        if code not in DENIED:
            record(Q_ROLES, attempt.operation, "faalt", f"HTTP {code}, expected 401 or 403")
        elif attempt.workaround:
            detail = f"refused with HTTP {code}, only after the workaround: {attempt.workaround}"
            record(Q_ROLES, attempt.operation, "werkt met omweg", detail)
        else:
            record(Q_ROLES, attempt.operation, "werkt", f"refused with HTTP {code}")


def run_edit_phase(catalog: str, probe: CatalogProbe, record: Recorder) -> None:
    """Sign in, try a reader edit with the default rights, assign roles, record the contract, edit and save the state.

    The first reader edit runs before any role change, so it shows what a user gets from the SSO login alone.
    """
    sessions, names = sign_in(probe, record)
    admin = sessions["catalog-admin"]
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    with Step(record, Q_CONTRACT, "wait for table"):
        probe.wait_for_table(admin, TABLE)
        if probe.ingestion_workaround:
            record(Q_CONTRACT, "wait for table", "werkt met omweg", f"{TABLE}; {probe.ingestion_workaround}")
        else:
            record(Q_CONTRACT, "wait for table", "werkt", TABLE)
    record_reader_edit(probe, record, sessions, Attempt(operation="edit table reader default", run_id=run_id))
    manual = record_roles(probe, record, sessions, names)
    record_contract(probe, record, admin)
    record_steward_edits(
        probe, record, sessions, Attempt(operation="edit table steward", run_id=run_id, workaround=manual)
    )
    record_reader_edit(
        probe, record, sessions, Attempt(operation="edit table reader", run_id=run_id, workaround=manual)
    )
    with Step(record, Q_INGEST, "save state"):
        before = probe.read_table(admin, TABLE)
        state = RunState(
            before=before, marker=probe.ingestion_marker(admin, TABLE), info=probe.ingestion_info(admin, TABLE)
        )
        write_state(catalog, state)
        wanted = f"Steward description {run_id}"
        record(Q_EDIT, "read back", "werkt" if before.description == wanted else "faalt", before.model_dump_json())


def wait_for_new_marker(probe: CatalogProbe, admin: httpx.Client, old: str) -> str:
    """Poll the marker until it differs from ``old``.

    Raises:
        TimeoutError: If the marker stays the same for ``MARKER_TIMEOUT_S`` seconds.
    """
    deadline = time.monotonic() + MARKER_TIMEOUT_S
    while True:
        marker = probe.ingestion_marker(admin, TABLE)
        if marker != old:
            return marker
        if time.monotonic() >= deadline:
            msg = "no new ingestion"
            raise TimeoutError(msg)
        time.sleep(MARKER_POLL_S)


def run_compare_phase(catalog: str, probe: CatalogProbe, record: Recorder) -> None:
    """Wait for a new ingestion, compare the table with the saved one, export it and note the versions."""
    with Step(record, Q_INGEST, "read state") as step:
        state = read_state(catalog)
    if step.failed:
        return
    with Step(record, Q_INGEST, "login catalog-admin") as step:
        admin = probe.login(read_credentials("ADMIN"))
    if step.failed:
        return
    changed = False
    with Step(record, Q_INGEST, "ingestion marker"):
        try:
            marker = wait_for_new_marker(probe, admin, state.marker)
        except TimeoutError as error:
            record(Q_INGEST, "ingestion marker", "faalt", str(error))
        else:
            changed = True
            record(Q_INGEST, "ingestion marker", "werkt", f"{state.marker} -> {marker}")
    if changed:
        with Step(record, Q_INGEST, "ingestion info"):
            record(
                Q_INGEST, "ingestion info", "info", f"before: {state.info}; after: {probe.ingestion_info(admin, TABLE)}"
            )
        with Step(record, Q_INGEST, "lost fields"):
            lost = lost_fields(state.before, probe.read_table(admin, TABLE))
            record(Q_INGEST, "lost fields", "faalt" if lost else "werkt", ", ".join(lost) or "none")
    with Step(record, Q_INGEST, "export"):
        target = probe.export(admin, TABLE, out_dir() / f"export-{catalog}.json")
        record(Q_INGEST, "export", "werkt", f"{probe.export_api} -> {target.name}")
    with Step(record, Q_MEMORY, "versions"):
        record(Q_MEMORY, "versions", "info", probe.versions(admin))


def run_phase(phase: Phase, probe: CatalogProbe, record: Recorder, chain: ChainRunner) -> None:
    """Run one phase of a catalog run.

    Args:
        phase: ``chain``, ``edit`` or ``compare``.
        probe: The catalog under test.
        record: Logs a RESULT line per outcome.
        chain: Runs the chain job.

    Raises:
        SystemExit: With code 1 on a failed chain run or a failed admin login.
    """
    if phase == "chain":
        run_chain_phase(record, chain)
    elif phase == "edit":
        run_edit_phase(record.catalog, probe, record)
    else:
        run_compare_phase(record.catalog, probe, record)


def dump(data: object) -> str:
    """Return pretty JSON for an export file."""
    return json.dumps(data, indent=2, ensure_ascii=False)
