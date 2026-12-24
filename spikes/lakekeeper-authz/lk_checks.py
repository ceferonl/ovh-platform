# SPDX-License-Identifier: MPL-2.0
"""Checks of what the reader of the Lakekeeper authorization spike (#389) can and cannot do."""

import json
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field

import lk_catalog
import lk_engines
import lk_http
import lk_results

# Seed, then the merge (person 3 to scale 10, person 5 added), then the delete of person 2.
END_STATE = (4, 40)
READER_STEPS = (
    "read-duckdb",
    "read-pyiceberg",
    "list-tables",
    "deny-other-table-duckdb",
    "deny-other-table-pyiceberg",
    "deny-insert-duckdb",
    "deny-insert-pyiceberg",
    "deny-delete-duckdb",
    "deny-create-duckdb",
    "deny-drop-duckdb",
    "state-after-deny",
)


class StepError(RuntimeError):
    """A step broke off, so the later steps cannot run.

    Attributes:
        step: The name of the step.
    """

    def __init__(self, step: str, detail: str) -> None:
        """Keep the step and the detail."""
        super().__init__(detail)
        self.step = step


@contextmanager
def step(name: str) -> Generator[None]:
    """Turn every error inside a step into a ``StepError`` with its name.

    Raises:
        StepError: The block raised an error.
    """
    try:
        yield
    except Exception as err:
        raise StepError(name, f"{type(err).__name__}: {err}") from err


@dataclass(frozen=True)
class Actor:
    """An account with its engine login and a token for direct calls.

    Attributes:
        login: The login for the engines.
        token: The access token.
    """

    login: lk_engines.Login
    token: str = field(repr=False)


@dataclass(frozen=True)
class Scene:
    """The two accounts of the checks and the tables they work on.

    Attributes:
        reader: The account that may only read persons.
        writer: The account that owns the tables.
        tables: The path of the tables of the namespace in the catalog API.
    """

    reader: Actor
    writer: Actor
    tables: str


@dataclass(frozen=True)
class Call:
    """A direct call to Lakekeeper."""

    method: str
    path: str
    body: dict[str, object] | None = None


@dataclass(frozen=True)
class Attempt:
    """An action that Lakekeeper must refuse to the reader.

    Attributes:
        step: The name of the step.
        engine: Runs the action in an engine, and returns whether it failed and its text.
        marker: The part of the engine text that shows a refusal by Lakekeeper.
        probe: The same action as a direct call, sent as the reader.
        control: The call that the writer must be able to do.
    """

    step: str
    engine: Callable[[], tuple[bool, str]]
    marker: str
    probe: Call
    control: Call


def send(actor: Actor, call: Call) -> lk_http.Reply:
    """Send a direct call to Lakekeeper as an account."""
    return lk_http.call(call.method, f"{lk_catalog.LAKEKEEPER_URL}{call.path}", actor.token, call.body)


def check_state(
    phase: str, name: str, read: Callable[[lk_engines.Login], tuple[tuple[int, int], str]], login: lk_engines.Login
) -> None:
    """Record whether an account reads the end state of persons."""
    try:
        state, form = read(login)
    except Exception as err:  # noqa: BLE001 - an engine error is the finding of this step
        lk_results.record(phase, name, "fails", f"{type(err).__name__}: {err}")
        return
    outcome: lk_results.Outcome = lk_engines.login_outcome(form) if state == END_STATE else "fails"
    lk_results.record(phase, name, outcome, f"count, sum = {state}, expected {END_STATE}; login: {form}")


def _table_names(actor: Actor, tables: str) -> list[str]:
    """Return the names of the tables that an account sees in the namespace."""
    listed = lk_http.checked(send(actor, Call("GET", tables)), f"list tables as {actor.login.account.name}")
    return sorted(str(entry["name"]) for entry in lk_http.objects(listed.get("identifiers")))


def check_refusal(phase: str, attempt: Attempt, scene: Scene) -> int:
    """Try an action as the reader in an engine and directly, and record whether Lakekeeper refuses it.

    Args:
        phase: The phase of the spike.
        attempt: The action.
        scene: The accounts.

    Returns:
        The number of objects that the engine left in the bucket.
    """
    s3 = scene.reader.login.s3
    before = lk_catalog.count_objects(s3)
    try:
        failed, text = attempt.engine()
    except lk_engines.LoginError as err:
        lk_results.record(phase, attempt.step, "fails", f"the engine login failed, so nothing was refused: {err}")
        return 0
    left = lk_catalog.count_objects(s3) - before
    probe = send(scene.reader, attempt.probe)
    control = send(scene.writer, attempt.control)
    refused = failed and attempt.marker in text
    if failed and not refused:
        text = f"failed without {attempt.marker!r}, so this is no refusal by Lakekeeper: {text}"
    refusal = lk_results.Refusal(refused, text, probe=(probe.status, probe.text), control=control.status)
    lk_results.record(phase, attempt.step, *lk_results.judge_refusal(refusal))
    return left


def _attempts(scene: Scene) -> tuple[Attempt, ...]:
    """Return the actions that Lakekeeper must refuse to the reader."""
    login = scene.reader.login
    forbidden = "Forbidden_403"
    persons, salaries = f"{scene.tables}/persons", f"{scene.tables}/salaries"
    # An empty commit: Lakekeeper checks the privilege, and the writer changes no rows with it.
    commit = Call("POST", persons, {"requirements": [], "updates": []})
    field_id = {"id": 1, "name": "person_id", "required": False, "type": "long"}
    schema = {"type": "struct", "schema-id": 0, "fields": [field_id]}
    # Staged, so the control leaves no table behind.
    create = Call("POST", scene.tables, {"name": "lezer_tabel", "stage-create": True, "schema": schema})
    read = Call("GET", salaries)

    def sql(statement: str) -> Callable[[], tuple[bool, str]]:
        return lambda: lk_engines.try_duckdb(login, statement)

    return (
        Attempt(
            "deny-other-table-duckdb",
            sql(f"SELECT count(*) FROM lk.{lk_engines.SALARIES}"),  # noqa: S608 - fixed name
            "Table with name salaries does not exist",
            read,
            read,
        ),
        Attempt(
            "deny-other-table-pyiceberg",
            lambda: lk_engines.try_pyiceberg(login, lk_engines.read_table, lk_engines.SALARIES),
            "NoSuchTableError",
            read,
            read,
        ),
        Attempt(
            "deny-insert-duckdb",
            sql(f"INSERT INTO lk.{lk_engines.PERSONS} VALUES (9, 'ORG-ICT', 'Ivo', 5)"),  # noqa: S608 - fixed name
            forbidden,
            commit,
            commit,
        ),
        Attempt(
            "deny-insert-pyiceberg",
            lambda: lk_engines.try_pyiceberg(login, lk_engines.append_person, lk_engines.PERSONS),
            "TableActionForbidden",
            commit,
            commit,
        ),
        Attempt(
            "deny-delete-duckdb",
            sql(f"DELETE FROM lk.{lk_engines.PERSONS}"),  # noqa: S608 - fixed name
            forbidden,
            commit,
            commit,
        ),
        Attempt(
            "deny-create-duckdb",
            sql("CREATE TABLE lk.spike.lezer_tabel (person_id BIGINT)"),
            forbidden,
            create,
            create,
        ),
        # The control only reads, because a DROP by the writer would remove the table.
        Attempt(
            "deny-drop-duckdb",
            sql(f"DROP TABLE lk.{lk_engines.PERSONS}"),
            forbidden,
            Call("DELETE", persons),
            Call("GET", persons),
        ),
    )


def check_reader(phase: str, scene: Scene) -> None:
    """Record what the reader can read, and whether Lakekeeper refuses the rest.

    Args:
        phase: The phase of the spike.
        scene: The accounts and the tables.

    Raises:
        StepError: A direct call or the object store cannot be reached.
    """
    check_state(phase, "read-duckdb", lk_engines.duckdb_state, scene.reader.login)
    check_state(phase, "read-pyiceberg", lk_engines.pyiceberg_state, scene.reader.login)
    with step("list-tables"):
        try:
            seen, present = (_table_names(actor, scene.tables) for actor in (scene.reader, scene.writer))
        except RuntimeError as err:
            lk_results.record(phase, "list-tables", "fails", str(err))
        else:
            worked = seen == ["persons"] and present == ["persons", "salaries"]
            detail = f"the reader sees {json.dumps(seen)}, the writer sees {json.dumps(present)}"
            lk_results.record(phase, "list-tables", "works" if worked else "fails", detail)
    attempts = _attempts(scene)
    with step(attempts[0].step):
        visible = send(scene.reader, Call("GET", f"{scene.tables}/persons")).status
        before = lk_catalog.count_objects(scene.reader.login.s3) if visible == lk_results.HTTP_OK else 0
    if visible != lk_results.HTTP_OK:
        # Without the read privilege every call gives 404, and that proves no refusal of a write.
        for name in lk_results.steps_after(READER_STEPS, "list-tables"):
            lk_results.record(phase, name, "not-reached", f"the reader gets HTTP {visible} on persons")
        return
    left: dict[str, int] = {}
    for attempt in attempts:
        with step(attempt.step):
            left[attempt.step] = check_refusal(phase, attempt, scene)
    with step("state-after-deny"):
        state, _ = lk_engines.duckdb_state(scene.writer.login)
        after = lk_catalog.count_objects(scene.reader.login.s3)
        orphans = {name: count for name, count in left.items() if count}
        detail = (
            f"count, sum = {state}, expected {END_STATE}; objects in the bucket before/after {before}/{after}; "
            f"left by refused engine actions {json.dumps(orphans)}, by the direct calls {after - before - sum(left.values())}"
        )
        lk_results.record(phase, "state-after-deny", "works" if state == END_STATE else "fails", detail)
