import httpx
import pytest

from oeapi import (
    OEAPI_MEDIA_TYPE,
    PROBLEM_MEDIA_TYPE,
    OeapiContractError,
    OeapiValidator,
    load_validator,
)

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
    assert type(excinfo.value.__cause__.__cause__).__name__ == "MediaTypeNotFound"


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
