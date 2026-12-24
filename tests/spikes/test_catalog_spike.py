# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: ARG002, D102, D107
"""Static checks of the data catalog spike (#168): the Compose file and the just recipes."""

import importlib
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import dagster as dg
import httpx
import pytest
import yaml
from pydantic import SecretStr

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE = REPO_ROOT / "spikes" / "datacatalogus" / "compose.yml"
JUSTFILE = REPO_ROOT / "Justfile"
SPIKE = REPO_ROOT / "spikes" / "datacatalogus"
CONTRACTS = REPO_ROOT / "projects" / "hhs-hr" / "contracts"


def load(name: str) -> ModuleType:
    """Import a module of the spike."""
    sys.path.insert(0, str(SPIKE))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(SPIKE))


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
    assert compose()["name"] == "srdp-catalog-spike"


def test_compose_publishes_no_ports() -> None:
    """No spike service publishes a host port."""
    assert [n for n, s in compose()["services"].items() if "ports" in s] == []


def test_services_set_no_new_privileges() -> None:
    """Every spike service runs with no-new-privileges."""
    services = compose()["services"].values()
    assert all("no-new-privileges:true" in s.get("security_opt", []) for s in services)


def test_images_pinned_by_digest() -> None:
    """Every image of the spike carries a digest."""
    services = compose()["services"].items()
    assert [n for n, s in services if "image" in s and "@sha256:" not in s["image"]] == []


def test_compose_uses_no_demo_files() -> None:
    """No service extends or mounts a file of the demo stack."""
    text = COMPOSE.read_text()
    assert "deploy/docker" not in text
    assert "config/traefik" not in text
    assert "extends" not in text


def test_run_starts_from_fresh_install() -> None:
    """spike-catalog-run removes the volumes of an earlier run before it starts."""
    body = recipe("spike-catalog-run")
    assert "--profile openmetadata --profile datahub --profile run down -v --remove-orphans" in body


def test_run_rejects_unknown_catalog() -> None:
    """spike-catalog-run exits with 2 for a catalog other than the two names."""
    assert 'echo "catalog must be openmetadata or datahub" >&2; exit 2' in recipe("spike-catalog-run")


def test_down_removes_volumes_and_secret() -> None:
    """spike-catalog-down removes the volumes and the secret file."""
    body = recipe("spike-catalog-down")
    assert "down -v --remove-orphans" in body
    assert "rm -f" in body


def test_down_keeps_logs_and_exports() -> None:
    """spike-catalog-down removes .data/catalog-spike/run and never .data/catalog-spike/out."""
    body = recipe("spike-catalog-down")
    assert ".data/catalog-spike/run" in body
    assert ".data/catalog-spike/out" not in body


def test_compose_shares_no_names() -> None:
    """No service sets container_name, and no network or volume sets an explicit name."""
    spec = compose()
    assert [n for n, s in spec["services"].items() if "container_name" in s] == []
    assert [n for n, v in (spec.get("networks") or {}).items() if v and "name" in v] == []
    assert [n for n, v in (spec.get("volumes") or {}).items() if v and "name" in v] == []


def test_dagster_and_runner_mount_out() -> None:
    """Both dagster and runner mount the host folder .data/catalog-spike/out on /out."""
    services = compose()["services"]
    assert all(any(str(v).endswith(":/out") for v in services[n]["volumes"]) for n in ("dagster", "runner"))


def test_run_calls_om_ingest_and_mutation() -> None:
    """The run recipe registers OpenMetadata tables and mutates the source between the runner phases."""
    body = recipe("spike-catalog-run")
    assert body.count("run --rm dagster -m om_ingest") == 2
    assert "run --rm dagster -m seed mutate-fte" in body
    chain, edit, compare = (body.index(f"run {{{{catalog}}}} {phase}") for phase in ("chain", "edit", "compare"))
    assert chain < edit < compare


def test_dagster_starts_only_on_request() -> None:
    """Dagster has its own profile, so a catalog profile start leaves it out."""
    assert compose()["services"]["dagster"]["profiles"] == ["dagster"]


def test_run_starts_dagster_with_its_profile() -> None:
    """Every dagster call of the run recipe passes the dagster profile."""
    body = recipe("spike-catalog-run")
    assert 'dagster=("${compose[@]}" --profile dagster)' in body
    assert '"${compose[@]}" run --rm dagster' not in body
    assert '"${compose[@]}" up -d --wait dagster' not in body


def employee_spec(columns: list[str] | None = None) -> dg.AssetSpec:
    """Build a gold/hr_employee spec, with a column schema when columns are given."""
    metadata = {}
    if columns is not None:
        schema = dg.TableSchema(columns=[dg.TableColumn(name, "string") for name in columns])
        metadata["dagster/column_schema"] = schema
    return dg.AssetSpec(dg.AssetKey(["gold", "hr_employee"]), metadata=metadata)


def schema_of(spec: dg.AssetSpec) -> dict[str, dg.TableColumn]:
    """Return the columns of the schema of a spec by name."""
    return {column.name: column for column in spec.metadata["dagster/column_schema"].columns}


def contracts() -> dict:
    """Load the contracts of hhs-hr."""
    return load("contracts").load_contracts(CONTRACTS)


def test_load_contract_reads_columns() -> None:
    """The contract of hr_employee gives its names and its column descriptions."""
    table = load("contracts").load_contract(CONTRACTS / "hr_employee.yaml")
    assert table.physical_name == "gold.hr_employee"
    assert table.business_name == "Medewerker"
    assert table.columns["employee_id"].startswith("Het personeelsnummer is de businesssleutel")


def test_with_contract_sets_descriptions() -> None:
    """A gold asset gets the table and column descriptions of its contract."""
    table = contracts()["gold.hr_employee"]
    spec = load("contracts").with_contract(employee_spec(["employee_id", "unknown_col"]), contracts())
    columns = schema_of(spec)
    assert spec.description == table.description
    assert columns["employee_id"].description == table.columns["employee_id"]
    assert columns["unknown_col"].description is None


def test_with_contract_drops_unknown_column() -> None:
    """A contract column that the asset lacks does not appear in the schema."""
    spec = load("contracts").with_contract(employee_spec(["employee_id"]), contracts())
    assert list(schema_of(spec)) == ["employee_id"]


def test_with_contract_leaves_other_assets() -> None:
    """An asset without a contract comes back unchanged."""
    spec = dg.AssetSpec(dg.AssetKey(["gold", "other"]), description="own")
    assert load("contracts").with_contract(spec, contracts()) == spec


class RecordingClient:
    """An OpenMetadata client that records the calls and answers every GET with an id."""

    def __init__(self) -> None:
        """Start with no calls."""
        self.calls: list[tuple[str, str, object]] = []

    def call(self, method: str, path: str, body: object = None) -> object:
        """Record the call."""
        self.calls.append((method, path, body))
        return {"id": "table-id"} if method == "GET" else None


def test_om_ingest_marks_each_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two om_ingest runs with the same tables give two different run ids in sourceHash and in om-ingest.json."""
    monkeypatch.syspath_prepend(str(SPIKE))
    setup = importlib.import_module("etl.openmetadata_setup")
    om_ingest = load("om_ingest")
    column = setup.SourceColumn
    ducklake = [
        column(schema_name="bronze", table_name=f"hr_{t}", column_name="id", data_type="VARCHAR") for t in setup.TABLES
    ]
    source = [column(schema_name="public", table_name=t, column_name="id", data_type="text") for t in setup.TABLES]
    seen = []
    for run_id in ("run-1", "run-2"):
        client = RecordingClient()
        assert om_ingest.ingest(client, ducklake, source, tmp_path, run_id) == []
        hashes = {
            body["sourceHash"] for method, path, body in client.calls if path == "/api/v1/tables" and method == "PUT"
        }
        assert hashes == {run_id}
        seen.append(json.loads((tmp_path / "om-ingest.json").read_text())["run_id"])
    assert seen == ["run-1", "run-2"]


def test_om_ingest_sends_a_description(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each table PUT carries a description with the run id, so a second run competes with a steward edit."""
    monkeypatch.syspath_prepend(str(SPIKE))
    setup = importlib.import_module("etl.openmetadata_setup")
    om_ingest = load("om_ingest")
    column = setup.SourceColumn
    ducklake = [
        column(schema_name="bronze", table_name=f"hr_{t}", column_name="id", data_type="VARCHAR") for t in setup.TABLES
    ]
    source = [column(schema_name="public", table_name=t, column_name="id", data_type="text") for t in setup.TABLES]
    client = RecordingClient()
    om_ingest.ingest(client, ducklake, source, tmp_path, "run-7")
    puts = [body for method, path, body in client.calls if path == "/api/v1/tables" and method == "PUT"]
    assert puts
    assert all("run-7" in body["description"] for body in puts)


def test_with_contract_builds_schema_from_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real gold.hr_employee spec of etl.definitions gets one column per contract column."""
    for name, value in {
        "HR_SOURCE_DSN": "postgresql://u:p@127.0.0.1:1/none",
        "MARQUEZ_URL": "http://marquez.invalid",
        "DUCKLAKE_PG_PASSWORD": "pw",
        "ODS_PG_USER": "ods_writer",
        "ODS_PG_PASSWORD": "pw",
    }.items():
        monkeypatch.setenv(name, value)
    defs = importlib.reload(importlib.import_module("etl.definitions")).defs
    spec = next(s for a in defs.assets for s in a.specs if s.key.path == ["gold", "hr_employee"])
    assert "dagster/column_schema" not in spec.metadata
    table = contracts()["gold.hr_employee"]
    columns = schema_of(load("contracts").with_contract(spec, contracts()))
    assert list(columns) == list(table.columns)
    assert columns["employee_id"].type == "string"
    assert columns["employee_id"].description == table.columns["employee_id"]


def catalog_env(monkeypatch: pytest.MonkeyPatch, catalog: str) -> None:
    """Set the environment that catalog_defs needs to import."""
    for name, value in {
        "HR_SOURCE_DSN": "postgresql://u:p@127.0.0.1:1/none",
        "MARQUEZ_URL": "http://marquez.invalid",
        "DUCKLAKE_PG_PASSWORD": "pw",
        "ODS_PG_USER": "ods_writer",
        "ODS_PG_PASSWORD": "pw",
        "CATALOG_SPIKE_CONTRACTS_DIR": str(CONTRACTS),
        "CATALOG_SPIKE_OM_BOT_TOKEN": "bot",
        "CATALOG_SPIKE_DATAHUB_TOKEN": "unset",
        "CATALOG_SPIKE_CATALOG": catalog,
    }.items():
        monkeypatch.setenv(name, value)
    sys.modules.pop("catalog_defs", None)
    importlib.reload(importlib.import_module("etl.definitions"))


def test_catalog_defs_openmetadata(monkeypatch: pytest.MonkeyPatch) -> None:
    """With openmetadata the defs hold its sensor, no schedule and the contract text on gold.hr_employee."""
    catalog_env(monkeypatch, "openmetadata")
    defs = load("catalog_defs").defs
    assert "catalog_spike_openmetadata_sensor" in {s.name for s in defs.sensors}
    assert not defs.schedules
    spec = next(s for a in defs.assets for s in a.specs if s.key.path == ["gold", "hr_employee"])
    assert spec.description == contracts()["gold.hr_employee"].description


def test_catalog_defs_has_one_definitions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Dagster loads the module only with one Definitions object at module scope."""
    catalog_env(monkeypatch, "openmetadata")
    module = load("catalog_defs")
    assert [name for name, value in vars(module).items() if isinstance(value, dg.Definitions)] == ["defs"]


def test_catalog_defs_rejects_unknown_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unknown CATALOG_SPIKE_CATALOG makes the import raise ValueError."""
    catalog_env(monkeypatch, "bogus")
    with pytest.raises(ValueError, match="bogus"):
        load("catalog_defs")


def test_auth_request_id_from_redirect() -> None:
    """The id is the authRequest value of the login redirect."""
    assert load("zitadel").auth_request_id("http://login.invalid/login?authRequest=V2_123") == "V2_123"


def test_auth_request_id_missing_fails() -> None:
    """A redirect without authRequest raises, and the message has no query."""
    with pytest.raises(ValueError, match=r"http://login\.invalid/login") as error:
        load("zitadel").auth_request_id("http://login.invalid/login?x=1")
    assert "x=1" not in str(error.value)


def test_role_keys_from_map_claim() -> None:
    """The role keys are the keys of the roles claim."""
    claims = {"urn:zitadel:iam:org:project:roles": {"catalog-steward": {"1": "org"}}}
    assert load("zitadel").role_keys(claims) == ["catalog-steward"]


def test_role_keys_missing_claim() -> None:
    """A token without the roles claim gives an empty list."""
    assert load("zitadel").role_keys({}) == []


def test_role_keys_ignores_non_map_claim() -> None:
    """A roles claim that is not a map gives an empty list."""
    assert load("zitadel").role_keys({"urn:zitadel:iam:org:project:roles": ["x"]}) == []


def test_redact_removes_tokens() -> None:
    """Bearer tokens and client secrets leave the text."""
    text = "Authorization: Bearer abc.def.ghi client_secret=s3cr3t"
    assert "abc.def.ghi" not in load("results").redact(text)
    assert "s3cr3t" not in load("results").redact(text)


def test_recorder_logs_redacted_result(caplog: pytest.LogCaptureFixture) -> None:
    """A RESULT line has the catalog, the question and a redacted detail."""
    caplog.set_level("INFO")
    results = load("results")
    results.Recorder("datahub")(2, "login", "werkt", "Bearer abc.def client_secret=zzz")
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("RESULT "))
    data = json.loads(line.removeprefix("RESULT "))
    assert (data["catalog"], data["question"], data["operation"], data["status"]) == ("datahub", 2, "login", "werkt")
    assert "abc.def" not in data["detail"]
    assert "zzz" not in data["detail"]


def test_browser_login_sequence() -> None:
    """The login follows redirects to login.invalid, makes a session, finishes the request and follows the callback."""
    zitadel = load("zitadel")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        if request.url.host == "openmetadata" and request.url.path == "/start":
            return httpx.Response(302, headers={"location": "http://zitadel:8080/oauth/v2/authorize?x=1"})
        if request.url.path == "/oauth/v2/authorize":
            return httpx.Response(302, headers={"location": "http://login.invalid/login?authRequest=V2_9"})
        if request.url.path == "/v2/sessions":
            assert request.headers["authorization"] == "Bearer pat"
            body = json.loads(request.content)
            assert body["checks"]["user"]["loginName"] == "steward"
            assert body["checks"]["password"]["password"] == "pw"  # noqa: S105
            return httpx.Response(201, json={"sessionId": "S1", "sessionToken": "T1"})
        if request.url.path == "/v2/oidc/auth_requests/V2_9":
            assert request.headers["authorization"] == "Bearer pat"
            assert json.loads(request.content) == {"session": {"sessionId": "S1", "sessionToken": "T1"}}
            return httpx.Response(200, json={"callbackUrl": "http://openmetadata:8585/callback?code=c"})
        if request.url.path == "/callback":
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    user = zitadel.Credentials(username="steward", password=SecretStr("pw"))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        response = zitadel.browser_login(client, "http://openmetadata:8585/start", user, SecretStr("pat"))
    assert response.status_code == 200
    assert seen == [
        "GET /start",
        "GET /oauth/v2/authorize",
        "POST /v2/sessions",
        "POST /v2/oidc/auth_requests/V2_9",
        "GET /callback",
    ]


def test_om_login_takes_token_from_fragment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The login starts at OpenMetadata, stops at the redirect with a fragment and uses its ID token."""
    om = load("openmetadata_probe")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.url.host} {request.url.path}")
        if request.url.path == "/api/v1/auth/login":
            assert request.url.params["redirectUri"] == "http://openmetadata:8585/auth/callback"
            return httpx.Response(302, headers={"location": "http://zitadel:8080/oauth/v2/authorize?state=om"})
        if request.url.path == "/oauth/v2/authorize":
            return httpx.Response(302, headers={"location": "http://login.invalid/login?authRequest=V2_9"})
        if request.url.path == "/v2/sessions":
            return httpx.Response(201, json={"sessionId": "S1", "sessionToken": "T1"})
        if request.url.path == "/v2/oidc/auth_requests/V2_9":
            return httpx.Response(200, json={"callbackUrl": "http://openmetadata:8585/callback?code=c&state=om"})
        if request.url.path == "/callback":
            return httpx.Response(302, headers={"location": "/auth/callback#id_token=tok.en.x&email=s%40x&name=s"})
        return httpx.Response(404)

    real_client = httpx.Client
    monkeypatch.setattr(
        om.httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs)
    )
    probe = om.OpenMetadataProbe(load("probe").OidcApp(client_id="c", client_secret=SecretStr("s")), SecretStr("pat"))
    session = probe.login(load("zitadel").Credentials(username="steward", password=SecretStr("pw")))
    assert session.headers["authorization"] == "Bearer tok.en.x"
    assert seen[0] == "openmetadata /api/v1/auth/login"
    assert seen[-1] == "openmetadata /callback"


def test_browser_login_error_hides_secrets() -> None:
    """A failed session call raises without the password or the token in the message."""
    zitadel = load("zitadel")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/sessions":
            return httpx.Response(400, json={"message": "bad"})
        return httpx.Response(302, headers={"location": "http://login.invalid/login?authRequest=V2_9"})

    user = zitadel.Credentials(username="steward", password=SecretStr("pw-secret"))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client, pytest.raises(RuntimeError) as error:
        zitadel.browser_login(client, "http://openmetadata:8585/start", user, SecretStr("pat-secret"))
    assert "pw-secret" not in str(error.value)
    assert "pat-secret" not in str(error.value)


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ('{"access_token": "eyJabc.def.ghi", "x": 1}', "eyJabc.def.ghi"),
        ("id_token=eyJid.tok.en&state=1", "eyJid.tok.en"),
        ("refresh_token=r3fresh", "r3fresh"),
        ('{"sessionToken": "sess-tok"}', "sess-tok"),
        ('{"clientSecret": "cl1ent-s3cret"}', "cl1ent-s3cret"),
        ("password=hunter2", "hunter2"),
    ],
)
def test_redact_removes_token_key_forms(text: str, secret: str) -> None:
    """Prefixed keys, camelCase keys, key=value and JSON forms lose their value."""
    assert secret not in load("results").redact(text)


PEOPLE_ENV = {
    "CATALOG_SPIKE_STEWARD_USER": "steward",
    "CATALOG_SPIKE_STEWARD_PASSWORD": "pw-steward",
    "CATALOG_SPIKE_READER_USER": "reader",
    "CATALOG_SPIKE_READER_PASSWORD": "pw-reader",
    "CATALOG_SPIKE_ADMIN_USER": "catalog-admin",
    "CATALOG_SPIKE_ADMIN_PASSWORD": "pw-admin",
}


class FakeProbe:
    """Catalog probe that records its calls and answers from fixed values."""

    export_api = "GET /fake/export"
    steward_role = "FakeSteward"
    ingestion_workaround: str | None = None

    def __init__(self, tmp_path: Path, markers: list[str] | None = None) -> None:
        self.calls: list[str] = []
        self.out = tmp_path
        self.markers = markers or ["m1"]
        self.denied_status = 403
        self.marker_error = ""
        self.failing_users: set[str] = set()
        self.glossary_status = 200
        self.changes: dict[str, dict] = {}
        self.import_reply: object = None
        self.role_work: str | None = "role set by hand; default role removed"
        self.table = load("probe").CatalogTable(description="d", owners=["steward"], glossary_terms=["HR.Medewerker"])

    def login(self, user: object) -> httpx.Client:
        name = user.username  # ty: ignore[unresolved-attribute]
        self.calls.append(f"login {name}")
        return httpx.Client(headers={"x-user": name})

    def whoami(self, session: httpx.Client) -> str:
        name = session.headers["x-user"]
        self.calls.append(f"whoami {name}")
        if name in self.failing_users:
            msg = "401"
            raise RuntimeError(msg)
        return name

    def bootstrap_login(self) -> httpx.Client:
        return httpx.Client()

    def bootstrap(self, admin: httpx.Client) -> str:
        return "token"

    def assign_roles(self, admin: httpx.Client, users: dict[str, str]) -> str | None:
        self.calls.append(f"assign_roles {sorted(users.items())}")
        return self.role_work

    def ingestion_marker(self, admin: httpx.Client, table: str) -> str:
        self.calls.append("ingestion_marker")
        if self.marker_error:
            raise FileNotFoundError(self.marker_error)
        return self.markers.pop(0) if len(self.markers) > 1 else self.markers[0]

    def ingestion_info(self, admin: httpx.Client, table: str) -> str:
        return "version=1"

    def versions(self, admin: httpx.Client) -> str:
        return "fake 1.0"

    def wait_for_table(self, admin: httpx.Client, table: str) -> None:
        self.calls.append("wait_for_table")

    def read_table(self, session: httpx.Client, table: str) -> object:
        self.calls.append("read_table")
        return self.table

    def edit_table(self, session: httpx.Client, table: str, change: object) -> int:
        who = session.headers["x-user"]
        self.calls.append(f"edit {who}")
        # The fake takes the change untyped, because the spike modules load at run time.
        self.changes[who] = change.model_dump()  # ty: ignore[unresolved-attribute]
        return 200 if who == "steward" else self.denied_status

    def ensure_glossary_term(self, session: httpx.Client, glossary: str, term: str) -> int:
        who = session.headers["x-user"]
        self.calls.append(f"ensure_glossary_term {who}")
        return self.glossary_status if who == "steward" else 201

    def asset_checks(self, session: httpx.Client, table: str) -> list[str]:
        self.calls.append("asset_checks")
        return ["employment_status_matches_source", "organisation_tree_is_valid"]

    def import_contract(self, session: httpx.Client, table: str, source: Path) -> object:
        self.calls.append("import_contract")
        return self.import_reply

    def contract_fields(self, session: httpx.Client, table: str) -> list[str]:
        self.calls.append("contract_fields")
        return ["employee_id"]

    def export(self, session: httpx.Client, table: str, target: Path) -> Path:
        self.calls.append("export")
        target.write_text("{}")
        return target


class FakeChain:
    """Chain runner with a fixed status."""

    def __init__(self, status: str) -> None:
        self.status = status

    def run_chain(self) -> object:
        return load("probe").ChainRun(run_id="run-1", status=self.status)


@pytest.fixture
def phase_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> Path:
    """Set the person variables and the out dir, and capture INFO logs."""
    for key, value in PEOPLE_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("CATALOG_SPIKE_OUT_DIR", str(tmp_path))
    monkeypatch.setattr(load("probe"), "MARKER_TIMEOUT_S", 0.0)
    caplog.set_level("INFO")
    return tmp_path


def results(caplog: pytest.LogCaptureFixture) -> list[dict]:
    """Return the RESULT lines of the log as dicts."""
    return [json.loads(r.getMessage()[7:]) for r in caplog.records if r.getMessage().startswith("RESULT ")]


def run_phase(phase: str, probe: FakeProbe, chain: str = "SUCCESS") -> None:
    """Run one phase of the fake probe."""
    probe_mod = load("probe")
    probe_mod.run_phase(phase, probe, load("results").Recorder("fake"), FakeChain(chain))


def test_lost_fields_none_when_equal() -> None:
    """Equal tables lose nothing."""
    probe = load("probe")
    t = probe.CatalogTable(description="d", owners=["steward"], glossary_terms=["HR.Medewerker"])
    assert probe.lost_fields(t, t) == []


def test_lost_fields_names_dropped_term() -> None:
    """A dropped glossary term is named."""
    probe = load("probe")
    before = probe.CatalogTable(description="d", owners=["steward"], glossary_terms=["HR.Medewerker"])
    after = before.model_copy(update={"glossary_terms": []})
    assert probe.lost_fields(before, after) == ["glossary_terms"]


def test_edit_phase_order(phase_env: Path) -> None:
    """The fake sees logins, the table wait, the default reader edit, roles, checks, edits and the state in order."""
    probe = FakeProbe(phase_env)
    run_phase("edit", probe)
    calls = probe.calls
    assert calls.index("whoami reader") < calls.index("wait_for_table") < calls.index("edit reader")
    assert calls.index("whoami catalog-admin") < calls.index(
        "assign_roles [('reader', 'reader'), ('steward', 'steward')]"
    )
    assert calls.index("assign_roles [('reader', 'reader'), ('steward', 'steward')]") < calls.index("edit steward")
    for earlier in ("wait_for_table", "import_contract", "contract_fields", "asset_checks"):
        assert calls.index(earlier) < calls.index("edit steward")
    assert calls.index("edit reader") < calls.index("assign_roles [('reader', 'reader'), ('steward', 'steward')]")
    last_reader = len(calls) - 1 - calls[::-1].index("edit reader")
    assert calls.index("edit steward") < last_reader < calls.index("read_table")
    state = json.loads((phase_env / "state-fake.json").read_text())
    assert state["marker"] == "m1"
    assert state["before"]["glossary_terms"] == ["HR.Medewerker"]


def test_edit_phase_records_each_question(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The edit phase records roles by way, checks, edits and the denied edit."""
    run_phase("edit", FakeProbe(phase_env))
    by_op = {r["operation"]: r for r in results(caplog)}
    assert by_op["role steward"]["status"] == "werkt met omweg"
    assert by_op["asset checks"]["status"] == "werkt"
    assert by_op["edit table steward"]["question"] == 1
    assert by_op["edit table reader"]["status"] == "werkt met omweg"


def test_role_detail_comes_from_probe(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The role results carry the manual work that the probe names."""
    run_phase("edit", FakeProbe(phase_env))
    role = next(r for r in results(caplog) if r["operation"] == "role reader")
    assert role["status"] == "werkt met omweg"
    assert "default role removed" in role["detail"]


def test_reader_tries_description_only(phase_env: Path) -> None:
    """The reader tries a new description only, so a refused owner or term change cannot hide an allowed edit."""
    probe = FakeProbe(phase_env)
    run_phase("edit", probe)
    reader, steward = probe.changes["reader"], probe.changes["steward"]
    assert reader["owners"] == []
    assert reader["glossary_terms"] == []
    assert reader["description"] != steward["description"]


def test_om_edit_patches_given_fields() -> None:
    """An edit with only a description sends one patch operation, on the description."""
    om = load("openmetadata_probe")
    sent: list[list[dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PATCH":
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"id": "t1", "tags": []})

    session = httpx.Client(base_url=om.OM_URL, transport=httpx.MockTransport(handler))
    probe = load("probe")
    om_probe = om.OpenMetadataProbe(probe.OidcApp(client_id="c", client_secret=SecretStr("s")), SecretStr("pat"))
    assert om_probe.edit_table(session, "gold.hr_employee", probe.CatalogTable(description="new")) == 200
    assert sent == [[{"op": "add", "path": "/description", "value": "new"}]]


def test_denied_glossary_falls_back_to_admin(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A steward without create right gets the term from the admin, recorded as a workaround."""
    probe = FakeProbe(phase_env)
    probe.glossary_status = 403
    run_phase("edit", probe)
    assert "ensure_glossary_term catalog-admin" in probe.calls
    term = next(r for r in results(caplog) if r["operation"] == "ensure glossary term")
    assert term["status"] == "werkt met omweg"
    assert "HTTP 403" in term["detail"]


def test_failed_import_names_the_reason(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A refused contract import is faalt with the message of the catalog in the detail."""
    probe = FakeProbe(phase_env)
    probe.import_reply = load("probe").ImportReply(code=400, message="Unsupported ODCS version v3.2.0")
    run_phase("edit", probe)
    found = next(r for r in results(caplog) if r["operation"] == "contract import")
    assert found["status"] == "faalt"
    assert "Unsupported ODCS version v3.2.0" in found["detail"]


def test_compare_waits_for_new_marker(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """An unchanged ingestion marker gives status faalt with detail no new ingestion, and no lost_fields result."""
    run_phase("edit", FakeProbe(phase_env))
    caplog.clear()
    run_phase("compare", FakeProbe(phase_env, markers=["m1"]))
    found = results(caplog)
    assert any(r["status"] == "faalt" and r["detail"] == "no new ingestion" for r in found)
    assert not any(r["operation"] == "lost fields" for r in found)


def test_compare_with_new_marker_compares(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A changed marker leads to an empty lost_fields result and an export file."""
    run_phase("edit", FakeProbe(phase_env))
    caplog.clear()
    run_phase("compare", FakeProbe(phase_env, markers=["m2"]))
    by_op = {r["operation"]: r for r in results(caplog)}
    assert by_op["lost fields"]["status"] == "werkt"
    assert (phase_env / "export-fake.json").exists()


def test_failed_admin_login_stops_edit(phase_env: Path) -> None:
    """A failed whoami of catalog-admin makes the edit phase exit 1 before any edit."""
    probe = FakeProbe(phase_env)
    probe.failing_users = {"catalog-admin"}
    with pytest.raises(SystemExit) as stop:
        run_phase("edit", probe)
    assert stop.value.code == 1
    assert not [c for c in probe.calls if c.startswith("edit")]


def test_reader_success_records_fails(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A 2xx on the edit by reader gives a RESULT with status faalt for question 2."""
    probe = FakeProbe(phase_env)
    probe.denied_status = 200
    run_phase("edit", probe)
    denied = [r for r in results(caplog) if r["operation"] == "edit table reader"]
    assert [(r["question"], r["status"]) for r in denied] == [(2, "faalt")]


def test_reader_denied_without_login_is_not_refusal(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A reader whose login failed gives no refusal result."""
    probe = FakeProbe(phase_env)
    probe.failing_users = {"reader"}
    run_phase("edit", probe)
    assert "edit reader" not in probe.calls
    assert not [r for r in results(caplog) if r["operation"] == "edit table reader" and r["status"] == "werkt"]


def test_chain_failure_exits_one(phase_env: Path) -> None:
    """A chain run that does not end in SUCCESS stops the recipe."""
    with pytest.raises(SystemExit) as stop:
        run_phase("chain", FakeProbe(phase_env), chain="FAILURE")
    assert stop.value.code == 1


def test_chain_success_records_werkt(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A successful chain run is one werkt result."""
    run_phase("chain", FakeProbe(phase_env))
    assert [r["status"] for r in results(caplog)] == ["werkt"]


def test_spike_imports_in_isolation(tmp_path: Path) -> None:
    """spike.py imports its sibling modules when started as python spike.py from the spike directory."""
    code = "import runpy, sys; sys.argv=['spike.py','--help']; runpy.run_path('spike.py', run_name='__main__')"
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], cwd=SPIKE, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    assert "zitadel" in done.stdout


def test_compare_without_marker_file_still_exports(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A marker read that raises gives a faalt RESULT, and export and versions still run."""
    run_phase("edit", FakeProbe(phase_env))
    caplog.clear()
    probe = FakeProbe(phase_env)
    probe.marker_error = "om-ingest.json"
    run_phase("compare", probe)
    by_op = {r["operation"]: r for r in results(caplog)}
    assert by_op["ingestion marker"]["status"] == "faalt"
    assert "export" in probe.calls
    assert by_op["versions"]["status"] == "info"


def test_compare_without_state_is_a_result(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A missing state file gives a faalt RESULT and no traceback."""
    run_phase("compare", FakeProbe(phase_env))
    assert [(r["operation"], r["status"]) for r in results(caplog)] == [("read state", "faalt")]


def test_unchanged_marker_still_exports(phase_env: Path) -> None:
    """No new ingestion skips only the comparison."""
    run_phase("edit", FakeProbe(phase_env))
    probe = FakeProbe(phase_env, markers=["m1"])
    run_phase("compare", probe)
    assert "export" in probe.calls
    assert "read_table" not in probe.calls


def test_chain_exception_is_a_result(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A chain runner that raises gives a faalt RESULT before exit 1."""

    class Broken:
        def run_chain(self) -> str:
            msg = "dagster down"
            raise ConnectionError(msg)

    with pytest.raises(SystemExit) as stop:
        load("probe").run_phase("chain", FakeProbe(phase_env), load("results").Recorder("fake"), Broken())
    assert stop.value.code == 1
    assert results(caplog)[0]["status"] == "faalt"


def test_runner_mounts_pat_and_contracts() -> None:
    """The runner reads the PAT files under /zitadel-pat and the contracts under /contracts."""
    volumes = compose()["services"]["runner"]["volumes"]
    assert "zitadel-pat:/zitadel-pat:ro" in volumes
    assert "../../projects/hhs-hr/contracts:/contracts:ro" in volumes


def datahub_search(urns: list[str]) -> httpx.Client:
    """Return a session whose GraphQL search finds the given dataset URNs."""
    dh = load("datahub_probe")
    hits = [{"entity": {"urn": urn}} for urn in urns]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"search": {"searchResults": hits}}})

    return httpx.Client(base_url=dh.FRONTEND, transport=httpx.MockTransport(handler))


def test_dh_dataset_urn_matches_exact_name() -> None:
    """A search that also finds bronze.hr_employee returns the gold dataset."""
    dh = load("datahub_probe")
    bronze = "urn:li:dataset:(urn:li:dataPlatform:dagster,bronze.hr_employee,PROD)"
    gold = "urn:li:dataset:(urn:li:dataPlatform:dagster,gold.hr_employee,PROD)"
    assert dh.dataset_urn(datahub_search([bronze, gold]), "gold.hr_employee") == gold


def test_dh_dataset_urn_without_match_fails() -> None:
    """A search that finds only other datasets raises LookupError."""
    dh = load("datahub_probe")
    other = "urn:li:dataset:(urn:li:dataPlatform:dagster,gold.hr_employment,PROD)"
    with pytest.raises(LookupError):
        dh.dataset_urn(datahub_search([other]), "gold.hr_employee")


def test_dataset_name_joins_two_part_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """A two-part asset key gives the dataset name that the probe looks up."""
    catalog_env(monkeypatch, "openmetadata")
    assert load("catalog_defs").dataset_name(["gold", "hr_employee"]) == "gold.hr_employee"


def test_reader_default_edit_before_roles(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The first reader edit has no workaround, because it runs before the roles change."""
    run_phase("edit", FakeProbe(phase_env))
    default = next(r for r in results(caplog) if r["operation"] == "edit table reader default")
    assert (default["question"], default["status"], default["detail"]) == (2, "werkt", "refused with HTTP 403")


def test_reader_refusal_names_workaround(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A refusal after roles set by hand is werkt met omweg and names that work."""
    run_phase("edit", FakeProbe(phase_env))
    after = next(r for r in results(caplog) if r["operation"] == "edit table reader")
    assert after["status"] == "werkt met omweg"
    assert "only after the workaround: role set by hand" in after["detail"]


def test_reader_refusal_without_workaround(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A refusal with roles from the claim is plain werkt."""
    probe = FakeProbe(phase_env)
    probe.role_work = None
    run_phase("edit", probe)
    after = next(r for r in results(caplog) if r["operation"] == "edit table reader")
    assert (after["status"], after["detail"]) == ("werkt", "refused with HTTP 403")


def test_dh_graphql_error_without_code_raises() -> None:
    """A GraphQL validation error without a code raises with its message."""
    dh = load("datahub_probe")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errors": [{"message": "Unknown field type", "extensions": {}}]})

    session = httpx.Client(base_url=dh.FRONTEND, transport=httpx.MockTransport(handler))
    with pytest.raises(dh.GraphQLError, match="Unknown field type"):
        dh.graphql_status(session, "mutation { x }")


def test_dh_graphql_error_code_is_status() -> None:
    """A GraphQL error with code 403 gives status 403."""
    dh = load("datahub_probe")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errors": [{"message": "Unauthorized", "extensions": {"code": 403}}]})

    session = httpx.Client(base_url=dh.FRONTEND, transport=httpx.MockTransport(handler))
    assert dh.graphql_status(session, "mutation { x }") == 403


def test_dh_marker_is_newest_producing_run() -> None:
    """The marker is the name of the newest run that produced the dataset."""
    dh = load("datahub_probe")
    gold = "urn:li:dataset:(urn:li:dataPlatform:dagster,gold.hr_employee,PROD)"

    def handler(request: httpx.Request) -> httpx.Response:
        if "search" in json.loads(request.content)["query"]:
            return httpx.Response(200, json={"data": {"search": {"searchResults": [{"entity": {"urn": gold}}]}}})
        runs = {"total": 2, "runs": [{"name": "run-2.catalog_defs/gold__hr_employee"}]}
        dataset = {"lastIngested": None, "properties": {"description": None}, "runs": runs}
        return httpx.Response(200, json={"data": {"dataset": dataset}})

    session = httpx.Client(base_url=dh.FRONTEND, transport=httpx.MockTransport(handler))
    probe = load("probe")
    dh_probe = dh.DataHubProbe(
        probe.OidcApp(client_id="c", client_secret=SecretStr("s")),
        SecretStr("pat"),
        load("zitadel").Credentials(username="datahub", password=SecretStr("pw")),
    )
    assert dh_probe.ingestion_marker(session, "gold.hr_employee") == "run-2.catalog_defs/gold__hr_employee"
    assert dh_probe.ingestion_info(session, "gold.hr_employee") == (
        "lastIngested=None ingestion description=None runs=2 latest=run-2.catalog_defs/gold__hr_employee"
    )


def test_dh_role_detail_names_sso_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    """A role set by hand names the groups that the SSO login gave, or none."""
    dh = load("datahub_probe")
    assigned: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "batchAssignRole" in body["query"]:
            assigned.append(body["variables"]["input"])
            return httpx.Response(200, json={"data": {"batchAssignRole": True}})
        return httpx.Response(200, json={"data": {"corpUser": {"relationships": {"relationships": []}}}})

    session = httpx.Client(base_url=dh.FRONTEND, transport=httpx.MockTransport(handler))
    probe = load("probe")
    dh_probe = dh.DataHubProbe(
        probe.OidcApp(client_id="c", client_secret=SecretStr("s")),
        SecretStr("pat"),
        load("zitadel").Credentials(username="datahub", password=SecretStr("pw")),
    )
    monkeypatch.setattr(dh_probe, "bootstrap_login", lambda: session)
    detail = dh_probe.assign_roles(session, {"reader": "reader"})
    assert assigned == [{"roleUrn": "urn:li:dataHubRole:Reader", "actors": ["urn:li:corpuser:reader"]}]
    assert detail is not None
    assert detail.endswith("groups from the Zitadel roles claim: none")


def test_ingestion_workaround_marks_table_wait(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A probe with an ingestion workaround records the table wait as werkt met omweg with that workaround."""
    probe = FakeProbe(phase_env)
    probe.ingestion_workaround = "custom converter"
    run_phase("edit", probe)
    wait = next(r for r in results(caplog) if r["operation"] == "wait for table")
    assert (wait["status"], wait["detail"]) == ("werkt met omweg", "gold.hr_employee; custom converter")


def test_table_wait_without_workaround(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A probe without an ingestion workaround records the table wait as werkt."""
    run_phase("edit", FakeProbe(phase_env))
    wait = next(r for r in results(caplog) if r["operation"] == "wait for table")
    assert (wait["status"], wait["detail"]) == ("werkt", "gold.hr_employee")


def test_probes_name_ingestion_workaround() -> None:
    """DataHub names the custom converter, OpenMetadata has no ingestion workaround."""
    assert "asset_keys_to_dataset_urn_converter" in load("datahub_probe").DataHubProbe.ingestion_workaround
    assert load("openmetadata_probe").OpenMetadataProbe.ingestion_workaround is None


def test_steward_details_name_hand_set_role(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """With roles set by hand, the steward results name the role and keep the measured status."""
    run_phase("edit", FakeProbe(phase_env))
    by_op = {r["operation"]: r for r in results(caplog)}
    note = ", steward role FakeSteward set by hand"
    assert (by_op["edit table steward"]["status"], by_op["edit table steward"]["detail"]) == (
        "werkt",
        f"HTTP 200{note}",
    )
    assert by_op["ensure glossary term"]["detail"] == f"HTTP 200{note}"


def test_steward_details_without_hand_set_role(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """With roles from the claim, the steward results carry only the HTTP status."""
    probe = FakeProbe(phase_env)
    probe.role_work = None
    run_phase("edit", probe)
    by_op = {r["operation"]: r for r in results(caplog)}
    assert by_op["edit table steward"]["detail"] == "HTTP 200"


def test_chain_detail_names_run_id(phase_env: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The chain result names the Dagster run id."""
    run_phase("chain", FakeProbe(phase_env))
    assert results(caplog)[0]["detail"] == "status SUCCESS, Dagster run run-1"


def test_datahub_sensor_gets_converter(monkeypatch: pytest.MonkeyPatch) -> None:
    """make_datahub_sensor passes a converter that maps gold/hr_employee to the dagster dataset URN."""
    catalog_env(monkeypatch, "openmetadata")
    defs_module = load("catalog_defs")
    captured: dict = {}

    def fake_module(name: str, **attrs: object) -> None:
        module = ModuleType(name)
        for key, value in attrs.items():
            setattr(module, key, value)
        monkeypatch.setitem(sys.modules, name, module)

    def source_config(**kwargs: object) -> dict:
        captured.update(kwargs)
        return kwargs

    def dataset_urn(**kwargs: object) -> dict:
        return kwargs

    def client_config(**kwargs: object) -> dict:
        return kwargs

    def plugin_sensor(config: object, **kwargs: object) -> str:
        return "sensor"

    fake_module("datahub.ingestion.graph.config", DatahubClientConfig=client_config)
    fake_module("datahub.utilities.urns.dataset_urn", DatasetUrn=dataset_urn)
    fake_module("datahub_dagster_plugin.client.dagster_generator", DatahubDagsterSourceConfig=source_config)
    fake_module("datahub_dagster_plugin.sensors.datahub_sensors", make_datahub_sensor=plugin_sensor)
    assert defs_module.make_datahub_sensor("token") == "sensor"
    converter = captured["asset_keys_to_dataset_urn_converter"]
    assert converter(["gold", "hr_employee"]) == {"platform": "dagster", "name": "gold.hr_employee", "env": "PROD"}
