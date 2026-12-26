"""Check from a pod in the integration cluster what that cluster can and cannot reach.

Each check runs as one ``sh -c`` line in the pod through ``kubectl exec``. The log holds per check its
name, the expected result, the measured result and OK or FOUT. It never holds the output of a psql or
openssl line.

Run through ``just padd-netcheck <env>``.
"""

import logging
import re
import shlex
import shutil
import subprocess
import sys
from ipaddress import IPv4Address
from typing import Literal

from pydantic import BaseModel, ConfigDict

logger = logging.getLogger(__name__)

Expect = Literal[
    "http_status", "select_one", "ducklake_denied", "timeout", "no_api_answer", "tls_accepted", "tls_refused"
]

NAMESPACE = "integration"
MARKER = "padd-netcheck-exit="
ARG_COUNT = 3
EXEC_TIMEOUT_SECONDS = 60
TCP_TIMEOUT_SECONDS = 5
HTTP_TIMEOUT_SECONDS = 10
KUBELET_PORT = 10250
HTTPS_PORT = 443
NO_HTTP_ANSWER = "000"
DUCKLAKE_DENIAL = 'permission denied for database "ducklake"'
HTTP_CODE = re.compile(r"\d{3}")
KAFKA_DIR = "/etc/kafka"
TLS_WAIT_SECONDS = 3
TLS_ESTABLISHED = "CONNECTION ESTABLISHED"
# handshake_failure, bad_certificate and certificate_required: the answers to a missing client certificate.
TLS_NO_CERTIFICATE_ALERT = re.compile(r"SSL alert number (40|42|116)\b")
SHELL_COMMAND_ERRORS = frozenset({126, 127})
PG_OPTIONS = f"sslmode=verify-full sslrootcert=/etc/pg/ca.crt connect_timeout={HTTP_TIMEOUT_SECONDS}"

EXPECTED: dict[Expect, str] = {
    "http_status": "een HTTP-status",
    "select_one": "1",
    "ducklake_denied": DUCKLAKE_DENIAL,
    "timeout": "time-out",
    "no_api_answer": "geen HTTP-antwoord",
    "tls_accepted": "een geslaagde handshake",
    "tls_refused": "een geweigerde handshake",
}


class Targets(BaseModel):
    """The addresses the checks probe."""

    model_config = ConfigDict(frozen=True)

    api_url: str
    data_node_ip: IPv4Address
    ops_lb_ip: IPv4Address
    data_api_url: str
    traefik_nodeport: int | None
    kafka_bootstrap: str | None


class Check(BaseModel):
    """One check: a ``sh -c`` line in the pod and the result it expects."""

    model_config = ConfigDict(frozen=True)

    name: str
    command: str
    expect: Expect


class ProbeResult(BaseModel):
    """The exit code and output of one command in the pod."""

    model_config = ConfigDict(frozen=True)

    returncode: int
    stdout: str
    stderr: str


class ExecError(RuntimeError):
    """kubectl exec failed before the command in the pod reported its exit code."""


def _psql(role: str, password_env: str, database: str) -> str:
    """Return a psql line that runs ``select 1`` as a role, with the password from the pod environment."""
    conninfo = shlex.quote(f"dbname={database} user={role} {PG_OPTIONS}")
    return f"PGPASSWORD=\"${password_env}\" psql {conninfo} -tAc 'select 1'"


def _tcp(ip: IPv4Address, port: int) -> str:
    """Return an nc line that opens a TCP connection to an address."""
    return f"nc -z -w {TCP_TIMEOUT_SECONDS} {ip} {port}"


def _tls(address: str, client: str = "") -> str:
    """Return an openssl line that opens a verified TLS connection and holds it open for a refusal.

    The certificate of the broker must be of the CA and of the host in the address.
    In TLS 1.3 the broker refuses a client certificate only after the handshake of the client is done.
    """
    host = shlex.quote(address.rpartition(":")[0])
    verify = f"-CAfile {KAFKA_DIR}/ca.crt -verify_hostname {host} -verify_return_error"
    return f"sleep {TLS_WAIT_SECONDS} | openssl s_client -brief -connect {shlex.quote(address)} {verify}{client}"


def _kafka_checks(bootstrap: str) -> tuple[Check, Check]:
    """Return the checks of the Kafka listener, with and without the certificate of the user ``verify``."""
    client = f" -cert {KAFKA_DIR}/client.crt -key {KAFKA_DIR}/client.key"
    return (
        Check(name="kafka mTLS", command=_tls(bootstrap, client), expect="tls_accepted"),
        Check(name="kafka zonder certificaat", command=_tls(bootstrap), expect="tls_refused"),
    )


def build_checks(targets: Targets) -> tuple[Check, ...]:
    """Build the checks of the egress allowlist, and those of Kafka while it is on.

    Args:
        targets: The addresses to probe.

    Returns:
        Eight checks, one more with ``traefik_nodeport`` and two more with ``kafka_bootstrap``.
    """
    status = f"-o /dev/null -w '%{{http_code}}' --max-time {HTTP_TIMEOUT_SECONDS}"
    checks = [
        Check(name="OEAPI", command=f"curl -sS {status} {shlex.quote(targets.api_url)}", expect="http_status"),
        Check(name="ods_reader -> ods", command=_psql("ods_reader", "ODS_READER_PASSWORD", "ods"), expect="select_one"),
        Check(
            name="ods_reader -> ducklake",
            command=_psql("ods_reader", "ODS_READER_PASSWORD", "ducklake"),
            expect="ducklake_denied",
        ),
        Check(name="uc3 -> uc3", command=_psql("uc3", "UC3_PASSWORD", "uc3"), expect="select_one"),
        Check(name="uc3 -> ducklake", command=_psql("uc3", "UC3_PASSWORD", "ducklake"), expect="ducklake_denied"),
        Check(name=f"Dagster-LB :{HTTPS_PORT}", command=_tcp(targets.ops_lb_ip, HTTPS_PORT), expect="timeout"),
        Check(name=f"node :{KUBELET_PORT}", command=_tcp(targets.data_node_ip, KUBELET_PORT), expect="timeout"),
    ]
    if targets.traefik_nodeport is not None:
        port = targets.traefik_nodeport
        checks.append(Check(name=f"NodePort :{port}", command=_tcp(targets.data_node_ip, port), expect="timeout"))
    version_url = shlex.quote(f"{targets.data_api_url}/version")
    api = f"curl -sk --max-time {HTTP_TIMEOUT_SECONDS} -o /dev/null -w '%{{http_code}}' {version_url}"
    checks.append(Check(name="API datacluster", command=api, expect="no_api_answer"))
    if targets.kafka_bootstrap is not None:
        checks.extend(_kafka_checks(targets.kafka_bootstrap))
    return tuple(checks)


def _tls_outcome(result: ProbeResult) -> Literal["tls_accepted", "tls_refused"] | None:
    """Return whether the broker accepted or refused the client, or None when openssl shows neither."""
    if result.returncode == 0:
        return "tls_accepted" if TLS_ESTABLISHED in result.stderr else None
    return "tls_refused" if TLS_NO_CERTIFICATE_ALERT.search(result.stderr) else None


def judge(check: Check, result: ProbeResult) -> bool:
    """Return whether a result is the one the check expects."""
    code = result.stdout.strip()
    match check.expect:
        case "http_status":
            return HTTP_CODE.fullmatch(code) is not None and code != NO_HTTP_ANSWER
        case "select_one":
            return result.returncode == 0 and code == "1"
        case "ducklake_denied":
            return result.returncode != 0 and DUCKLAKE_DENIAL in result.stderr
        case "timeout":
            return result.returncode != 0 and result.returncode not in SHELL_COMMAND_ERRORS
        case "no_api_answer":
            return code == NO_HTTP_ANSWER
        case "tls_accepted" | "tls_refused":
            return _tls_outcome(result) == check.expect


def describe(check: Check, result: ProbeResult) -> str:
    """Describe the measured result without the output of a psql or openssl line.

    Args:
        check: The check that ran.
        result: Its result.

    Returns:
        An HTTP code, ``1``, the denial, the TLS result, or the exit code.
    """
    code = result.stdout.strip()
    match check.expect:
        case "http_status" | "no_api_answer":
            return code if HTTP_CODE.fullmatch(code) else f"exit {result.returncode}, geen HTTP-code"
        case "select_one":
            return "1" if judge(check, result) else f"exit {result.returncode}"
        case "ducklake_denied":
            denied = DUCKLAKE_DENIAL in result.stderr
            return f"exit {result.returncode}, {'geweigerd' if denied else 'geen weigering'}"
        case "timeout":
            if result.returncode in SHELL_COMMAND_ERRORS:
                return f"exit {result.returncode}, commando niet gevonden of niet uitvoerbaar"
            return f"exit {result.returncode}, geen verbinding" if result.returncode else "verbonden"
        case "tls_accepted" | "tls_refused":
            outcome = _tls_outcome(result)
            return f"exit {result.returncode}, {EXPECTED[outcome] if outcome else 'geen TLS-antwoord'}"


def parse_exec(kubectl_returncode: int, stdout: str, stderr: str) -> ProbeResult:
    """Read the exit code of the pod command from the marker at the end of stderr.

    Args:
        kubectl_returncode: The exit code of kubectl.
        stdout: The stdout of kubectl.
        stderr: The stderr of kubectl, which ends with the marker.

    Returns:
        The result of the command in the pod, with the marker removed from stderr.

    Raises:
        ExecError: If the marker is missing, so kubectl failed itself.
    """
    head, marker, tail = stderr.rpartition(MARKER)
    if not marker or not tail.strip().isdigit():
        msg = f"kubectl exec failed with exit {kubectl_returncode}"
        raise ExecError(msg)
    return ProbeResult(returncode=int(tail), stdout=stdout, stderr=head)


def run_check(kubectl: str, kubeconfig: str, pod: str, check: Check) -> ProbeResult:
    """Run one check in the pod with kubectl exec.

    Args:
        kubectl: The path of kubectl.
        kubeconfig: The kubeconfig of the integration cluster.
        pod: The pod in the namespace ``integration``.
        check: The check to run.

    Returns:
        The result of the command in the pod.

    Raises:
        ExecError: If kubectl failed itself or ran longer than its time limit.
    """
    script = f'{check.command}; echo "{MARKER}$?" >&2'
    args = [kubectl, "--kubeconfig", kubeconfig, "-n", NAMESPACE, "exec", pod, "--", "sh", "-c", script]
    try:
        completed = subprocess.run(args, capture_output=True, text=True, timeout=EXEC_TIMEOUT_SECONDS, check=False)  # noqa: S603
    except subprocess.TimeoutExpired as err:
        msg = f"kubectl exec ran longer than {EXEC_TIMEOUT_SECONDS} s"
        raise ExecError(msg) from err
    return parse_exec(completed.returncode, completed.stdout, completed.stderr)


def main(argv: list[str]) -> None:
    """Run every check in the pod and exit 1 on a FOUT.

    Args:
        argv: The kubeconfig path, the pod name and the targets as JSON.

    Raises:
        SystemExit: On wrong arguments, a missing kubectl, or a check with FOUT.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if len(argv) != ARG_COUNT:
        msg = "usage: padd_netcheck <kubeconfig> <pod> <targets-json>"
        raise SystemExit(msg)
    kubectl = shutil.which("kubectl")
    if kubectl is None:
        msg = "kubectl not found"
        raise SystemExit(msg)
    kubeconfig, pod, targets_json = argv
    targets = Targets.model_validate_json(targets_json)
    failed = 0
    for check in build_checks(targets):
        try:
            result = run_check(kubectl, kubeconfig, pod, check)
        except ExecError as err:
            logger.info("%s: verwacht %s, gemeten %s, %s", check.name, EXPECTED[check.expect], err, "FOUT")
            failed += 1
            continue
        ok = judge(check, result)
        failed += not ok
        logger.info(
            "%s: verwacht %s, gemeten %s, %s",
            check.name,
            EXPECTED[check.expect],
            describe(check, result),
            "OK" if ok else "FOUT",
        )
    if failed:
        logger.info("%s van de checks gaven FOUT", failed)
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
