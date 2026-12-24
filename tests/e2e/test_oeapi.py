import base64
import socket
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from oeapi import (
    NO_ROLE_ACCOUNT,
    OEAPI_MEDIA_TYPE,
    PROBLEM_MEDIA_TYPE,
    ROLE_ACCOUNT,
    DemoSettings,
    OeapiClient,
    OeapiContractError,
    OeapiValidator,
    ServiceAccount,
    demo_http_client,
    fetch_token,
    load_accounts,
    load_validator,
    read_env_key,
)
from srdp.setup.local_secrets import DEMO_ACCOUNTS

BASE_URL = "https://api.example.test"
PERSON_ID = "123e4567-e89b-12d3-a456-426614174000"
ORG_ID = "123e4567-e89b-12d3-a456-123514174000"
PAGE = {"pageSize": 10, "pageNumber": 1, "hasPreviousPage": False, "hasNextPage": False}
VALID_PERSON = {
    "personId": PERSON_ID,
    "primaryCode": {"codeType": "identifier", "code": "E1"},
    "surname": "Jansen",
    "activeEnrolment": False,
}
VALID_ORGANISATION = {
    "organisationId": ORG_ID,
    "organisationType": "department",
    "name": [{"language": "nl-NL", "value": "Afdeling"}],
    "primaryCode": {"codeType": "identifier", "code": "OU1"},
}
VALID_PROBLEM = {
    "type": "https://api.example.test/problems/x",
    "title": "Problem",
    "status": 401,
}


@pytest.fixture(scope="module")
def validator() -> OeapiValidator:
    return load_validator(BASE_URL)


def _check(
    validator: OeapiValidator,
    path: str,
    body: dict,
    *,
    status: int = 200,
    media_type: str = OEAPI_MEDIA_TYPE,
    headers: dict[str, str] | None = None,
) -> None:
    request = httpx.Request("GET", f"{BASE_URL}{path}", headers=headers)
    response = httpx.Response(status, json=body, headers={"content-type": media_type})
    validator.validate(request, response)


def _page(*items: dict) -> dict:
    return {**PAGE, "items": list(items)}


def test_valid_person_list_passes(validator):
    _check(validator, "/persons", _page(VALID_PERSON))


def test_person_detail_passes(validator):
    _check(validator, f"/persons/{PERSON_ID}", VALID_PERSON)


def test_organisation_list_and_detail_pass(validator):
    _check(validator, "/organisations", _page(VALID_ORGANISATION))
    _check(validator, f"/organisations/{ORG_ID}", VALID_ORGANISATION)


@pytest.mark.parametrize(
    "extra",
    [{"x-ceda-hr": {"fte": 1.0}}, {"ext": {"x-ceda-hr": {"fte": 1.0}}}],
    ids=["top-level", "ext"],
)
def test_extra_x_ceda_hr_field_passes(validator, extra):
    _check(validator, "/persons", _page({**VALID_PERSON, **extra}))


@pytest.mark.parametrize("status", [401, 403, 404])
def test_problem_passes(validator, status):
    _check(
        validator,
        "/persons",
        {**VALID_PROBLEM, "status": status},
        status=status,
        media_type=PROBLEM_MEDIA_TYPE,
    )


def test_media_type_with_charset_is_valid(validator):
    _check(
        validator,
        "/persons",
        _page(VALID_PERSON),
        media_type=f"{OEAPI_MEDIA_TYPE}; charset=utf-8",
    )


def _assert_invalid_body(excinfo, path):
    assert type(excinfo.value.__cause__).__name__ == "InvalidData"
    assert f"InvalidSchemaValue) at body path {path}" in str(excinfo.value)


def test_missing_active_enrolment_fails(validator):
    person = {k: v for k, v in VALID_PERSON.items() if k != "activeEnrolment"}
    with pytest.raises(OeapiContractError) as excinfo:
        _check(validator, "/persons", _page(person))
    _assert_invalid_body(excinfo, "items/0")


def test_missing_name_fails(validator):
    organisation = {k: v for k, v in VALID_ORGANISATION.items() if k != "name"}
    with pytest.raises(OeapiContractError) as excinfo:
        _check(validator, "/organisations", _page(organisation))
    _assert_invalid_body(excinfo, "items/0")


def test_missing_has_next_page_fails(validator):
    body = {k: v for k, v in _page(VALID_PERSON).items() if k != "hasNextPage"}
    with pytest.raises(OeapiContractError) as excinfo:
        _check(validator, "/persons", body)
    _assert_invalid_body(excinfo, "<root>")


def test_person_id_not_uuid_fails(validator):
    with pytest.raises(OeapiContractError) as excinfo:
        _check(validator, "/persons", _page({**VALID_PERSON, "personId": "nope"}))
    _assert_invalid_body(excinfo, "items/0/personId")


def test_problem_without_title_fails(validator):
    problem = {k: v for k, v in VALID_PROBLEM.items() if k != "title"}
    with pytest.raises(OeapiContractError) as excinfo:
        _check(
            validator,
            "/persons",
            problem,
            status=401,
            media_type=PROBLEM_MEDIA_TYPE,
        )
    _assert_invalid_body(excinfo, "<root>")


def test_plain_json_media_type_fails(validator):
    with pytest.raises(OeapiContractError) as excinfo:
        _check(
            validator,
            "/persons",
            _page(VALID_PERSON),
            media_type="application/json",
        )
    cause = excinfo.value.__cause__
    assert cause is not None
    assert type(cause.__cause__).__name__ == "MediaTypeNotFound"


def test_error_names_path_not_headers(validator):
    with pytest.raises(OeapiContractError) as excinfo:
        _check(
            validator,
            "/persons",
            {},
            headers={"Authorization": "Bearer secret-token"},
        )
    assert "secret-token" not in str(excinfo.value)
    assert "/persons" in str(excinfo.value)


ACCOUNTS_TEXT = (
    "CLIENT_ID_WITH_ROLE=id-role\n"
    "CLIENT_SECRET_WITH_ROLE=secret-role\n"
    "CLIENT_ID_NO_ROLE=id-norole\n"
    "CLIENT_SECRET_NO_ROLE=secret-norole\n"
)
DOMAIN = "srdp.example.test"


def _settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DemoSettings:
    monkeypatch.setenv("SRDP_DOMAIN", DOMAIN)
    monkeypatch.setenv("SRDP_PROJECT_ID", "123")
    return DemoSettings()


def test_load_accounts_reads_four_keys(tmp_path):
    path = tmp_path / "accounts.secrets"
    path.write_text(ACCOUNTS_TEXT)
    with_role, no_role = load_accounts(path)
    assert (with_role.name, with_role.client_id) == ("hhs-demo-client", "id-role")
    assert with_role.client_secret.get_secret_value() == "secret-role"
    assert (no_role.name, no_role.client_id) == ("hhs-demo-norole", "id-norole")
    assert no_role.client_secret.get_secret_value() == "secret-norole"


def test_missing_key_names_key_only(tmp_path):
    path = tmp_path / "accounts.secrets"
    path.write_text(ACCOUNTS_TEXT.replace("CLIENT_SECRET_NO_ROLE=secret-norole\n", ""))
    with pytest.raises(ValueError, match="CLIENT_SECRET_NO_ROLE") as excinfo:
        load_accounts(path)
    message = str(excinfo.value)
    assert str(path) in message
    assert "secret-role" not in message
    assert "id-role" not in message


def test_missing_file_names_path(tmp_path):
    path = tmp_path / "absent.secrets"
    with pytest.raises(ValueError, match=r"absent\.secrets") as excinfo:
        load_accounts(path)
    assert str(path) in str(excinfo.value)


def test_project_id_from_env_file(tmp_path, monkeypatch):
    env_file = tmp_path / "deploy/docker/.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("OAUTH2_PROXY_CLIENT_SECRET=x\nSRDP_PROJECT_ID=123\n")
    monkeypatch.setenv("SRDP_DOMAIN", DOMAIN)
    monkeypatch.delenv("SRDP_PROJECT_ID", raising=False)
    settings = DemoSettings()
    assert settings.project_id == "123"
    assert settings.api_url == f"https://api.{DOMAIN}"
    assert settings.token_url == f"https://auth.{DOMAIN}/oauth/v2/token"


def test_token_request_uses_basic_and_scope(tmp_path, monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"access_token": "tok"})

    account = ServiceAccount(name="acct", client_id="cid", client_secret=SecretStr("csecret"))
    client = httpx.Client(transport=httpx.MockTransport(handler))
    token = fetch_token(client, _settings(tmp_path, monkeypatch), account)
    assert token.get_secret_value() == "tok"
    request = seen[0]
    expected = base64.b64encode(b"cid:csecret").decode()
    assert request.headers["Authorization"] == f"Basic {expected}"
    assert str(request.url) == f"https://auth.{DOMAIN}/oauth/v2/token"
    form = parse_qs(request.content.decode())
    assert form["grant_type"] == ["client_credentials"]
    assert form["scope"] == ["openid urn:zitadel:iam:org:project:id:123:aud urn:zitadel:iam:org:projects:roles"]


def test_token_failure_hides_secret(tmp_path, monkeypatch):
    transport = httpx.MockTransport(lambda _request: httpx.Response(401, text="bad csecret"))
    account = ServiceAccount(name="acct", client_id="cid", client_secret=SecretStr("csecret"))
    with pytest.raises(AssertionError) as excinfo:
        fetch_token(httpx.Client(transport=transport), _settings(tmp_path, monkeypatch), account)
    message = str(excinfo.value)
    assert "acct" in message
    assert "401" in message
    assert "csecret" not in message
    assert "cid" not in message


def _client(handler, validator: OeapiValidator) -> OeapiClient:
    http = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    return OeapiClient(http, validator, BASE_URL)


def test_collect_follows_pages(validator):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        number = int(request.url.params["pageNumber"])
        count = 100 if number == 1 else 50
        body = {
            "pageSize": 100,
            "pageNumber": number,
            "hasPreviousPage": number > 1,
            "hasNextPage": number == 1,
            "items": [VALID_PERSON] * count,
        }
        return httpx.Response(200, json=body, headers={"content-type": OEAPI_MEDIA_TYPE})

    items = _client(handler, validator).collect("/persons", SecretStr("tok"), {})
    assert len(items) == 150
    assert [r.url.params["pageNumber"] for r in seen] == ["1", "2"]
    assert all(r.url.params["pageSize"] == "100" for r in seen)
    assert all(r.headers["Authorization"] == "Bearer tok" for r in seen)


def test_get_without_token_sends_no_authorization(validator):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(401, json=VALID_PROBLEM, headers={"content-type": PROBLEM_MEDIA_TYPE})

    response = _client(handler, validator).get("/persons", None)
    assert response.status_code == 401
    assert "Authorization" not in seen[0].headers


def test_changed_since_plus_is_encoded(validator):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_page(), headers={"content-type": OEAPI_MEDIA_TYPE})

    _client(handler, validator).get("/persons", SecretStr("tok"), {"changed_since": "2026-01-01T00:00:00+01:00"})
    assert seen[0].url.query.endswith(b"%2B01%3A00")


def test_redirect_is_not_followed(validator):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"Location": "https://auth.example.test/login"})

    with pytest.raises(OeapiContractError, match="returned 302"):
        _client(handler, validator).get("/persons", None)
    assert len(seen) == 1


def test_http_client_binds_ipv4(monkeypatch):
    sources: list[tuple[str, int] | None] = []

    def fake_connect(address, timeout=None, source_address=None):
        sources.append(source_address)
        msg = "blocked"
        raise OSError(msg)

    monkeypatch.setattr(socket, "create_connection", fake_connect)
    with demo_http_client() as client, pytest.raises(httpx.ConnectError):
        client.get("http://localhost.test/")
    assert sources == [("0.0.0.0", 0)]  # noqa: S104


def test_account_repr_hides_secret():
    account = ServiceAccount(name="a", client_id="cid", client_secret=SecretStr("s3cr3t"))
    assert "s3cr3t" not in repr(account)


def test_read_env_key_last_line_wins_and_unquotes(tmp_path):
    path = tmp_path / "x.env"
    path.write_text("KEY=first\nKEY='second'\n")
    assert read_env_key(path, "KEY") == "second"


def test_account_names_come_from_secrets_module():
    """The two OEAPI demo accounts are the first two of DEMO_ACCOUNTS."""
    assert tuple(name for name, _suffix, _with_role in DEMO_ACCOUNTS[:2]) == (ROLE_ACCOUNT, NO_ROLE_ACCOUNT)


def test_load_accounts_skips_other_clients(tmp_path):
    """A secrets file without the UC3 keys still gives both OEAPI demo accounts."""
    path = tmp_path / "accounts.secrets"
    path.write_text(ACCOUNTS_TEXT)
    assert "CLIENT_ID_UC3" not in ACCOUNTS_TEXT
    assert [account.name for account in load_accounts(path)] == [ROLE_ACCOUNT, NO_ROLE_ACCOUNT]


def test_empty_token_still_sends_authorization(validator):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(401, json=VALID_PROBLEM, headers={"content-type": PROBLEM_MEDIA_TYPE})

    _client(handler, validator).get("/persons", SecretStr(""))
    assert seen[0].headers["Authorization"] == "Bearer "


def test_missing_project_id_names_variable_and_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SRDP_DOMAIN", DOMAIN)
    monkeypatch.delenv("SRDP_PROJECT_ID", raising=False)
    with pytest.raises(ValidationError) as excinfo:
        DemoSettings()
    message = str(excinfo.value)
    assert "SRDP_PROJECT_ID" in message
    assert "deploy/docker/.env" in message
