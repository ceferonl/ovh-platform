# SPDX-License-Identifier: MPL-2.0
"""Offline tests of the Lakekeeper authorization spike (#389): its modules, the Compose file and the just recipes."""

import base64
import importlib
import importlib.util
import json
import logging
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE = REPO_ROOT / "spikes" / "lakekeeper-authz" / "compose.yml"
JUSTFILE = REPO_ROOT / "Justfile"
SPIKE = REPO_ROOT / "spikes" / "lakekeeper-authz"


def load(name: str) -> ModuleType:
    """Import a module of the spike."""
    sys.path.insert(0, str(SPIKE))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(SPIKE))


results = load("lk_results")
http = load("lk_http")
zitadel = load("lk_zitadel")
catalog = load("lk_catalog")
engines = load("lk_engines")
checks = load("lk_checks")


def load_spike() -> ModuleType:
    """Import the entry point under its own name, because other spikes also have a ``spike.py``."""
    spec = importlib.util.spec_from_file_location("lakekeeper_authz_spike", SPIKE / "spike.py")
    assert spec
    assert spec.loader
    spike = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(spike)
    return spike


def compose() -> dict:
    """Load the Compose file of the spike."""
    return yaml.safe_load(COMPOSE.read_text())


def recipe(name: str) -> str:
    """Return the text of a just recipe, from its header to the first empty line."""
    match = re.search(rf"^{re.escape(name)}[ :].*?(?=\n\s*\n|\Z)", JUSTFILE.read_text(), re.MULTILINE | re.DOTALL)
    assert match, f"recipe {name} not found"
    return match[0]


def test_compose_project_is_separate() -> None:
    """The spike runs as its own Compose project, apart from the demo stack."""
    assert compose()["name"] == "srdp-lakekeeper-authz-spike"


def test_compose_publishes_no_ports() -> None:
    """No spike service publishes a host port."""
    assert [n for n, s in compose()["services"].items() if "ports" in s] == []


def test_services_set_no_new_privileges() -> None:
    """Every spike service runs with no-new-privileges."""
    assert all("no-new-privileges:true" in s.get("security_opt", []) for s in compose()["services"].values())


def test_lakekeeper_uses_openfga_and_zitadel() -> None:
    """Lakekeeper checks tokens of Zitadel and keeps privileges in OpenFGA."""
    env = compose()["services"]["lakekeeper"]["environment"]
    assert env["LAKEKEEPER__AUTHZ_BACKEND"] == "openfga"
    assert env["LAKEKEEPER__OPENID_PROVIDER_URI"] == "http://zitadel:8080"
    assert "ZITADEL_PROJECT_ID" in env["LAKEKEEPER__OPENID_AUDIENCE"]
    assert "ZITADEL_PROJECT_ID" in env["LAKEKEEPER__OPENID_ROLES_CLAIM"]


def test_lakekeeper_waits_for_its_providers() -> None:
    """Lakekeeper reads Zitadel and OpenFGA once at its start, so both must be healthy."""
    depends_on = compose()["services"]["lakekeeper"]["depends_on"]
    assert {depends_on[name]["condition"] for name in ("zitadel", "openfga")} == {"service_healthy"}


def test_openfga_keeps_grants_in_postgres() -> None:
    """The privileges survive a restart of OpenFGA."""
    assert compose()["services"]["openfga"]["environment"]["OPENFGA_DATASTORE_ENGINE"] == "postgres"


def test_run_starts_from_fresh_install() -> None:
    """The run recipe removes containers and volumes before it starts the stack."""
    body = recipe("spike-lakekeeper-authz-run")
    assert body.index("down -v --remove-orphans") < body.index("up -d --wait")


def test_run_knows_project_before_lakekeeper() -> None:
    """Lakekeeper never starts with the placeholder audience."""
    body = recipe("spike-lakekeeper-authz-run")
    assert body.index("export LAKEKEEPER_AUTHZ_SPIKE_ZITADEL_PROJECT_ID") < body.index("up -d --wait lakekeeper")


def test_run_restarts_openfga_before_lakekeeper() -> None:
    """Lakekeeper restarts only when OpenFGA is ready again."""
    body = recipe("spike-lakekeeper-authz-run")
    assert body.index("restart openfga") < body.index("up -d --wait openfga\n") < body.index("restart lakekeeper")


@pytest.mark.parametrize("status", [403, 404])
def test_refusal_by_lakekeeper_works(status: int) -> None:
    """An engine error counts when the probe is 403 or 404 and the writer gets through."""
    refusal = results.Refusal(
        engine_refused=True, engine_text="Forbidden by engine", probe=(status, "TableActionForbidden"), control=200
    )
    outcome, detail = results.judge_refusal(refusal)
    assert outcome == "works"
    assert all(text in detail for text in (str(status), "TableActionForbidden", "Forbidden by engine"))


def test_refusal_needs_a_working_control() -> None:
    """A 404 for the writer too means a missing table, not a refusal."""
    assert (
        results.judge_refusal(results.Refusal(engine_refused=True, engine_text="x", probe=(404, "x"), control=404))[0]
        == "fails"
    )


def test_engine_error_alone_is_no_refusal() -> None:
    """An engine error without a 403 or 404 of Lakekeeper fails."""
    assert (
        results.judge_refusal(
            results.Refusal(engine_refused=True, engine_text="S3 timeout", probe=(200, ""), control=200)
        )[0]
        == "fails"
    )


def test_engine_that_gets_through_fails() -> None:
    """An engine that does the action fails, whatever the probe says."""
    assert (
        results.judge_refusal(
            results.Refusal(engine_refused=False, engine_text="4 rows", probe=(403, "x"), control=200)
        )[0]
        == "fails"
    )


def test_long_texts_keep_the_verdict_facts() -> None:
    """Long error texts do not push the control status or the engine text out of the RESULT line."""
    refusal = results.Refusal(
        engine_refused=True, engine_text="engine " + "e" * 900, probe=(403, "probe " + "p" * 900), control=200
    )
    detail = results.short(results.judge_refusal(refusal)[1])
    assert all(text in detail for text in ("403", "probe p", "control 200", "engine e"))


def test_short_masks_tokens_and_secrets() -> None:
    text = results.short("Bearer abc.def eyJhbGciOi.eyJzdWIi.c2ln client_secret=hunter2&x=1")
    assert not any(secret in text for secret in ("abc.def", "eyJhbGciOi", "hunter2"))


@pytest.mark.parametrize(
    "text",
    [
        'client_secret="hunter2"',
        '{"clientSecret":"hunter2"}',
        '{"client_secret": "hunter2"}',
        "X-Amz-Signature=hunter2",
        "X-Amz-Credential=hunter2&x=1",
        "X-Amz-Security-Token=hunter2",
        r"""{"message": "{\"client_secret\": \"hunter2\"}"}""",
        r"""{"message": "{\"clientSecret\":\"hunter2\"}"}""",
        "Authorization: Basic hunter2==",
        "{'Authorization': 'Basic hunter2'}",
        "CREATE SECRET s (CLIENT_ID 'id', CLIENT_SECRET 'hunter2')",
        "SECRET 'hunter2'",
        "TOKEN 'hunter2'",
        'credential="id:hunter2"',
        "{'credential': 'id:hunter2'}",
        '{"access_token": "hunter2"}',
        '{"aws-secret-access-key": "hunter2"}',
        '{"secret-access-key":"hunter2"}',
        "s3.secret-access-key=hunter2",
        "SECRET_ACCESS_KEY 'hunter2'",
        "s3_secret_access_key='hunter2'",
        '{"secret_access_key": "hunter2"}',
    ],
)
def test_short_masks_other_secret_forms(text: str) -> None:
    """Each secret shape of an error text is masked."""
    assert "hunter2" not in results.short(text)


def test_short_keeps_prose() -> None:
    """Words like token without a quote or "=" after them are not a secret."""
    text = "token expired: NoSuchTableException, the secret is wrong and credential checks failed"
    assert results.short(text) == text


def test_engine_text_gets_the_rest() -> None:
    """The engine text fills what the probe and control parts leave of 600 characters."""
    refusal = results.Refusal(engine_refused=True, engine_text="e" * 900, probe=(403, "x"), control=200)
    detail = results.judge_refusal(refusal)[1]
    assert len(detail) == 600
    assert detail.count("e" * 500) == 1


def test_jwt_claims_rejects_a_non_object() -> None:
    payload = base64.urlsafe_b64encode(b"[1]").decode()
    with pytest.raises(ValueError, match="not an object"):
        results.jwt_claims(f"h.{payload}.s")


def test_short_cuts_after_600_characters() -> None:
    assert results.short("a" * 700) == "a" * 600


def test_record_logs_one_masked_line(caplog: pytest.LogCaptureFixture) -> None:
    """A RESULT line has a fixed key order and no secret."""
    with caplog.at_level(logging.INFO):
        results.record("auth", "token", "fails", "client_secret=hunter2")
    (message,) = caplog.messages
    line = json.loads(message.removeprefix("RESULT "))
    assert message.startswith("RESULT ")
    assert list(line) == ["phase", "step", "outcome", "detail"]
    assert line["detail"] == "client_secret=***"


def test_jwt_claims_pads_the_payload() -> None:
    """A payload without Base64 padding is read."""
    payload = base64.urlsafe_b64encode(b'{"sub":"42"}').decode().rstrip("=")
    assert results.jwt_claims(f"h.{payload}.s") == {"sub": "42"}


def test_missing_grants_names_the_lost_one() -> None:
    found = [{"type": "select", "role": "r1"}, {"type": "ownership", "user": "oidc~1"}]
    assert results.missing_grants(found, {("select", "r1"), ("describe", "r1")}) == {("describe", "r1")}


def test_scope_asks_audience_and_roles() -> None:
    assert zitadel.scope("123") == ("openid urn:zitadel:iam:org:project:id:123:aud urn:zitadel:iam:org:projects:roles")


def test_account_repr_hides_the_secret() -> None:
    assert "hunter2" not in repr(zitadel.Account("lezer", "lezer", "hunter2", "42"))


def test_reply_repr_hides_the_body() -> None:
    """A token reply does not show its body in a traceback."""
    assert "hunter2" not in repr(http.Reply(200, '{"access_token":"hunter2"}'))


def test_s3_keys_repr_hides_both_keys() -> None:
    text = repr(catalog.S3Keys("hunter2", "hunter3"))
    assert "hunter2" not in text
    assert "hunter3" not in text


@pytest.mark.parametrize("status", [200, 204, 302, 404])
def test_reply_ok_means_2xx(status: int) -> None:
    assert http.Reply(status, "").ok is (status < 300)


def test_checked_masks_and_names_the_action() -> None:
    with pytest.raises(RuntimeError, match=r"create role: HTTP 409") as err:
        http.checked(http.Reply(409, "client_secret=hunter2"), "create role")
    assert "hunter2" not in str(err.value)


@pytest.mark.parametrize(("text", "body"), [("", {}), ('{"id":"r1"}', {"id": "r1"})])
def test_checked_returns_the_body(text: str, body: dict[str, str]) -> None:
    """An empty body of a 204 reads as an empty object."""
    assert http.checked(http.Reply(200, text), "x") == body


def test_checked_rejects_a_non_object() -> None:
    with pytest.raises(RuntimeError, match="not a JSON object"):
        http.checked(http.Reply(200, "[1]"), "x")


def test_user_id_names_the_oidc_subject() -> None:
    assert catalog.user_id("42") == "oidc~42"


def test_project_prints_only_the_id(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The run recipe reads the project id from stdout."""
    spike = load_spike()
    monkeypatch.setattr(zitadel, "ensure_project", lambda: "123")
    spike.main(["project"])
    assert capsys.readouterr().out == "123\n"


def test_fresh_secret_is_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zitadel takes a moment before it accepts a new client secret."""
    replies = iter([http.Reply(400, "Errors.User.Machine.Secret.NotExisting"), http.Reply(200, "{}")])
    monkeypatch.setattr(zitadel, "token", lambda _account, _scope: next(replies))
    monkeypatch.setattr(zitadel.time, "sleep", lambda _seconds: None)
    assert zitadel.first_token(zitadel.Account("lezer", "lezer", "x", ""), "openid").status == 200


def test_fresh_secret_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    """A refused secret ends with the answer of Zitadel after a fixed number of tries."""
    calls: list[str] = []
    monkeypatch.setattr(zitadel, "token", lambda _account, scope: calls.append(scope) or http.Reply(401, "no"))
    monkeypatch.setattr(zitadel.time, "sleep", lambda _seconds: None)
    assert zitadel.first_token(zitadel.Account("lezer", "lezer", "x", ""), "openid").status == 401
    assert len(calls) == zitadel.TOKEN_TRIES


def test_run_stops_without_project_id() -> None:
    """The run recipe checks the project id before it exports the audience of Lakekeeper."""
    body = recipe("spike-lakekeeper-authz-run")
    assert body.index('[ -z "$project" ]') < body.index("export LAKEKEEPER_AUTHZ_SPIKE_ZITADEL_PROJECT_ID")


def test_steps_after_names_the_rest() -> None:
    assert results.steps_after(("a", "b", "c"), "a") == ("b", "c")


@pytest.mark.parametrize(
    ("value", "shape"),
    [
        (None, "absent"),
        ({"lezer": {"1": "x"}}, "object with keys ['lezer']"),
        (["lezer"], "array ['lezer']"),
        ("lezer", "string 'lezer'"),
    ],
)
def test_claim_shape_names_the_json_type(value: object, shape: str) -> None:
    assert results.claim_shape(value) == shape


def refuse_login() -> str:
    """Fail as an engine whose login form is refused."""
    msg = "invalid_client"
    raise ValueError(msg)


def test_first_login_form_has_a_plain_text() -> None:
    assert engines.first_form((("form 1", lambda: "con"), ("form 2", refuse_login))) == ("con", "form 1")


def test_later_login_form_names_the_error() -> None:
    """A workaround names the error of each earlier form."""
    found, text = engines.first_form((("form 1", refuse_login), ("form 2", lambda: "con")))
    assert found == "con"
    assert text == "form 2, after form 1 failed: ValueError: invalid_client"


def test_no_login_form_raises() -> None:
    with pytest.raises(engines.LoginError, match=r"form 1 failed: ValueError: invalid_client"):
        engines.first_form((("form 1", refuse_login),))


def scene() -> object:
    """Return a scene with two actors without real credentials."""
    keys = catalog.S3Keys("k", "s")
    actors = [
        checks.Actor(engines.Login(zitadel.Account(name, name, "x", "1"), "openid", keys), name)
        for name in ("lezer", "schrijver")
    ]
    return checks.Scene(*actors, tables="/t")


def outcomes(caplog: pytest.LogCaptureFixture) -> dict[str, str]:
    """Return the outcome per step of the logged RESULT lines."""
    lines = [json.loads(m.removeprefix("RESULT ")) for m in caplog.messages if m.startswith("RESULT ")]
    return {line["step"]: line["outcome"] for line in lines}


def test_failed_engine_login_is_no_refusal(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """An engine that cannot log in fails, also when Lakekeeper refuses the direct call."""

    def no_login() -> tuple[bool, str]:
        msg = "form 1 failed"
        raise engines.LoginError(msg)

    monkeypatch.setattr(catalog, "count_objects", lambda _s3: 0)
    monkeypatch.setattr(http, "call", lambda *args: http.Reply(200 if args[2] == "schrijver" else 403, ""))
    call = checks.Call("GET", "/t/salaries")
    with caplog.at_level(logging.INFO):
        checks.check_refusal("run", checks.Attempt("deny", no_login, "Forbidden_403", call, call), scene())
    assert outcomes(caplog) == {"deny": "fails"}


def test_blind_reader_proves_no_refusal(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """A reader that cannot see persons gets a 404 on everything, so no refusal counts."""
    monkeypatch.setattr(http, "call", lambda *args: http.Reply(200 if args[2] == "schrijver" else 404, "{}"))
    monkeypatch.setattr(engines, "duckdb_state", lambda _login: ((0, 0), "x"))
    monkeypatch.setattr(engines, "pyiceberg_state", lambda _login: ((0, 0), "x"))
    with caplog.at_level(logging.INFO):
        checks.check_reader("run", scene())
    found = outcomes(caplog)
    assert tuple(found) == checks.READER_STEPS
    assert {o for step, o in found.items() if step.startswith("deny") or step == "state-after-deny"} == {"not-reached"}


def set_spike_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set the variables that the runner container gets from Compose."""
    for name in ("ZITADEL_PROJECT_ID", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(f"LAKEKEEPER_AUTHZ_SPIKE_{name}", "x")


def test_failed_setup_ends_the_phase(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """A failed setup step is logged, the later steps are not reached, and the exit code is 1."""
    spike = load_spike()

    def fail(_project: str, _s3: object) -> None:
        with checks.step("setup"):
            msg = "HTTP 409 client_secret=hunter2"
            raise RuntimeError(msg)

    set_spike_environment(monkeypatch)
    monkeypatch.setitem(spike.PHASES, "run", (spike.RUN_STEPS, fail))
    with caplog.at_level(logging.INFO):
        assert spike.main(["run"]) == 1
    found = outcomes(caplog)
    assert found.pop("setup") == "fails"
    assert tuple(found) == spike.RUN_STEPS[3:]
    assert set(found.values()) == {"not-reached"}
    assert "hunter2" not in caplog.text


def test_failed_check_keeps_exit_zero(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """A check that fails is a finding, so the recipe goes on with the restart."""
    spike = load_spike()

    def no_read(_login: object) -> tuple[tuple[int, int], str]:
        msg = "read refused"
        raise RuntimeError(msg)

    def check(_project: str, _s3: object) -> None:
        checks.check_state("run", "read-duckdb", no_read, scene().reader.login)

    set_spike_environment(monkeypatch)
    monkeypatch.setitem(spike.PHASES, "run", (spike.RUN_STEPS, check))
    with caplog.at_level(logging.INFO):
        assert spike.main(["run"]) == 0
    assert outcomes(caplog) == {"read-duckdb": "fails"}


FORBIDDEN = "Request returned a non-200 status code (Forbidden_403)."


@pytest.mark.parametrize(
    ("text", "outcome"),
    [
        (FORBIDDEN, "works"),
        ("x" * 700 + FORBIDDEN, "works"),
        ("IOException: Could not connect to http://silo:9000 (S3)", "fails"),
    ],
)
def test_refusal_needs_the_engine_marker(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, text: str, outcome: str
) -> None:
    """An S3 error next to a 403 probe is no refusal, and the marker is sought in the full text."""
    monkeypatch.setattr(catalog, "count_objects", lambda _s3: 0)
    monkeypatch.setattr(http, "call", lambda *args: http.Reply(200 if args[2] == "schrijver" else 403, ""))
    call = checks.Call("POST", "/t/persons")
    with caplog.at_level(logging.INFO):
        checks.check_refusal("run", checks.Attempt("deny", lambda: (True, text), "Forbidden_403", call, call), scene())
    assert outcomes(caplog) == {"deny": outcome}
    assert ("without 'Forbidden_403'" in caplog.text) is (outcome == "fails")


@pytest.mark.parametrize(
    ("form", "outcome"),
    [(engines.DUCKDB_LOGIN, "works"), ("secret with an own TOKEN, after x failed", "works-with-workaround")],
)
def test_read_names_a_login_workaround(caplog: pytest.LogCaptureFixture, form: str, outcome: str) -> None:
    with caplog.at_level(logging.INFO):
        checks.check_state("run", "read-duckdb", lambda _login: (checks.END_STATE, form), scene().reader.login)
    assert outcomes(caplog) == {"read-duckdb": outcome}


def test_role_claim_holds_the_project() -> None:
    assert zitadel.role_claim("123") == "urn:zitadel:iam:org:project:123:roles"


def test_attempts_pair_probe_and_control() -> None:
    """Each refusal has the direct call and the control of the plan, and the marker of its engine."""
    read, commit = ("GET", "/t/salaries", None), ("POST", "/t/persons", {"requirements": [], "updates": []})
    found = {
        a.step: (a.marker, *((c.method, c.path, c.body) for c in (a.probe, a.control)))
        for a in checks._attempts(scene())
    }
    create = found.pop("deny-create-duckdb")
    assert found == {
        "deny-other-table-duckdb": ("Table with name salaries does not exist", read, read),
        "deny-other-table-pyiceberg": ("NoSuchTableError", read, read),
        "deny-insert-duckdb": ("Forbidden_403", commit, commit),
        "deny-insert-pyiceberg": ("TableActionForbidden", commit, commit),
        "deny-delete-duckdb": ("Forbidden_403", commit, commit),
        "deny-drop-duckdb": ("Forbidden_403", ("DELETE", "/t/persons", None), ("GET", "/t/persons", None)),
    }
    marker, probe, control = create
    assert marker == "Forbidden_403"
    assert probe == control
    assert probe[:2] == ("POST", "/t")
    assert probe[2]["stage-create"] is True
