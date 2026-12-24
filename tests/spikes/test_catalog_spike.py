# SPDX-License-Identifier: MPL-2.0
"""Static checks of the data catalog spike (#168): the Compose file and the just recipes."""

import importlib
import json
import re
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
