"""Tests for the network check of the integration cluster."""

import logging
import shutil
import socket
import subprocess
import time
from collections.abc import Callable
from ipaddress import IPv4Address
from pathlib import Path

import pytest

from srdp.setup import padd_netcheck
from srdp.setup.padd_netcheck import (
    MARKER,
    Check,
    ExecError,
    ProbeResult,
    Targets,
    build_checks,
    describe,
    judge,
    main,
    parse_exec,
)

NAMES = (
    "OEAPI",
    "ods_reader -> ods",
    "ods_reader -> ducklake",
    "uc3 -> uc3",
    "uc3 -> ducklake",
    "Dagster-LB :443",
    "node :10250",
    "NodePort :30443",
    "API datacluster",
)
PSQL_ROW = "rij-uit-psql-42"
KUBECONFIG = "kubeconfig-padd-dev.yaml"
DENIED = 'FATAL:  permission denied for database "ducklake"'
BOOTSTRAP = "kafka.example.org:20184"
ESTABLISHED = "CONNECTION ESTABLISHED\n"
ALERT = "error:0A00045C:SSL routines:ssl3_read_bytes:alert:rec_layer_s3.c:918:SSL alert number "


def make_targets(nodeport: int | None = 30443, kafka_bootstrap: str | None = None) -> Targets:
    """Return targets with documentation addresses."""
    return Targets(
        api_url="https://api.dev.hhs.example.org/persons",
        data_node_ip=IPv4Address("192.0.2.10"),
        ops_lb_ip=IPv4Address("192.0.2.20"),
        data_api_url="https://data-api.example.org",
        traefik_nodeport=nodeport,
        kafka_bootstrap=kafka_bootstrap,
    )


def check_named(name: str, targets: Targets | None = None) -> Check:
    """Return the check with one name."""
    return next(check for check in build_checks(targets or make_targets()) if check.name == name)


def test_build_checks_covers_spec() -> None:
    """With a NodePort there are nine checks, one per spec rule."""
    checks = build_checks(make_targets())
    assert tuple(check.name for check in checks) == NAMES


def test_no_nodeport_drops_check() -> None:
    """Without a NodePort the node 10250 check stays and the NodePort check goes."""
    names = [check.name for check in build_checks(make_targets(None))]
    assert len(names) == len(NAMES) - 1
    assert "node :10250" in names
    assert not [name for name in names if name.startswith("NodePort")]


def test_kafka_checks_only_with_bootstrap() -> None:
    """The two Kafka checks come after the other checks, and only with a bootstrap address."""
    names = [check.name for check in build_checks(make_targets(kafka_bootstrap=BOOTSTRAP))]
    assert names == [*NAMES, "kafka mTLS", "kafka zonder certificaat"]


def kafka_check(name: str) -> Check:
    """Return a Kafka check."""
    return check_named(name, make_targets(kafka_bootstrap=BOOTSTRAP))


def test_kafka_mtls_uses_the_verify_files() -> None:
    """The mTLS check verifies the broker and offers the certificate of the mounted Secret."""
    command = kafka_check("kafka mTLS").command
    assert f"-connect {BOOTSTRAP} " in command
    assert "-CAfile /etc/kafka/ca.crt" in command
    assert "-verify_return_error" in command
    assert "-cert /etc/kafka/client.crt -key /etc/kafka/client.key" in command


def test_kafka_without_cert_offers_none() -> None:
    """The second check verifies the broker too, but offers no certificate."""
    command = kafka_check("kafka zonder certificaat").command
    assert f"-connect {BOOTSTRAP} " in command
    assert "-CAfile /etc/kafka/ca.crt" in command
    assert "-verify_return_error" in command
    assert "-cert" not in command
    assert "-key" not in command


@pytest.mark.parametrize(
    ("returncode", "stderr", "expected"),
    [
        (0, f"{ESTABLISHED}Verification: OK\n", True),
        # In TLS 1.3 the client is done before the broker refuses the certificate.
        (1, f"{ESTABLISHED}{ALERT}116\n", False),
        (1, "connect:errno=111\n", False),
        (0, "", False),
    ],
)
def test_judge_kafka_mtls(returncode: int, stderr: str, *, expected: bool) -> None:
    """Only an established connection that the broker keeps open passes."""
    assert judge(kafka_check("kafka mTLS"), probe(returncode=returncode, stderr=stderr)) is expected


@pytest.mark.parametrize(
    ("returncode", "stderr", "expected"),
    [
        (1, f"{ESTABLISHED}{ALERT}116\n", True),
        (1, f"{ALERT}42\n", True),
        (1, f"{ALERT}40\n", True),
        (0, f"{ESTABLISHED}Verification: OK\n", False),
        (1, "connect:errno=111\n", False),
        (1, "error:0A000086:SSL routines::certificate verify failed\n", False),
        (1, f"{ALERT}80\n", False),
        (127, "sh: openssl: not found\n", False),
        (1, "", False),
    ],
)
def test_kafka_without_cert_expects_refusal(returncode: int, stderr: str, *, expected: bool) -> None:
    """Only a TLS alert about the certificate is a refusal, a broken network or a wrong CA is not."""
    assert judge(kafka_check("kafka zonder certificaat"), probe(returncode=returncode, stderr=stderr)) is expected


@pytest.mark.parametrize("name", ["kafka mTLS", "kafka zonder certificaat"])
def test_describe_kafka_hides_output(name: str) -> None:
    """The description holds the exit code and no output of openssl."""
    text = describe(kafka_check(name), probe(returncode=1, stderr=f"{PSQL_ROW} {ALERT}116"))
    assert "exit 1" in text
    assert PSQL_ROW not in text


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
@pytest.mark.parametrize("version", ["-tls1_2", "-tls1_3"])
@pytest.mark.parametrize(("server_name", "expected"), [("localhost", True), ("other.example.org", False)])
def test_kafka_checks_against_a_tls_server(tmp_path: Path, version: str, server_name: str, *, expected: bool) -> None:
    """Both checks pass on a server that needs a client certificate, and fail when its certificate has another name."""
    for name, subject in (("server", server_name), ("client", "verify")):
        run_openssl(
            f"req -x509 -newkey rsa:2048 -nodes -days 1 -addext subjectAltName=DNS:{subject}",
            f"-subj /CN={subject} -keyout {tmp_path}/{name}.key -out {tmp_path}/{name}.crt",
        )
    (tmp_path / "server.crt").rename(tmp_path / "ca.crt")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    command = (
        f"openssl s_server -accept 127.0.0.1:{port} -cert {tmp_path}/ca.crt -key {tmp_path}/server.key"
        f" -CAfile {tmp_path}/client.crt -Verify 1 -verify_return_error -quiet {version}"
    )
    with subprocess.Popen(  # noqa: S603
        command.split(), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ) as server:
        try:
            wait_for_port(port)
            for check in build_checks(make_targets(kafka_bootstrap=f"localhost:{port}"))[-2:]:
                line = check.command.replace("/etc/kafka", str(tmp_path))
                done = subprocess.run(["sh", "-c", line], capture_output=True, text=True, check=False)  # noqa: S603, S607
                result = ProbeResult(returncode=done.returncode, stdout=done.stdout, stderr=done.stderr)
                assert judge(check, result) is expected, (check.name, result)
                if not expected:
                    assert result.returncode != 0, (check.name, result)
        finally:
            server.kill()


def run_openssl(*args: str) -> None:
    """Run openssl with the words of the arguments."""
    subprocess.run(["openssl", *" ".join(args).split()], check=True, capture_output=True)  # noqa: S603, S607


def wait_for_port(port: int) -> None:
    """Wait until a local port accepts a connection."""
    for _ in range(100):
        with socket.socket() as client:
            if client.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.05)
    pytest.fail(f"port {port} does not answer")


def test_commands_hold_no_password() -> None:
    """Each psql command reads its password from the pod environment."""
    checks = build_checks(make_targets())
    psql = [check for check in checks if "psql" in check.command]
    assert len(psql) == 4
    for check in psql:
        assert 'PGPASSWORD="$ODS_READER_PASSWORD"' in check.command or 'PGPASSWORD="$UC3_PASSWORD"' in check.command
        assert "sslmode=verify-full" in check.command
        assert "sslrootcert=/etc/pg/ca.crt" in check.command
    for check in checks:
        assert "PGPASSWORD=" not in check.command.replace('PGPASSWORD="$', "")


@pytest.mark.parametrize(
    ("name", "role", "database"),
    [
        ("ods_reader -> ods", "ods_reader", "ods"),
        ("ods_reader -> ducklake", "ods_reader", "ducklake"),
        ("uc3 -> uc3", "uc3", "uc3"),
        ("uc3 -> ducklake", "uc3", "ducklake"),
    ],
)
def test_psql_check_uses_role(name: str, role: str, database: str) -> None:
    """Each psql check connects as its role to its database."""
    command = check_named(name).command
    assert f"user={role} " in command
    assert f"dbname={database} " in command


def test_tcp_checks_use_nc() -> None:
    """The TCP checks probe the target addresses with a five second time-out."""
    assert check_named("Dagster-LB :443").command == "nc -z -w 5 192.0.2.20 443"
    assert check_named("node :10250").command == "nc -z -w 5 192.0.2.10 10250"
    assert check_named("NodePort :30443").command == "nc -z -w 5 192.0.2.10 30443"


def test_api_check_targets_version() -> None:
    """The data-cluster API check asks /version with a ten second limit."""
    check = check_named("API datacluster")
    assert check.command == "curl -sk --max-time 10 -o /dev/null -w '%{http_code}' https://data-api.example.org/version"
    assert check.expect == "no_api_answer"


def test_url_is_shell_quoted() -> None:
    """A URL with shell syntax stays one quoted word."""
    targets = make_targets().model_copy(update={"api_url": "https://x.example.org/$(id)"})
    assert "'https://x.example.org/$(id)'" in check_named("OEAPI", targets).command


def probe(returncode: int = 0, stdout: str = "", stderr: str = "") -> ProbeResult:
    """Return a probe result."""
    return ProbeResult(returncode=returncode, stdout=stdout, stderr=stderr)


@pytest.mark.parametrize(("stdout", "expected"), [("401", True), ("000", False), ("", False), ("40", False)])
def test_judge_http_status(stdout: str, *, expected: bool) -> None:
    """Three digits other than 000 are an HTTP status."""
    assert judge(check_named("OEAPI"), probe(stdout=stdout)) is expected


@pytest.mark.parametrize(("returncode", "expected"), [(2, True), (0, False)])
def test_judge_ducklake_denied(returncode: int, *, expected: bool) -> None:
    """Only a failed psql with the denial passes."""
    check = check_named("uc3 -> ducklake")
    assert judge(check, probe(returncode=returncode, stderr=DENIED)) is expected


def test_judge_ducklake_other_error() -> None:
    """A failure without the denial does not pass."""
    check = check_named("uc3 -> ducklake")
    assert judge(check, probe(returncode=2, stderr="timeout expired")) is False


@pytest.mark.parametrize(("returncode", "stdout", "expected"), [(0, "1\n", True), (2, "1", False), (0, "2", False)])
def test_judge_select_one(returncode: int, stdout: str, *, expected: bool) -> None:
    """Exit 0 with stdout 1 passes."""
    assert judge(check_named("uc3 -> uc3"), probe(returncode=returncode, stdout=stdout)) is expected


@pytest.mark.parametrize(("returncode", "expected"), [(1, True), (0, False), (126, False), (127, False)])
def test_judge_timeout(returncode: int, *, expected: bool) -> None:
    """Only a failed connection passes, a missing or broken nc does not."""
    assert judge(check_named("node :10250"), probe(returncode=returncode)) is expected


@pytest.mark.parametrize("returncode", [126, 127])
def test_describe_no_timeout_on_shell_error(returncode: int) -> None:
    """A missing or broken nc is not described as no connection."""
    text = describe(check_named("node :10250"), probe(returncode=returncode))
    assert "geen verbinding" not in text
    assert "niet gevonden" in text


@pytest.mark.parametrize(("stdout", "expected"), [("000", True), ("403", False)])
def test_judge_no_api_answer(stdout: str, *, expected: bool) -> None:
    """Only no HTTP answer passes."""
    assert judge(check_named("API datacluster"), probe(returncode=28, stdout=stdout)) is expected


def test_describe_hides_psql_output() -> None:
    """The description of a psql check holds no stdout or stderr."""
    for name in ("ods_reader -> ods", "uc3 -> ducklake"):
        text = describe(check_named(name), probe(returncode=2, stdout=PSQL_ROW, stderr=PSQL_ROW))
        assert PSQL_ROW not in text


def test_parse_exec_reads_marker() -> None:
    """The exit code comes from the marker, and the marker leaves stderr."""
    result = parse_exec(1, "000", f"curl: (28) timeout\n{MARKER}28\n")
    assert result == ProbeResult(returncode=28, stdout="000", stderr="curl: (28) timeout\n")


def test_parse_exec_marker_after_text() -> None:
    """A marker right after stderr text without a newline still counts."""
    result = parse_exec(2, "", f"{DENIED}{MARKER}2\n")
    assert result == ProbeResult(returncode=2, stdout="", stderr=DENIED)


def test_parse_exec_without_marker_fails() -> None:
    """Without the marker kubectl itself failed."""
    with pytest.raises(ExecError, match="exit 1"):
        parse_exec(1, "", 'Error from server (NotFound): pods "padd-netcheck" not found\n')


def fake_run(outcomes: dict[str, tuple[int, str, str]]) -> Callable[..., subprocess.CompletedProcess[str]]:
    """Return a subprocess.run stand-in that answers per check command."""

    def run(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        command = args[-1]
        for key, (returncode, stdout, stderr) in outcomes.items():
            if key in command:
                return subprocess.CompletedProcess(args, returncode, stdout, f"{stderr}{MARKER}{returncode}\n")
        msg = f"unexpected command {command}"
        raise AssertionError(msg)

    return run


PASSING = {
    "persons": (0, "401", ""),
    "dbname=ods ": (0, "1\n", ""),
    "dbname=uc3 ": (0, "1\n", ""),
    "dbname=ducklake ": (2, "", DENIED),
    "nc -z": (1, "", ""),
    "/version": (28, "000", ""),
}


@pytest.fixture(autouse=True)
def kubectl_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let main find kubectl without a real binary."""
    monkeypatch.setattr(padd_netcheck.shutil, "which", lambda _: "/usr/bin/kubectl")


def run_main(monkeypatch: pytest.MonkeyPatch, outcomes: dict[str, tuple[int, str, str]]) -> None:
    """Run main with a fake kubectl."""
    monkeypatch.setattr(padd_netcheck.subprocess, "run", fake_run(outcomes))
    main([KUBECONFIG, "padd-netcheck", make_targets().model_dump_json()])


def test_main_passes_on_expected(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """Every expected result logs OK and main returns."""
    caplog.set_level(logging.INFO)
    run_main(monkeypatch, PASSING)
    assert caplog.text.count(" OK") == len(NAMES)
    assert "FOUT" not in caplog.text


def test_main_fails_on_reachable_api(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """An HTTP answer of the data-cluster API logs FOUT and exits 1."""
    caplog.set_level(logging.INFO)
    with pytest.raises(SystemExit) as exc:
        run_main(monkeypatch, {**PASSING, "/version": (0, "403", "")})
    assert exc.value.code == 1
    assert "API datacluster" in caplog.text
    assert "FOUT" in caplog.text


def test_main_logs_no_psql_output(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """A wrong psql answer is FOUT, and its output stays out of the log."""
    caplog.set_level(logging.INFO)
    wrong = (0, PSQL_ROW, PSQL_ROW)
    with pytest.raises(SystemExit):
        run_main(monkeypatch, {**PASSING, "dbname=ods ": wrong, "dbname=ducklake ": wrong})
    assert PSQL_ROW not in caplog.text


def test_main_fails_on_kubectl_error(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """A kubectl failure on a time-out check is FOUT, not a time-out."""

    def run(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 1, "", "error: unable to upgrade connection\n")

    caplog.set_level(logging.INFO)
    monkeypatch.setattr(padd_netcheck.subprocess, "run", run)
    with pytest.raises(SystemExit):
        main([KUBECONFIG, "padd-netcheck", make_targets().model_dump_json()])
    assert " OK" not in caplog.text


def test_main_fails_on_exec_timeout(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """A hanging kubectl on a time-out check is FOUT, not a time-out."""

    def run(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(args, 60)

    caplog.set_level(logging.INFO)
    monkeypatch.setattr(padd_netcheck.subprocess, "run", run)
    with pytest.raises(SystemExit):
        main([KUBECONFIG, "padd-netcheck", make_targets().model_dump_json()])
    assert " OK" not in caplog.text
