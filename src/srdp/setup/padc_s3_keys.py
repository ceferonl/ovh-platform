# SPDX-License-Identifier: MPL-2.0
"""Measure which lake layers the S3 key of each service opens on pad C.

``check`` lets every service key read, list and write in each layer, in rounds.
It passes when every answer matches the rights of the services for ``GOOD_SECONDS`` without a break.
``old-key <file>`` waits until S3 refuses a replaced key for ``GOOD_SECONDS`` without a break.
The JSON file holds ``key-id`` and ``secret``.

Run through ``just padc-s3-key-check <env> [old_key_file]``.
The bucket, the owner key, the prefix and the services come from ``PADC_LAKE_*`` environment variables, never from argv.
No message holds the text of a foreign exception, because a client can put a key in it.
"""

import json
import logging
import os
import re
import signal
import sys
import time
from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum
from functools import partial
from http import HTTPStatus
from pathlib import Path
from typing import Literal, Protocol, TypedDict, cast

from srdp.setup.padc_lake import (
    ENV_PREFIX,
    DeleteRequest,
    DeleteResponse,
    LakeSettings,
    ObjectEntry,
    Page,
    make_client,
    read_settings,
)

logger = logging.getLogger(__name__)

ROUND_SECONDS = 30
GOOD_SECONDS = 300
# Total attempts of each request. botocore does not retry a 403.
ATTEMPTS = 5
LIMIT_SECONDS = 1200
OLD_KEY_LIMIT_SECONDS = 1800
CHECK_FOLDER = "_s3_key_check"
CHECK_CONTENT = b"Test object of just padc-s3-key-check.\n"
CLEAN_PASSES = 10
CLEAN_WAIT_SECONDS = 5
CLEAN_LIMIT_SECONDS = 600
LAYERS = ("main", "bronze", "silver", "gold", "platinum", "quarantine")
SECRET_PATH = "srdp/srdp-ducklake-s3-"  # noqa: S105  # path prefix, not a secret

type Action = Literal["read", "list", "write", "list-root"]
LAYER_ACTIONS: tuple[Action, ...] = ("read", "list", "write")


class CheckError(RuntimeError):
    """A failure with a message that holds no key and no secret."""


class Outcome(StrEnum):
    """The answer of S3 to one request."""

    ALLOWED = "allowed"
    DENIED = "denied"
    REFUSED = "refused key"
    ERROR = "error"


DENIALS = {
    "AccessDenied": Outcome.DENIED,
    "InvalidAccessKeyId": Outcome.REFUSED,
    "SignatureDoesNotMatch": Outcome.REFUSED,
}
# A code with another shape can hold a key, so it stays out of the messages.
S3_CODE = re.compile(r"[A-Z][A-Za-z]{0,63}")


class Service(TypedDict):
    """The rights of one service."""

    layers: list[str]
    write: bool


@dataclass(frozen=True)
class Probe:
    """One request with the key of one service. ``layer`` is empty for ``list-root``."""

    service: str
    action: Action
    layer: str

    def __str__(self) -> str:
        """Return the service, the action and the layer."""
        return " ".join(part for part in (self.service, self.action, self.layer) if part)


class Clock(Protocol):
    """A clock that can wait."""

    def now(self) -> float:
        """Return the time in seconds."""
        ...

    def sleep(self, seconds: float) -> None:
        """Wait."""
        ...


class SystemClock:
    """The clock of the computer."""

    def now(self) -> float:
        """Return the monotonic time in seconds."""
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        """Wait."""
        time.sleep(seconds)


class Body(Protocol):
    """The content of a download."""

    def read(self) -> bytes:
        """Return the content."""
        ...


class GetResponse(TypedDict):
    """The response of ``get_object``."""

    Body: Body


class KeyClient(Protocol):
    """The part of a boto3 S3 client that this check uses."""

    def get_object(self, *, Bucket: str, Key: str) -> GetResponse:  # noqa: N803
        """Download one object."""
        ...

    def put_object(self, *, Bucket: str, Key: str, Body: bytes) -> object:  # noqa: N803
        """Store one object."""
        ...

    def list_objects_v2(self, *, Bucket: str, Prefix: str) -> Page:  # noqa: N803
        """Return the first page of the keys below a prefix."""
        ...

    def delete_objects(self, *, Bucket: str, Delete: DeleteRequest) -> DeleteResponse:  # noqa: N803
        """Delete a batch of objects."""
        ...


type Connect = Callable[[LakeSettings], KeyClient]


@dataclass(frozen=True)
class KeySettings:
    """The rights and the S3 settings of each service."""

    services: Mapping[str, Service]
    connections: Mapping[str, LakeSettings] = field(repr=False)


def read_answer(error: Exception) -> tuple[int | None, str]:
    """Return the HTTP status and the S3 code of a botocore error, or None and an empty code without an answer."""
    response = getattr(error, "response", None)
    if not isinstance(response, dict):
        return None, ""
    return response.get("ResponseMetadata", {}).get("HTTPStatusCode"), response.get("Error", {}).get("Code", "")


def describe(error: Exception) -> str:
    """Return the type, the HTTP status and the S3 code of an error, without its text.

    A code without the shape of an S3 code is left out.
    """
    status, code = read_answer(error)
    if status is None:
        return type(error).__name__
    text = f"{type(error).__name__} with HTTP {status}"
    return f"{text} and code {code}" if S3_CODE.fullmatch(code) else text


def classify(error: Exception | None) -> Outcome:
    """Return the outcome of a request.

    Args:
        error: The exception of the request, or None when it succeeded.

    Returns:
        ``DENIED`` and ``REFUSED`` only for HTTP 403 with one of their own S3 codes, and ``ERROR`` for every other error.
    """
    if error is None:
        return Outcome.ALLOWED
    status, code = read_answer(error)
    return DENIALS.get(code, Outcome.ERROR) if status == HTTPStatus.FORBIDDEN else Outcome.ERROR


def outcome_of(request: Callable[[], object], name: str) -> Outcome:
    """Send one request and classify the answer.

    Args:
        request: Sends the request.
        name: The name of the request in the log.

    Returns:
        The outcome. The log gets the type, the status and the S3 code of an ``ERROR``.
    """
    try:
        request()
    except Exception as err:  # noqa: BLE001
        # boto3 is not a dependency of the platform, so its exception types are not known here.
        outcome = classify(err)
        if outcome is Outcome.ERROR:
            logger.warning("%s: %s", name, describe(err))
        return outcome
    return classify(None)


def expected_outcomes(services: Mapping[str, Service]) -> dict[Probe, Outcome]:
    """Return the expected outcome of every probe.

    Args:
        services: The rights of each service.

    Returns:
        Per service each action on each layer of the lake, and one ``list-root``.
    """
    expected: dict[Probe, Outcome] = {}
    for name, service in services.items():
        for action in LAYER_ACTIONS:
            for layer in LAYERS:
                allowed = layer in service["layers"] and (action != "write" or service["write"])
                expected[Probe(name, action, layer)] = Outcome.ALLOWED if allowed else Outcome.DENIED
        expected[Probe(name, "list-root", "")] = Outcome.ALLOWED
    return expected


def result_line(probe: Probe, outcome: Outcome | None, expected: Outcome) -> str:
    """Return the outcome and the expectation of a probe as text."""
    return f"{probe}: {outcome or 'not measured'}, expected {expected}"


def deviations(outcomes: Mapping[Probe, Outcome], expected: Mapping[Probe, Outcome]) -> list[str]:
    """Return a text for each measured outcome that is not as expected, and one for all missing outcomes."""
    wrong = [
        result_line(probe, outcomes[probe], outcome)
        for probe, outcome in expected.items()
        if probe in outcomes and outcomes[probe] != outcome
    ]
    missing = len(expected.keys() - outcomes.keys())
    return [*wrong, f"{missing} combinations not measured"] if missing else wrong


def check(
    rounds: Callable[[], Mapping[Probe, Outcome]], expected: Mapping[Probe, Outcome], clock: Clock
) -> Mapping[Probe, Outcome]:
    """Repeat the round until every outcome is as expected for ``GOOD_SECONDS`` without a break.

    Args:
        rounds: Runs one round and returns the outcome of each probe. A round without every probe is not good.
        expected: The expected outcome of each probe.
        clock: The clock.

    Returns:
        The outcomes of the last round.

    Raises:
        RuntimeError: No good series ended within ``LIMIT_SECONDS``. The message names the deviations of the last bad
            round, and those of an incomplete last round.
    """
    deadline = clock.now() + LIMIT_SECONDS
    good_since: float | None = None
    last_bad: list[str] = []
    while True:
        round_start = clock.now()
        outcomes = rounds()
        round_end = clock.now()
        bad = deviations(outcomes, expected)
        complete = expected.keys() <= outcomes.keys()
        if bad:
            good_since = None
            last_bad = bad if complete else last_bad
        elif good_since is None:
            # The series runs from the end of its first round to the start of its last round.
            good_since = round_end
        elif round_start - good_since >= GOOD_SECONDS and round_end <= deadline:
            return outcomes
        right = sum(outcomes.get(probe) == outcome for probe, outcome in expected.items())
        logger.info("%s of %s combinations are right", right, len(expected))
        if round_end + ROUND_SECONDS > deadline:
            msg = f"no series of {GOOD_SECONDS} s with only good rounds within {LIMIT_SECONDS} s"
            msg += f", last bad round: {'; '.join(last_bad) or 'none'}"
            if not complete:
                msg += f", incomplete last round: {'; '.join(bad)}"
            raise CheckError(msg)
        clock.sleep(ROUND_SECONDS)


def old_key_refused(attempt: Callable[[], Outcome], clock: Clock) -> float:
    """Wait until S3 refuses the old key for ``GOOD_SECONDS`` without a break.

    Args:
        attempt: Sends one request with the old key.
        clock: The clock.

    Returns:
        The seconds from the start to the first refusal of that row.

    Raises:
        RuntimeError: No such row that started within ``OLD_KEY_LIMIT_SECONDS``. The message names the last answer.
    """
    start = clock.now()
    refused_since: float | None = None
    while True:
        attempt_start = clock.now() - start
        outcome = attempt()
        elapsed = clock.now() - start
        if outcome is not Outcome.REFUSED:
            refused_since = None
        elif refused_since is None:
            # The row runs from the end of its first request to the start of its last request.
            refused_since = elapsed
        elif attempt_start - refused_since >= GOOD_SECONDS:
            return refused_since
        logger.info("%.0f s: %s", elapsed, outcome)
        row_may_finish = refused_since is not None and refused_since <= OLD_KEY_LIMIT_SECONDS
        if elapsed >= OLD_KEY_LIMIT_SECONDS and not row_may_finish:
            msg = f"S3 did not refuse the old key during {GOOD_SECONDS} s without a break within {elapsed:.0f} s"
            msg += f", last answer: {outcome}"
            raise CheckError(msg)
        clock.sleep(ROUND_SECONDS)


class LakeProbes:
    """The requests of the check on one bucket."""

    def __init__(self, bucket: str, prefix: str, owner: KeyClient, services: Mapping[str, KeyClient]) -> None:
        """Store the bucket, the prefix of the lake and the client of the owner and of each service."""
        self._bucket = bucket
        self._prefix = prefix
        self._owner = owner
        self._services = services

    @contextmanager
    def objects(self, clock: Clock) -> Generator[None]:
        """Put one object of the owner in each layer, and empty every check folder at the end.

        Args:
            clock: The clock for the waits and the limit of the clean-up.

        Raises:
            CheckError: The owner cannot write an object, or objects stay after a block without an error.
        """
        left: list[str] = []
        try:
            for layer in LAYERS:
                self._place(self._key(layer, "owner"))
            yield
        finally:
            logger.info("Removing the test objects")
            left = self._clean(clock)
        if left:
            msg = f"test objects can remain in {', '.join(left)}, run the check again"
            raise CheckError(msg)

    def run(self, probes: Iterable[Probe], clock: Clock, deadline: float) -> dict[Probe, Outcome]:
        """Run one round.

        Args:
            probes: The probes of the round.
            clock: The clock.
            deadline: The time on the clock after which no probe starts.

        Returns:
            The outcome of each probe that started.
        """
        outcomes: dict[Probe, Outcome] = {}
        for probe in probes:
            if clock.now() > deadline:
                break
            outcomes[probe] = outcome_of(partial(self._send, probe), str(probe))
        return outcomes

    def _send(self, probe: Probe) -> None:
        client = self._services[probe.service]
        match probe.action:
            case "read":
                client.get_object(Bucket=self._bucket, Key=self._key(probe.layer, "owner"))["Body"].read()
            case "list":
                client.list_objects_v2(Bucket=self._bucket, Prefix=f"{self._prefix}/{probe.layer}/")
            case "write":
                key = self._key(probe.layer, f"service-{probe.service}")
                client.put_object(Bucket=self._bucket, Key=key, Body=CHECK_CONTENT)
            case "list-root":
                client.list_objects_v2(Bucket=self._bucket, Prefix=f"{self._prefix}/")

    def _folder(self, layer: str) -> str:
        return f"{self._prefix}/{layer}/{CHECK_FOLDER}/"

    def _key(self, layer: str, name: str) -> str:
        # The maintenance of the lake deletes unknown Parquet files only, so the key ends in .txt.
        return f"{self._folder(layer)}{name}.txt"

    def _place(self, key: str) -> None:
        try:
            self._owner.put_object(Bucket=self._bucket, Key=key, Body=CHECK_CONTENT)
        except Exception as err:  # noqa: BLE001
            msg = f"the owner cannot write {key}: {describe(err)}"
            # The cause can hold a key.
            raise CheckError(msg) from None

    def _clean(self, clock: Clock) -> list[str]:
        """Empty the check folders, and return the folders that are not known to be empty."""
        deadline = clock.now() + CLEAN_LIMIT_SECONDS
        left = [self._folder(layer) for layer in LAYERS]
        for clean_pass in range(CLEAN_PASSES):
            if clean_pass:
                clock.sleep(CLEAN_WAIT_SECONDS)
            left = [folder for folder in left if clock.now() > deadline or not self._emptied(folder)]
            if not left or clock.now() > deadline:
                break
        if left:
            logger.warning("objects can remain in %s", ", ".join(left))
        return left

    def _emptied(self, folder: str) -> bool:
        """Delete the first page of objects in the folder and return whether the folder is empty after that."""
        try:
            entries = self._list(folder)
            if not entries:
                return True
            keys: DeleteRequest = {"Objects": [{"Key": entry["Key"]} for entry in entries], "Quiet": True}
            self._owner.delete_objects(Bucket=self._bucket, Delete=keys)
            return not self._list(folder)
        except Exception as err:  # noqa: BLE001
            # The next pass tries this folder again, and an error must not stop the other folders.
            logger.warning("cannot empty %s: %s", folder, describe(err))
            return False

    def _list(self, folder: str) -> list[ObjectEntry]:
        return self._owner.list_objects_v2(Bucket=self._bucket, Prefix=folder).get("Contents", [])


def read_variable(environ: Mapping[str, str], suffix: str) -> str:
    """Return a ``PADC_LAKE_*`` variable.

    Raises:
        CheckError: The variable is missing or empty.
    """
    value = environ.get(f"{ENV_PREFIX}{suffix}", "")
    if not value:
        msg = f"{ENV_PREFIX}{suffix} is missing or empty"
        raise CheckError(msg)
    return value


def read_owner(environ: Mapping[str, str]) -> LakeSettings:
    """Return the settings of the bucket with the key of the owner.

    Raises:
        CheckError: A variable is missing. The message holds its name.
    """
    try:
        return read_settings(environ)
    except KeyError as err:
        msg = f"missing {err.args[0]}"
        raise CheckError(msg) from err


def with_key(owner: LakeSettings, key: Mapping[str, str]) -> LakeSettings:
    """Return the settings of the bucket with another key.

    Raises:
        ValueError: The key-id or the secret is missing, empty or not a string. The message holds no value.
    """
    key_id, secret = key.get("key-id"), key.get("secret")
    if not (isinstance(key_id, str) and isinstance(secret, str) and key_id and secret):
        msg = "a key needs a key-id and a secret"
        raise ValueError(msg)
    return replace(owner, access_key_id=key_id, secret_access_key=secret)


def read_services(text: str) -> dict[str, Service]:
    """Parse the rights of the services.

    Raises:
        ValueError: The text is no JSON map of services, or a service has an unknown layer.
    """
    services: dict[str, Service] = {}
    for name, value in json.loads(text).items():
        layers, write = value["layers"], value["write"]
        if not isinstance(write, bool) or not isinstance(layers, list) or not set(layers) <= set(LAYERS):
            msg = f"service {name} needs a boolean write and known layers"
            raise ValueError(msg)
        services[name] = {"layers": layers, "write": write}
    if not services:
        msg = "no services"
        raise ValueError(msg)
    return services


def read_key_settings(environ: Mapping[str, str], owner: LakeSettings) -> KeySettings:
    """Read the rights and the keys of the services.

    Args:
        environ: The environment to read.
        owner: The settings of the bucket.

    Returns:
        The rights and the S3 settings of each service.

    Raises:
        CheckError: A variable is missing or has another shape. The message holds its name and no value.
    """
    text = read_variable(environ, "SERVICES")
    secrets = read_variable(environ, "SERVICE_SECRETS")
    variable = "SERVICES"
    try:
        services = read_services(text)
        variable = "SERVICE_SECRETS"
        keys = json.loads(secrets)
        connections = {name: with_key(owner, keys[f"{SECRET_PATH}{name}"]) for name in services}
    except (AttributeError, KeyError, TypeError, ValueError):
        msg = f"{ENV_PREFIX}{variable} does not have the shape of its tofu output"
        # The cause can hold a key.
        raise CheckError(msg) from None
    return KeySettings(services, connections)


def read_old_key(path: Path, owner: LakeSettings) -> LakeSettings:
    """Return the settings of the bucket with the key from a JSON file.

    Raises:
        CheckError: The file is not readable, or has no ``key-id`` and ``secret``. The message holds only the path.
    """
    try:
        return with_key(owner, json.loads(path.read_text()))
    except (AttributeError, OSError, ValueError):
        msg = f"{path} is not a readable JSON file with key-id and secret"
        # The cause can hold a key.
        raise CheckError(msg) from None


def run_check(environ: Mapping[str, str], connect: Connect, clock: Clock) -> None:
    """Check the key of every service, and log the outcome of each combination in the last round.

    Raises:
        CheckError: The environment is wrong, a right deviates, or a test object stays.
    """
    owner = read_owner(environ)
    prefix = read_variable(environ, "PREFIX")
    settings = read_key_settings(environ, owner)
    clients = {name: connect(connection) for name, connection in settings.connections.items()}
    probes = LakeProbes(owner.bucket, prefix, connect(owner), clients)
    expected = expected_outcomes(settings.services)
    last: dict[Probe, Outcome] = {}

    def one_round(deadline: float) -> Mapping[Probe, Outcome]:
        last.clear()
        last.update(probes.run(expected, clock, deadline))
        return dict(last)

    try:
        with probes.objects(clock):
            check(partial(one_round, clock.now() + LIMIT_SECONDS), expected, clock)
    finally:
        # An interrupted round leaves no outcomes, so there is nothing to show then.
        for probe, outcome in expected.items() if last else ():
            logger.info("%s", result_line(probe, last.get(probe), outcome))
    logger.info("Every key opens only its own layers, for %s s", GOOD_SECONDS)


def run_old_key(environ: Mapping[str, str], connect: Connect, clock: Clock, path: Path) -> None:
    """Wait until S3 refuses the key in the file, and log the time.

    Raises:
        CheckError: The environment or the file is wrong, or S3 does not refuse the key for ``GOOD_SECONDS``.
    """
    owner = read_owner(environ)
    prefix = read_variable(environ, "PREFIX")
    client = connect(read_old_key(path, owner))

    def attempt() -> Outcome:
        return outcome_of(lambda: client.list_objects_v2(Bucket=owner.bucket, Prefix=f"{prefix}/"), "old key")

    seconds = old_key_refused(attempt, clock)
    logger.info("S3 refuses the old key, first seen %.0f s after the start of this check", seconds)


def connect_with_retries(settings: LakeSettings) -> KeyClient:
    """Return a boto3 client that makes at most ``ATTEMPTS`` attempts of each request.

    botocore retries a request without an answer, a server error such as 500 or 503, and a throttling answer.
    It does not retry a 403.
    """
    # make_client declares only the methods that padc_lake uses, and boto3 has them all.
    return cast("KeyClient", make_client(settings, attempts=ATTEMPTS))


def main(argv: list[str], connect: Connect = connect_with_retries, clock: Clock | None = None) -> None:
    """Run ``check`` or ``old-key <file>`` with the ``PADC_LAKE_*`` variables."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    clock = clock or SystemClock()
    match argv:
        case ["check"]:
            run = partial(run_check, os.environ, connect, clock)
        case ["old-key", path]:
            run = partial(run_old_key, os.environ, connect, clock, Path(path))
        case _:
            msg = "usage: padc_s3_keys check | old-key <file>"
            raise SystemExit(msg)
    try:
        run()
    except CheckError as err:
        reason = str(err)
    except KeyboardInterrupt:
        reason = "interrupted"
    except Exception as err:  # noqa: BLE001
        # Edge of the CLI: the text or the traceback of a foreign exception can hold a key.
        reason = describe(err)
    else:
        return
    msg = f"padc_s3_keys {argv[0]} failed: {reason}"
    raise SystemExit(msg)


if __name__ == "__main__":
    # Without a handler these signals end Python before the owner removes the test objects.
    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, signal.default_int_handler)
    main(sys.argv[1:])
