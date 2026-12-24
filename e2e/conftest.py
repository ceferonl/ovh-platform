"""Fixtures of the live demo script and the note about the Entra login."""

import time
from collections.abc import Iterator

import httpx
import pytest
from pydantic import SecretStr

from oeapi import DemoSettings, OeapiClient, demo_http_client, fetch_token, load_accounts, load_validator
from stack import Chain, Clock, RunLimits, Runner, docker_graphql, stopped_schedule
from targets import TargetSettings, target_runner

ENTRA_NOTE = "NOT TESTED: Entra login. It is a manual test, see https://github.com/ceferonl/srdp-hhs-demo/issues/28"


class SystemClock:
    """Clock that reads and waits on the real time."""

    def sleep(self, seconds: float) -> None:
        """Wait for the given time."""
        time.sleep(seconds)

    def monotonic(self) -> float:
        """Return a monotonic time in seconds."""
        return time.monotonic()


@pytest.fixture(scope="session")
def target_settings() -> TargetSettings:
    """Target of the test set, read from SRDP_TESTSET_TARGET and SRDP_TESTSET_NAMESPACE."""
    return TargetSettings()


@pytest.fixture(scope="session")
def runner(target_settings: TargetSettings) -> Runner:
    """Runner for the target of SRDP_TESTSET_TARGET, compose by default."""
    return target_runner(target_settings)


@pytest.fixture(scope="session")
def clock() -> Clock:
    """Clock on the real time."""
    return SystemClock()


@pytest.fixture(scope="session")
def chain(runner: Runner, clock: Clock) -> Chain:
    """Control of the HHs chain job through the Dagster GraphQL API."""
    return Chain(docker_graphql(runner), RunLimits(), clock)


@pytest.fixture(scope="session", autouse=True)
def known_run_ids(chain: Chain) -> Iterator[set[str]]:
    """Stop the chain schedule for the whole run and yield the run ids from before the run."""
    with stopped_schedule(chain) as snapshot:
        yield set(snapshot)


@pytest.fixture(scope="session")
def settings() -> DemoSettings:
    """Settings of the demo run, read from the environment."""
    return DemoSettings()


@pytest.fixture(scope="session")
def http() -> Iterator[httpx.Client]:
    """HTTP client that connects over IPv4 and follows no redirects."""
    with demo_http_client() as client:
        yield client


@pytest.fixture(scope="session")
def oeapi(http: httpx.Client, settings: DemoSettings) -> OeapiClient:
    """OEAPI client that validates every response."""
    return OeapiClient(http, load_validator(settings.api_url), settings.api_url)


@pytest.fixture(scope="session")
def tokens(http: httpx.Client, settings: DemoSettings) -> dict[str, SecretStr]:
    """One access token per service account, by account name."""
    return {account.name: fetch_token(http, settings, account) for account in load_accounts(settings.clients_file)}


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    """Write the note that the Entra login is not part of this test."""
    terminalreporter.write_line(ENTRA_NOTE)
