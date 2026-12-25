"""Checks of a cloud run of the demo, after the demo script steps 0 to 6.

Tests without a marker belong to the profile `lakehouse`.
Tests with the marker `integration` belong to the profile `integratie`.
"""

import sys
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from cloudrun import MIN_CERT_DAYS, days_left, peer_certificate, redirect_hosts, write_probe
from etl.gold_ods import ODS_ASSET_KEY
from kafka_access import run_access_check_job, skipped_checks
from oeapi import HTTP_OK, ROLE_ACCOUNT, DemoSettings, OeapiClient, load_validator
from srdp.ods.assets import ODS_CHECK_NAME
from stack import DAGSTER_CONTAINER, Chain, Clock, CommandError, Runner, command_runner
from targets import TargetSettings
from test_demo import CDC_BRONZE_ASSET, HTTP_UNAUTHORIZED

LAKEHOUSE_TLS_HOSTS = ("api", "auth", "dagster", "marquez")
INTEGRATION_TLS_HOSTS = ("gateway", "portal")
TLS_TIMEOUT_SECONDS = 10
EVENT_LISTENER_CONTAINER = "srdp-gold-event-listener"
UC3_WAIT_SECONDS = 120
UC3_POLL_SECONDS = 5
CURL_IMAGE = "docker.io/curlimages/curl@sha256:7e4453d5b75226300a567e6b7b865d8c0da503d1550bbf5cd57849d69c8d9d4c"
MONITORING_NETWORK = "srdp-monitoring"
PROMETHEUS_QUERY_URL = "http://prometheus:9090/api/v1/query"
GATEWAY_UP_QUERY = 'query=up{job="gravitee-gateway"}'
PROMETHEUS_SUCCESS = "success"
TARGET_UP = "1"
KUBERNETES = "kubernetes"
PUBLIC_GATEWAY_ISSUE = "https://github.com/ceferonl/polder/issues/444"


class _PrometheusSample(BaseModel):
    value: tuple[float, str]


class _PrometheusData(BaseModel):
    result: list[_PrometheusSample]


class _PrometheusAnswer(BaseModel):
    status: str
    data: _PrometheusData


def _skip_on_kubernetes(target_settings: TargetSettings, reason: str) -> None:
    """Skip the test on target kubernetes with the given reason."""
    if target_settings.target == KUBERNETES:
        pytest.skip(reason)


def _assert_certificate(host: str) -> None:
    """Assert that the TLS handshake with a host succeeds and the certificate lasts long enough."""
    cert = peer_certificate(host, TLS_TIMEOUT_SECONDS)
    not_after = cert["notAfter"]
    assert isinstance(not_after, str), f"{host}: certificate has no notAfter"
    days = days_left(not_after, datetime.now(UTC))
    assert days >= MIN_CERT_DAYS, f"{host}: certificate ends in {days} days, expected at least {MIN_CERT_DAYS}"


@pytest.mark.parametrize("host", LAKEHOUSE_TLS_HOSTS)
def test_tls_certificate_valid(host: str, settings: DemoSettings) -> None:
    """The certificate of a lakehouse host is valid for at least MIN_CERT_DAYS days."""
    _assert_certificate(f"{host}.{settings.domain}")


def test_login_redirects_to_zitadel(http: httpx.Client, settings: DemoSettings) -> None:
    """An anonymous request to Dagster redirects to the Zitadel host."""
    hosts = redirect_hosts(http, f"https://dagster.{settings.domain}/")
    assert f"auth.{settings.domain}".lower() in hosts


def test_oidc_issuer_is_auth_host(http: httpx.Client, settings: DemoSettings) -> None:
    """The OIDC discovery document names the auth host as issuer."""
    response = http.get(f"https://auth.{settings.domain}/.well-known/openid-configuration")
    assert response.status_code == HTTP_OK
    assert response.json()["issuer"].lower() == f"https://auth.{settings.domain}".lower()


def test_app_cannot_write(runner: Runner) -> None:
    """The read-only role of the API refuses a write on the catalog and on the storage."""
    probe = write_probe(runner)
    assert probe.refused, f"write probe: {probe}"


def test_lineage_in_marquez(runner: Runner) -> None:
    """The lineage check in the Dagster container finds the jobs and datasets in Marquez."""
    runner(["exec", DAGSTER_CONTAINER, "python", "-m", "etl.cli", "check-lineage"], None)


@pytest.mark.integration
@pytest.mark.parametrize("host", INTEGRATION_TLS_HOSTS)
def test_tls_certificate_valid_integration(host: str, settings: DemoSettings, target_settings: TargetSettings) -> None:
    """The certificate of an integration host is valid for at least MIN_CERT_DAYS days."""
    if target_settings.gateway_url:
        pytest.skip(f"the gateway has no public host on this target, see {PUBLIC_GATEWAY_ISSUE}")
    _assert_certificate(f"{host}.{settings.domain}")


@pytest.mark.integration
def test_cdc_chain_present(chain: Chain) -> None:
    """Dagster knows the CDC bronze asset of path D."""
    assert chain.has_asset(CDC_BRONZE_ASSET), "profile integratie needs the CDC chain of path D"


@pytest.mark.integration
def test_ods_matches_gold(chain: Chain) -> None:
    """The newest ODS check found the ODS equal to gold."""
    assert chain.latest_check(ODS_ASSET_KEY.path, ODS_CHECK_NAME).success


@pytest.mark.integration
def test_kafka_access_rules(
    runner: Runner, target_settings: TargetSettings, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    """The Kafka access check passes, in the event listener or in a Job on kubernetes."""
    if target_settings.target == KUBERNETES:
        log = run_access_check_job(command_runner("kubectl"), target_settings.namespace, clock)
        with capsys.disabled():
            for line in skipped_checks(log):
                sys.stderr.write(f"\nNOT RUN: {line}\n")
        return
    runner(["exec", EVENT_LISTENER_CONTAINER, "python", "-m", "srdp.events.access_check"], None)


@pytest.mark.integration
def test_uc3_delivery_lineage(runner: Runner, clock: Clock) -> None:
    """The UC3 lineage path from the SFTP dataset to gold appears within UC3_WAIT_SECONDS."""
    deadline = clock.monotonic() + UC3_WAIT_SECONDS
    while True:
        try:
            runner(["exec", DAGSTER_CONTAINER, "python", "-m", "etl.cli", "check-uc3"], None)
        except CommandError:
            if clock.monotonic() >= deadline:
                raise
            clock.sleep(UC3_POLL_SECONDS)
        else:
            return


@pytest.mark.integration
def test_gateway_serves_oeapi_v2(
    http: httpx.Client, settings: DemoSettings, tokens: dict[str, SecretStr], target_settings: TargetSettings
) -> None:
    """The gateway serves OEAPI v2 persons with a token and refuses a call without one."""
    url = f"{target_settings.gateway_base(settings.domain)}/v2/oeapi"
    response = OeapiClient(http, load_validator(url), url).get("/persons", tokens[ROLE_ACCOUNT])
    assert response.status_code == HTTP_OK
    assert http.get(f"{url}/persons").status_code == HTTP_UNAUTHORIZED


@pytest.mark.integration
def test_gateway_metrics_in_prometheus(runner: Runner, target_settings: TargetSettings) -> None:
    """Prometheus inside the stack reports the gateway target as up."""
    _skip_on_kubernetes(target_settings, "the Prometheus of path D is a Compose service only")
    argv = [
        "run",
        "--rm",
        "--network",
        MONITORING_NETWORK,
        CURL_IMAGE,
        "-s",
        "-G",
        "--data-urlencode",
        GATEWAY_UP_QUERY,
        PROMETHEUS_QUERY_URL,
    ]
    answer = _PrometheusAnswer.model_validate_json(runner(argv, None))
    assert answer.status == PROMETHEUS_SUCCESS
    assert answer.data.result, "Prometheus has no up series of job gravitee-gateway"
    assert answer.data.result[0].value[1] == TARGET_UP
