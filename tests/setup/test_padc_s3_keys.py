# SPDX-License-Identifier: MPL-2.0
"""Tests for the live check of the S3 key of each service, with a fake S3 and a fake clock."""

import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from srdp.setup.padc_lake import DeleteRequest, DeleteResponse, LakeSettings, Page
from srdp.setup.padc_s3_keys import (
    GOOD_SECONDS,
    LIMIT_SECONDS,
    OLD_KEY_LIMIT_SECONDS,
    GetResponse,
    Outcome,
    Probe,
    Service,
    check,
    classify,
    connect_with_retries,
    expected_outcomes,
    main,
    old_key_refused,
    outcome_of,
)

SRC = Path(__file__).resolve().parents[2] / "src"
ALL_LAYERS = ["main", "bronze", "silver", "gold", "platinum", "quarantine"]
SERVICES: dict[str, Service] = {
    "hr": {"layers": ALL_LAYERS, "write": True},
    "cbs-example": {"layers": ["main"], "write": True},
    "api": {"layers": ["main", "gold", "platinum"], "write": False},
    "duckdb-ui": {"layers": ALL_LAYERS, "write": False},
    "streamlit": {"layers": ["platinum"], "write": False},
    "marimo": {"layers": ["main"], "write": False},
}
OWNER_ID = "owner-id-value"
OWNER_SECRET = "owner-secret-value"  # noqa: S105  # synthetic test value
OLD_ID = "old-id-value"
OLD_SECRET = "old-secret-value"  # noqa: S105  # synthetic test value
LAKE_FILE = "dev/silver/person/data.parquet"
READ_SILVER = Probe("cbs-example", "read", "silver")
READ_MAIN = Probe("cbs-example", "read", "main")


class S3Error(Exception):
    """An error in the shape of ``botocore.exceptions.ClientError``."""

    def __init__(self, status: int, code: str, message: str = "") -> None:
        """Store the response like botocore does."""
        super().__init__(f"({code}) {message}")
        self.response = {"Error": {"Code": code, "Message": message}, "ResponseMetadata": {"HTTPStatusCode": status}}


@dataclass
class FakeClock:
    """A clock that only moves in ``sleep``."""

    seconds: float = 0

    def now(self) -> float:
        """Return the current second."""
        return self.seconds

    def sleep(self, seconds: float) -> None:
        """Move the clock."""
        self.seconds += seconds


class FakeBody:
    """The body of a download."""

    def __init__(self, content: bytes) -> None:
        """Store the content."""
        self._content = content

    def read(self) -> bytes:
        """Return the content."""
        return self._content


@dataclass
class FakeS3:
    """A bucket that applies the rights of ``SERVICES`` and keeps every object."""

    objects: dict[str, bytes] = field(default_factory=lambda: {LAKE_FILE: b"rows"})
    extra: set[tuple[str, str, str]] = field(default_factory=set)
    fail: Callable[[str, str, str], BaseException | None] = lambda _user, _action, _key: None
    stuck: bool = False
    written: list[tuple[str, str]] = field(default_factory=list)

    def connect(self, settings: LakeSettings) -> "FakeClient":
        """Return the client of the user that has this key."""
        assert (settings.bucket, settings.endpoint, settings.region) == ("lake", "https://s3.example.test", "gra")
        user = settings.access_key_id.removesuffix("-id-value")
        assert settings.secret_access_key == f"{user}-secret-value"
        return FakeClient(self, user)

    def authorise(self, user: str, action: str, key: str) -> None:
        """Raise the error of S3 when the user may not do the action on the key."""
        error = self.fail(user, action, key)
        if error is not None:
            raise error
        if user in {"owner", "old"} or (action == "list" and key == "dev/"):
            return
        layer = key.split("/")[1]
        service = SERVICES[user]
        allowed = layer in service["layers"] and (action != "write" or service["write"])
        if not allowed and (user, action, layer) not in self.extra:
            raise S3Error(403, "AccessDenied", f"denied for {user}-id-value")


class FakeClient:
    """The S3 client of one user."""

    def __init__(self, s3: FakeS3, user: str) -> None:
        """Store the bucket and the user."""
        self._s3 = s3
        self._user = user

    def get_object(self, *, Bucket: str, Key: str) -> GetResponse:  # noqa: N803
        """Return one object."""
        assert Bucket == "lake"
        self._s3.authorise(self._user, "read", Key)
        if Key not in self._s3.objects:
            raise S3Error(404, "NoSuchKey")
        return {"Body": FakeBody(self._s3.objects[Key])}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes) -> object:  # noqa: N803
        """Store one object."""
        assert Bucket == "lake"
        self._s3.authorise(self._user, "write", Key)
        self._s3.written.append((self._user, Key))
        self._s3.objects[Key] = Body
        return {}

    def list_objects_v2(self, *, Bucket: str, Prefix: str) -> Page:  # noqa: N803
        """Return at most three keys below the prefix, and no Contents without a key."""
        assert Bucket == "lake"
        self._s3.authorise(self._user, "list", Prefix)
        keys = [key for key in sorted(self._s3.objects) if key.startswith(Prefix)]
        return {"Contents": [{"Key": key} for key in keys[:3]]} if keys else {}

    def delete_objects(self, *, Bucket: str, Delete: DeleteRequest) -> DeleteResponse:  # noqa: N803
        """Delete the keys, or report each key as failed."""
        assert Bucket == "lake"
        keys = [entry["Key"] for entry in Delete["Objects"]]
        for key in keys:
            self._s3.authorise(self._user, "delete", key)
        if self._s3.stuck:
            return {"Errors": [{"Key": key, "Code": "InternalError"} for key in keys]}
        for key in keys:
            self._s3.objects.pop(key, None)
        return {}


@pytest.fixture
def environ(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set the variables that the recipe exports."""
    values = {
        "PADC_LAKE_BUCKET": "lake",
        "PADC_LAKE_ENDPOINT": "https://s3.example.test",
        "PADC_LAKE_REGION": "gra",
        "PADC_LAKE_PREFIX": "dev",
        "PADC_LAKE_ACCESS_KEY_ID": OWNER_ID,
        "PADC_LAKE_SECRET_ACCESS_KEY": OWNER_SECRET,
        "PADC_LAKE_SERVICES": json.dumps(SERVICES),
        "PADC_LAKE_SERVICE_SECRETS": json.dumps(
            {
                f"srdp/srdp-ducklake-s3-{name}": {"key-id": f"{name}-id-value", "secret": f"{name}-secret-value"}
                for name in SERVICES
            }
        ),
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def old_key_file(tmp_path: Path) -> Path:
    """Write the file of a replaced key."""
    path = tmp_path / "old.json"
    path.write_text(json.dumps({"key-id": OLD_ID, "secret": OLD_SECRET}))
    return path


@pytest.fixture(autouse=True)
def _info_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)


def test_expected_outcomes_cover_every_pair() -> None:
    """Six services give 108 combinations of action and layer, and one list-root each."""
    expected = expected_outcomes(SERVICES)

    assert Counter(probe.action for probe in expected) == {"read": 36, "list": 36, "write": 36, "list-root": 6}
    assert {probe.layer for probe in expected if probe.action == "list-root"} == {""}
    assert {outcome for probe, outcome in expected.items() if probe.action == "list-root"} == {Outcome.ALLOWED}
    assert Counter(expected.values()) == {Outcome.ALLOWED: 6 + 2 * 18 + 7, Outcome.DENIED: 2 * 18 + 29}


@pytest.mark.parametrize(
    ("probe", "outcome"),
    [
        (READ_SILVER, Outcome.DENIED),
        (Probe("cbs-example", "write", "main"), Outcome.ALLOWED),
        (Probe("api", "write", "gold"), Outcome.DENIED),
        (Probe("api", "list", "gold"), Outcome.ALLOWED),
        (Probe("api", "list", "bronze"), Outcome.DENIED),
        (Probe("duckdb-ui", "write", "main"), Outcome.DENIED),
        (Probe("hr", "write", "quarantine"), Outcome.ALLOWED),
    ],
)
def test_expected_outcome(probe: Probe, outcome: Outcome) -> None:
    """The layers of a service open for read and list, and for write only when it writes."""
    assert expected_outcomes(SERVICES)[probe] is outcome


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (None, Outcome.ALLOWED),
        (S3Error(403, "AccessDenied"), Outcome.DENIED),
        (S3Error(403, "SignatureDoesNotMatch"), Outcome.REFUSED),
        (S3Error(403, "InvalidAccessKeyId"), Outcome.REFUSED),
        (S3Error(403, "RequestTimeTooSkewed"), Outcome.ERROR),
        (S3Error(404, "InvalidAccessKeyId"), Outcome.ERROR),
        (S3Error(404, "NoSuchKey"), Outcome.ERROR),
        (S3Error(404, "AccessDenied"), Outcome.ERROR),
        (S3Error(503, "SlowDown"), Outcome.ERROR),
        (TimeoutError("read timeout"), Outcome.ERROR),
    ],
)
def test_classify(error: Exception | None, outcome: Outcome) -> None:
    """Only the known codes with HTTP 403 count as denied and refused."""
    assert classify(error) is outcome


def test_classify_error_without_response() -> None:
    """A botocore time-out has a response attribute that is None."""
    error = TimeoutError("read timeout")
    error.response = None  # ty: ignore[missing-attribute]

    assert classify(error) is Outcome.ERROR


@pytest.mark.parametrize(
    ("code", "line"),
    [
        ("RequestTimeTooSkewed", "old key: S3Error with HTTP 403 and code RequestTimeTooSkewed"),
        ("", "old key: S3Error with HTTP 403"),
        ("0123456789abcdef", "old key: S3Error with HTTP 403"),
        ("Key old-id-value", "old key: S3Error with HTTP 403"),
    ],
)
def test_error_log_names_the_code(caplog: pytest.LogCaptureFixture, code: str, line: str) -> None:
    """The log holds the status and the S3 code, but no error text and no code with another shape."""

    def request() -> None:
        raise S3Error(403, code, "text of the error")

    assert outcome_of(request, "old key") is Outcome.ERROR
    assert caplog.messages == [line]


EXPECTED = {READ_MAIN: Outcome.ALLOWED, READ_SILVER: Outcome.DENIED}


def rounds_at(clock: FakeClock, bad: Mapping[float, Mapping[Probe, Outcome]]) -> Callable[[], Mapping[Probe, Outcome]]:
    """Return rounds that are good, except at the seconds in ``bad``."""
    return lambda: EXPECTED | bad.get(clock.now(), {})


def test_check_passes_after_good_series() -> None:
    """Good rounds for 300 s end the check with the outcomes."""
    clock = FakeClock()

    assert check(rounds_at(clock, {}), EXPECTED, clock) == EXPECTED
    assert clock.now() == GOOD_SECONDS == 300


@pytest.mark.parametrize("outcome", [Outcome.ALLOWED, Outcome.REFUSED, Outcome.ERROR])
def test_bad_round_restarts_the_series(outcome: Outcome) -> None:
    """A bad round at 270 s starts the series again at 300 s, also when the bad answer is an error."""
    clock = FakeClock()

    check(rounds_at(clock, {270: {READ_SILVER: outcome}}), EXPECTED, clock)

    assert clock.now() == 600


def test_slow_first_round_is_not_counted() -> None:
    """The series starts at the end of the first good round."""
    clock = FakeClock()
    durations = iter([200])

    def slow_first() -> Mapping[Probe, Outcome]:
        clock.sleep(next(durations, 0))
        return EXPECTED

    check(slow_first, EXPECTED, clock)

    assert clock.now() >= 200 + GOOD_SECONDS


def test_round_without_a_probe_is_bad() -> None:
    """A missing outcome is never good."""
    clock = FakeClock()

    with pytest.raises(RuntimeError, match="1 combinations not measured"):
        check(lambda: {READ_MAIN: Outcome.ALLOWED}, EXPECTED, clock)


def test_check_stops_at_the_limit() -> None:
    """Without a good series the error names only the wrong probes of the last bad round."""
    clock = FakeClock()
    bad: dict[float, dict[Probe, Outcome]] = {second: {READ_MAIN: Outcome.ERROR} for second in range(0, 1000, 240)}
    bad[1110] = {READ_SILVER: Outcome.ALLOWED}

    with pytest.raises(RuntimeError) as err:
        check(rounds_at(clock, bad), EXPECTED, clock)

    assert clock.now() == LIMIT_SECONDS == 1200
    assert "cbs-example read silver: allowed, expected denied" in str(err.value)
    assert "read main" not in str(err.value)


def test_series_past_the_limit_fails() -> None:
    """Rounds of 5 s that are good from second 880 do not reach 300 s before the limit."""
    clock = FakeClock()
    starts: list[float] = []

    def five_seconds() -> Mapping[Probe, Outcome]:
        starts.append(clock.now())
        clock.sleep(5)
        return EXPECTED if starts[-1] >= 880 else EXPECTED | {READ_SILVER: Outcome.ALLOWED}

    with pytest.raises(RuntimeError, match="cbs-example read silver: allowed"):
        check(five_seconds, EXPECTED, clock)

    assert max(starts) <= LIMIT_SECONDS
    assert clock.now() <= LIMIT_SECONDS + 5


def test_series_that_ends_past_the_limit_fails() -> None:
    """A last round that starts before the limit and ends after it does not complete the series."""
    clock = FakeClock()

    def slow_at_the_end() -> Mapping[Probe, Outcome]:
        start = clock.now()
        clock.sleep(40 if start >= 1180 else 0)
        return EXPECTED if start >= 870 else EXPECTED | {READ_SILVER: Outcome.ALLOWED}

    clock.sleep(10)
    with pytest.raises(RuntimeError, match="within 1200 s"):
        check(slow_at_the_end, EXPECTED, clock)


def answers_at(clock: FakeClock, other: Mapping[float, Outcome], refused_from: float = 0) -> Callable[[], Outcome]:
    """Return attempts that S3 refuses from a second on, except at the seconds in ``other``."""

    def attempt() -> Outcome:
        now = clock.now()
        return other.get(now, Outcome.REFUSED if now >= refused_from else Outcome.ALLOWED)

    return attempt


def test_old_key_refused_for_300_seconds() -> None:
    """Refusals from 60 s on count at 360 s, and the result is the second of the first one."""
    clock = FakeClock()

    assert old_key_refused(answers_at(clock, {}, refused_from=60), clock) == 60
    assert clock.now() == 360


@pytest.mark.parametrize("outcome", [Outcome.ALLOWED, Outcome.DENIED, Outcome.ERROR])
def test_other_answer_restarts_the_refusals(outcome: Outcome) -> None:
    """Another answer after 270 s of refusals starts the row again at 300 s."""
    clock = FakeClock()

    assert old_key_refused(answers_at(clock, {270: outcome}), clock) == 300
    assert clock.now() == 600


def test_slow_requests_do_not_count() -> None:
    """The row runs from the end of the first request to the start of the last one."""
    clock = FakeClock()
    starts: list[float] = []

    def slow() -> Outcome:
        starts.append(clock.now())
        clock.sleep(50)
        return Outcome.REFUSED

    assert old_key_refused(slow, clock) == 50
    assert starts[-1] == 400


def test_running_row_may_pass_the_limit() -> None:
    """A row that starts at the limit of 1800 s still finishes."""
    clock = FakeClock()

    assert old_key_refused(answers_at(clock, {}, refused_from=1800), clock) == 1800
    assert clock.now() == 2100


def test_broken_row_past_the_limit_fails() -> None:
    """A row that breaks after the limit does not start again."""
    clock = FakeClock()

    with pytest.raises(RuntimeError, match="last answer: error"):
        old_key_refused(answers_at(clock, {1890: Outcome.ERROR}, refused_from=1710), clock)

    assert clock.now() == 1890


def test_no_new_row_past_the_limit() -> None:
    """A first refusal after the limit is too late."""
    clock = FakeClock()

    def slow() -> Outcome:
        clock.sleep(7)
        return Outcome.REFUSED if clock.now() > 1800 else Outcome.ALLOWED

    with pytest.raises(RuntimeError, match="last answer: refused key"):
        old_key_refused(slow, clock)

    assert clock.now() == 1820


@pytest.mark.parametrize("outcome", [Outcome.ALLOWED, Outcome.DENIED, Outcome.ERROR])
def test_old_key_not_refused(outcome: Outcome) -> None:
    """At the limit the error gives the last answer, and does not say that S3 accepts the key."""
    clock = FakeClock()

    with pytest.raises(RuntimeError) as err:
        old_key_refused(lambda: outcome, clock)

    assert clock.now() == OLD_KEY_LIMIT_SECONDS == 1800
    message = f"S3 did not refuse the old key during 300 s without a break within 1800 s, last answer: {outcome.value}"
    assert str(err.value) == message


@pytest.mark.usefixtures("environ")
def test_main_reports_every_combination(caplog: pytest.LogCaptureFixture) -> None:
    """A good S3 gives one line per combination with the outcome and the expectation."""
    s3 = FakeS3()
    clock = FakeClock()

    main(["check"], s3.connect, clock)

    assert len([line for line in caplog.messages if "expected" in line]) == 114
    assert "cbs-example read silver: denied, expected denied" in caplog.messages
    assert "api list-root: allowed, expected allowed" in caplog.messages
    assert clock.now() == 300


@pytest.mark.usefixtures("environ")
def test_main_removes_the_check_objects() -> None:
    """The owner removes each check object, also an old one, and keeps the data of the lake."""
    old = {f"dev/gold/_s3_key_check/left-{index}.txt": b"x" for index in range(8)}
    s3 = FakeS3(objects={LAKE_FILE: b"rows", **old})

    main(["check"], s3.connect, FakeClock())

    assert s3.objects == {LAKE_FILE: b"rows"}


@pytest.mark.usefixtures("environ")
def test_probes_write_to_their_own_key() -> None:
    """Every write goes to a .txt key in a check folder, and no two users share a key."""
    s3 = FakeS3()

    main(["check"], s3.connect, FakeClock())

    users_of = {key: {user for user, other in s3.written if other == key} for _, key in s3.written}
    assert all(key.split("/")[2] == "_s3_key_check" and key.endswith(".txt") for key in users_of)
    assert {len(users) for users in users_of.values()} == {1}
    assert Counter(next(iter(users)) for users in users_of.values()) == {"owner": 6, "hr": 6, "cbs-example": 1}


@pytest.mark.usefixtures("environ")
def test_main_fails_on_an_open_layer(caplog: pytest.LogCaptureFixture) -> None:
    """A right that is too wide fails the check, and the owner still cleans up."""
    s3 = FakeS3(extra={("api", "write", "gold")})

    with pytest.raises(SystemExit, match="api write gold: allowed, expected denied") as err:
        main(["check"], s3.connect, FakeClock())

    assert "\n" not in str(err.value)
    assert "api write gold: allowed, expected denied" in caplog.messages
    assert s3.objects == {LAKE_FILE: b"rows"}


def broken_put(user: str, action: str, key: str) -> BaseException | None:
    """Fail when the owner writes to gold."""
    return S3Error(503, "SlowDown") if (user, action) == ("owner", "write") and "/gold/" in key else None


def interrupt(user: str, action: str, key: str) -> BaseException | None:
    """Interrupt in the probe of streamlit."""
    del action, key
    return KeyboardInterrupt() if user == "streamlit" else None


@pytest.mark.parametrize("fail", [broken_put, interrupt])
@pytest.mark.usefixtures("environ")
def test_main_cleans_up_after_a_stop(fail: Callable[[str, str, str], BaseException | None]) -> None:
    """An error of the owner and an interrupt both end with one line and a clean bucket."""
    s3 = FakeS3(fail=fail)

    with pytest.raises(SystemExit) as err:
        main(["check"], s3.connect, FakeClock())

    assert str(err.value).startswith("padc_s3_keys check failed: ")
    assert s3.written
    assert s3.objects == {LAKE_FILE: b"rows"}


@pytest.mark.usefixtures("environ")
def test_main_fails_when_objects_stay() -> None:
    """A good check with objects that stay is a failure that names the folders."""
    with pytest.raises(SystemExit, match="dev/main/_s3_key_check/"):
        main(["check"], FakeS3(stuck=True).connect, FakeClock())


@pytest.mark.usefixtures("environ")
def test_failed_clean_up_keeps_the_cause(caplog: pytest.LogCaptureFixture) -> None:
    """When the check and the clean-up both fail, the error is of the check and the log names the folder."""
    s3 = FakeS3(extra={("api", "write", "gold")}, stuck=True)

    with pytest.raises(SystemExit, match="api write gold"):
        main(["check"], s3.connect, FakeClock())

    assert "dev/main/_s3_key_check/" in caplog.text


@pytest.mark.usefixtures("environ")
def test_clean_up_goes_on_after_an_error() -> None:
    """One layer that cannot be emptied does not stop the other layers."""

    def fail(user: str, action: str, key: str) -> BaseException | None:
        del user
        return S3Error(503, "SlowDown") if action == "delete" and "/main/" in key else None

    s3 = FakeS3(fail=fail)

    with pytest.raises(SystemExit, match="dev/main/_s3_key_check/") as err:
        main(["check"], s3.connect, FakeClock())

    assert "dev/gold/" not in str(err.value)
    assert {key.split("/")[1] for key in s3.objects} == {"silver", "main"}


@pytest.mark.usefixtures("environ")
def test_hanging_round_stops_at_the_limit(caplog: pytest.LogCaptureFixture) -> None:
    """A hang from second 1000 stops the round one request past the limit, and the log shows only that round."""
    clock = FakeClock()

    def hang(user: str, action: str, key: str) -> BaseException | None:
        del action, key
        if user == "owner" or clock.now() < 1000:
            return None
        clock.sleep(60)
        return TimeoutError("read timeout")

    s3 = FakeS3(extra={("api", "write", "gold")}, fail=hang)

    with pytest.raises(SystemExit) as err:
        main(["check"], s3.connect, clock)

    assert clock.now() <= LIMIT_SECONDS + 60
    assert s3.objects == {LAKE_FILE: b"rows"}
    assert "last bad round: api write gold: allowed, expected denied" in str(err.value)
    assert "110 combinations not measured" in str(err.value)
    table = Counter(line.split(": ")[1].split(",")[0] for line in caplog.messages if ", expected " in line)
    assert table == {"error": 4, "not measured": 110}


@pytest.mark.parametrize("broken", ["list", "delete"])
@pytest.mark.usefixtures("environ")
def test_clean_up_survives_one_error(broken: str) -> None:
    """One lost connection in the clean-up of a layer leaves no object and no failure."""
    errors = [ConnectionError("reset")]

    def fail(user: str, action: str, key: str) -> BaseException | None:
        return errors.pop() if errors and (user, action) == ("owner", broken) and "/main/" in key else None

    s3 = FakeS3(fail=fail)

    main(["check"], s3.connect, FakeClock())

    assert errors == []
    assert s3.objects == {LAKE_FILE: b"rows"}


@pytest.mark.usefixtures("environ")
def test_hanging_clean_up_is_bounded() -> None:
    """When S3 hangs in the clean-up, every layer gets a try and the end comes within eleven minutes."""
    clock = FakeClock()
    tried: set[str] = set()

    def hang(user: str, action: str, key: str) -> BaseException | None:
        if (user, action) != ("owner", "list"):
            return None
        tried.add(key)
        clock.sleep(60)
        return TimeoutError("read timeout")

    with pytest.raises(SystemExit, match="dev/quarantine/_s3_key_check/"):
        main(["check"], FakeS3(fail=hang).connect, clock)

    assert tried == {f"dev/{layer}/_s3_key_check/" for layer in ALL_LAYERS}
    assert clock.now() <= GOOD_SECONDS + 660


@pytest.mark.usefixtures("environ")
def test_main_old_key(old_key_file: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The old key is used until S3 refuses its signature, and nothing is written."""
    clock = FakeClock()

    def fail(user: str, action: str, key: str) -> BaseException | None:
        assert (user, action, key) == ("old", "list", "dev/")
        return S3Error(403, "SignatureDoesNotMatch") if clock.now() >= 90 else None

    s3 = FakeS3(fail=fail)

    main(["old-key", str(old_key_file)], s3.connect, clock)

    assert "S3 refuses the old key, first seen 90 s after" in caplog.text
    assert clock.now() == 390
    assert s3.written == []


@pytest.mark.usefixtures("environ")
def test_main_old_key_accepted(old_key_file: Path) -> None:
    """An old key that S3 accepts ends with exit code 1."""
    with pytest.raises(SystemExit, match="last answer: allowed"):
        main(["old-key", str(old_key_file)], FakeS3().connect, FakeClock())


@pytest.mark.parametrize(
    "content", ["not json old-secret-value", '{"key-id": "old-secret-value"}', "[]", '{"key-id": "a", "secret": ""}']
)
@pytest.mark.usefixtures("environ")
def test_old_key_file_without_key(tmp_path: Path, content: str) -> None:
    """A file without both fields gives its path and none of its content."""
    path = tmp_path / "old.json"
    path.write_text(content)

    with pytest.raises(SystemExit, match=r"old\.json") as err:
        main(["old-key", str(path)], FakeS3().connect, FakeClock())

    assert OLD_SECRET not in str(err.value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PADC_LAKE_SECRET_ACCESS_KEY", None),
        ("PADC_LAKE_PREFIX", None),
        ("PADC_LAKE_PREFIX", ""),
        ("PADC_LAKE_SERVICES", None),
        ("PADC_LAKE_SERVICES", "{}"),
        ("PADC_LAKE_SERVICES", '{"hr": {"layers": ["main", "staging"], "write": true}}'),
        ("PADC_LAKE_SERVICES", '{"hr": {"layers": ["main"]}}'),
        ("PADC_LAKE_SERVICE_SECRETS", "hr-secret-value"),
        ("PADC_LAKE_SERVICE_SECRETS", '{"srdp/srdp-ducklake-s3-hr": {"key-id": "x", "secret": "hr-secret-value"}}'),
    ],
)
@pytest.mark.usefixtures("environ")
def test_main_refuses_bad_environment(monkeypatch: pytest.MonkeyPatch, name: str, value: str | None) -> None:
    """A missing or wrong variable stops before any request, with its name and no value."""
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    s3 = FakeS3()

    with pytest.raises(SystemExit, match=name) as err:
        main(["check"], s3.connect, FakeClock())

    assert "secret-value" not in str(err.value)
    assert s3.written == []


def test_main_usage() -> None:
    """An unknown command prints the usage."""
    with pytest.raises(SystemExit, match="usage: padc_s3_keys check"):
        main(["other"], FakeS3().connect, FakeClock())


@pytest.mark.parametrize("action", ["read", "write", "list", "delete", "connect"])
@pytest.mark.parametrize("command", ["check", "old-key"])
@pytest.mark.usefixtures("environ")
def test_no_secret_in_the_output(
    old_key_file: Path,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
    action: str,
    command: str,
) -> None:
    """A client that puts its keys in an exception leaks none of them."""
    text = f"{OWNER_ID} {OWNER_SECRET} {OLD_ID} {OLD_SECRET} hr-id-value hr-secret-value"

    def fail(user: str, seen: str, key: str) -> BaseException | None:
        del user, key
        return S3Error(500, text, text) if seen == action else None

    s3 = FakeS3(fail=fail)

    def connect(settings: LakeSettings) -> FakeClient:
        if action == "connect":
            raise ValueError(text)
        return s3.connect(settings)

    arguments = [command] if command == "check" else [command, str(old_key_file)]
    message, context = "", None
    try:
        main(arguments, connect, FakeClock())
    except SystemExit as err:
        message = str(err)
        # A context would print the exception of the client below the message.
        context = err.__context__

    assert context is None
    captured = capfd.readouterr()
    output = message + caplog.text + captured.out + captured.err
    assert output
    assert "-value" not in output


BOTO3_STUB = '''
"""A boto3 that stores each object as a file in $STORE and lets every key do everything."""
import io
import os
from pathlib import Path

store = Path(os.environ["STORE"])

class Client:
    def put_object(self, *, Bucket, Key, Body):
        (store / Key.replace("/", "@")).write_bytes(Body)
    def get_object(self, *, Bucket, Key):
        # Python drops a KeyboardInterrupt in the finalizer of an open file, so the body is not a file.
        return {"Body": io.BytesIO((store / Key.replace("/", "@")).read_bytes())}
    def list_objects_v2(self, *, Bucket, Prefix):
        keys = [path.name.replace("@", "/") for path in store.iterdir()]
        return {"Contents": [{"Key": key} for key in keys if key.startswith(Prefix)]}
    def delete_objects(self, *, Bucket, Delete):
        for entry in Delete["Objects"]:
            (store / entry["Key"].replace("/", "@")).unlink()
        return {}

def client(service, **settings):
    return Client()
'''


@pytest.fixture
def running(tmp_path: Path) -> Iterator[subprocess.Popen[str]]:
    """Start the module with a stub for boto3, and wait until it wrote an object."""
    stubs = tmp_path / "stubs"
    (stubs / "botocore").mkdir(parents=True)
    (stubs / "boto3.py").write_text(BOTO3_STUB)
    (stubs / "botocore" / "__init__.py").touch()
    (stubs / "botocore" / "config.py").write_text("def Config(**settings):\n    return settings\n")
    store = tmp_path / "store"
    store.mkdir()
    # Fixed argv, no shell: the interpreter of this test run and a module of this repository.
    with subprocess.Popen(
        [sys.executable, "-m", "srdp.setup.padc_s3_keys", "check"],
        env={**os.environ, "PYTHONPATH": f"{stubs}{os.pathsep}{SRC}", "STORE": str(store)},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        deadline = time.monotonic() + 30
        while not any(store.iterdir()) and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        yield process
        process.kill()


@pytest.mark.usefixtures("environ")
@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_signal_cleans_up(running: subprocess.Popen[str], tmp_path: Path, signum: signal.Signals) -> None:
    """A signal that stops the process still empties the check folders, without a traceback."""
    assert any((tmp_path / "store").iterdir())

    running.send_signal(signum)
    stdout, stderr = running.communicate(timeout=30)

    assert running.returncode == 1, stderr
    assert list((tmp_path / "store").iterdir()) == []
    assert "Traceback" not in stderr
    assert "-value" not in stdout + stderr


LISTING = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Name>lake</Name></ListBucketResult>'
)


@dataclass
class FlakyS3:
    """An S3 endpoint on localhost that closes the first ``drops`` connections without an answer."""

    drops: int = 0
    status: HTTPStatus = HTTPStatus.OK
    requests: int = 0
    endpoint: str = ""


@pytest.fixture
def flaky_s3(monkeypatch: pytest.MonkeyPatch) -> Iterator[FlakyS3]:
    """Serve a ``FlakyS3``, and skip the waits of botocore between two attempts."""
    server_state = FlakyS3()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            server_state.requests += 1
            if server_state.requests <= server_state.drops:
                self.close_connection = True
                return
            self.send_response(server_state.status)
            self.send_header("Content-Length", str(len(LISTING)))
            self.end_headers()
            self.wfile.write(LISTING)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr("botocore.endpoint.time.sleep", lambda _seconds: None)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        server_state.endpoint = f"http://127.0.0.1:{server.server_port}"
        yield server_state
        server.shutdown()
        thread.join()


@pytest.mark.parametrize(
    ("drops", "status", "outcome", "requests"),
    [
        (1, HTTPStatus.OK, Outcome.ALLOWED, 2),
        (4, HTTPStatus.OK, Outcome.ALLOWED, 5),
        (5, HTTPStatus.OK, Outcome.ERROR, 5),
        (0, HTTPStatus.FORBIDDEN, Outcome.ERROR, 1),
    ],
)
def test_retries_dropped_connection(
    flaky_s3: FlakyS3, drops: int, status: HTTPStatus, outcome: Outcome, requests: int
) -> None:
    """A dropped connection gets 5 attempts in total, and a 403 gets one."""
    flaky_s3.drops = drops
    flaky_s3.status = status
    client = connect_with_retries(LakeSettings("lake", flaky_s3.endpoint, "gra", "id", "secret"))

    assert outcome_of(lambda: client.list_objects_v2(Bucket="lake", Prefix="dev/"), "list") is outcome
    assert flaky_s3.requests == requests
