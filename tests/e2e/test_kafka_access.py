"""Offline tests for the Kafka access check Job in `e2e/kafka_access.py`."""

import json
from collections.abc import Sequence
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft7Validator
from pydantic import BaseModel, ConfigDict

import test_cloudrun as testset
from kafka_access import access_check_job, run_access_check_job, skipped_checks
from stack import CommandError, StackError
from targets import TargetSettings

SCHEMA_FILE = Path(__file__).parents[1] / "deploy/schemas/kubernetes-json-schema/source/v1.19.0/_definitions.json"
IMAGE = "registry.example/hr@sha256:abc"
JOB = "job.batch/kafka-access-check-x1"
LOG = "PASS subscriber_cannot_publish\nFAIL foreign_group_is_denied: x\n"
POD_SECURITY = {"runAsNonRoot": True, "runAsUser": 65532, "seccompProfile": {"type": "RuntimeDefault"}}
DEPLOYMENT = {
    "spec": {
        "template": {
            "spec": {
                "serviceAccountName": "dagster",
                "securityContext": POD_SECURITY,
                "imagePullSecrets": [{"name": "registry"}],
                "containers": [
                    {
                        "name": "dagster-user-deployments",
                        "image": IMAGE,
                        "imagePullPolicy": "IfNotPresent",
                        "env": [{"name": "OTHER", "valueFrom": {"secretKeyRef": {"name": "srdp-dagster", "key": "k"}}}],
                        "envFrom": [{"secretRef": {"name": "srdp-lakekeeper-writer"}}],
                    }
                ],
            }
        }
    }
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="allow")


class _Env(_Strict):
    name: str
    value: str | None = None
    valueFrom: dict[str, dict[str, str | bool]] | None = None  # noqa: N815


class _Mount(_Strict):
    name: str
    mountPath: str  # noqa: N815


class _Container(_Strict):
    image: str
    imagePullPolicy: str  # noqa: N815
    command: list[str]
    env: list[_Env]
    volumeMounts: list[_Mount]  # noqa: N815
    securityContext: dict[str, object]  # noqa: N815


class _Volume(_Strict):
    name: str
    secret: dict[str, object]


class _Pod(_Strict):
    containers: list[_Container]
    volumes: list[_Volume]
    securityContext: dict[str, object]  # noqa: N815
    imagePullSecrets: list[dict[str, str]]  # noqa: N815
    restartPolicy: str  # noqa: N815
    automountServiceAccountToken: bool  # noqa: N815


class _Template(_Strict):
    spec: _Pod


class _Spec(_Strict):
    backoffLimit: int  # noqa: N815
    activeDeadlineSeconds: int  # noqa: N815
    ttlSecondsAfterFinished: int  # noqa: N815
    template: _Template


class _Job(_Strict):
    metadata: dict[str, str]
    spec: _Spec


class FakeKubectl:
    """Runner that records each argv and answers like a cluster."""

    def __init__(self, conditions: Sequence[tuple[str, str]] = (), failing: Sequence[str] = ()) -> None:
        """Store the Job conditions to report and the verbs that fail."""
        self.conditions = conditions
        self.failing = failing
        self.calls: list[list[str]] = []
        self.created = b""

    def __call__(self, argv: Sequence[str], stdin: bytes | None) -> bytes:
        """Record the call and return the output of its verb."""
        self.calls.append(list(argv))
        verb, target = argv[2], argv[3]
        if verb in self.failing or f"{verb} {target}" in self.failing:
            raise CommandError(argv, 1, "kubectl")
        if verb == "create":
            self.created = stdin or b""
            return f"{JOB}\n".encode()
        if verb == "logs":
            return LOG.encode()
        if verb == "get" and target == JOB:
            conditions = [{"type": kind, "status": status} for kind, status in self.conditions]
            return json.dumps({"status": {"conditions": conditions}}).encode()
        if verb == "get" and target.startswith("deploy/"):
            return json.dumps(DEPLOYMENT).encode()
        return b""

    def verbs(self) -> list[str]:
        """Return the kubectl verb of each call."""
        return [call[2] for call in self.calls]


class FakeClock:
    """Clock that moves only when a caller sleeps."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0

    def sleep(self, seconds: float) -> None:
        """Move the time forward."""
        self.now += seconds

    def monotonic(self) -> float:
        """Return the fake time."""
        return self.now


def _job() -> _Job:
    return _Job.model_validate(access_check_job(DEPLOYMENT))


def _deleted(kubectl: FakeKubectl) -> bool:
    return ["-n", "srdp", "delete", JOB, "--wait=false"] in kubectl.calls


def test_job_uses_the_hr_image() -> None:
    """Image, pull settings and pod security come from the HR code Deployment."""
    pod = _job().spec.template.spec
    container = pod.containers[0]
    assert (container.image, container.imagePullPolicy) == (IMAGE, "IfNotPresent")
    assert pod.imagePullSecrets == [{"name": "registry"}]
    assert pod.securityContext == POD_SECURITY


def test_job_is_short_lived() -> None:
    """The Job runs once, has a deadline and is cleaned up."""
    job = _job()
    assert job.metadata == {"generateName": "kafka-access-check-"}
    assert job.spec.backoffLimit == 0
    assert job.spec.activeDeadlineSeconds == 180
    assert job.spec.ttlSecondsAfterFinished == 600
    assert job.spec.template.spec.restartPolicy == "Never"


def test_job_has_only_the_subscriber_secret() -> None:
    """No other Secret, service account or env of the Deployment reaches the Job."""
    pod = _job().spec.template.spec
    env = pod.containers[0].env
    volume_secrets = {volume.secret["secretName"] for volume in pod.volumes}
    refs = [item.valueFrom for item in env if item.valueFrom]
    env_secrets = {ref["secretKeyRef"]["name"] for ref in refs if "secretKeyRef" in ref}
    assert volume_secrets | env_secrets == {"kafka-subscriber"}
    assert pod.automountServiceAccountToken is False
    text = json.dumps(access_check_job(DEPLOYMENT))
    assert "serviceAccountName" not in text
    assert "envFrom" not in text
    assert all(item.name.startswith("GOLD_EVENTS_") for item in env)


def test_job_container_is_locked_down() -> None:
    """The container cannot escalate, write its root or keep a capability."""
    pod = _job().spec.template.spec
    assert pod.containers[0].securityContext == {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }
    assert pod.securityContext["runAsNonRoot"] is True


def test_job_sets_non_root_itself() -> None:
    """A Deployment without runAsNonRoot still gives a non-root pod."""
    deployment = {"spec": {"template": {"spec": {"containers": DEPLOYMENT["spec"]["template"]["spec"]["containers"]}}}}
    job = access_check_job(deployment)
    assert '"securityContext": {"runAsNonRoot": true}' in json.dumps(job)
    assert "imagePullSecrets" not in json.dumps(job)


def test_job_env_builds_ssl_settings() -> None:
    """The check runs with mTLS settings from the Secret."""
    container = _job().spec.template.spec.containers[0]
    assert container.command == ["python", "-m", "srdp.events.access_check"]
    values = {item.name: item.value for item in container.env if item.value}
    assert values == {
        "GOLD_EVENTS_SECURITY_PROTOCOL": "SSL",
        "GOLD_EVENTS_SSL_CA_LOCATION": "/etc/kafka/subscriber/ca.crt",
        "GOLD_EVENTS_SSL_CERTIFICATE_LOCATION": "/etc/kafka/subscriber/client.crt",
        "GOLD_EVENTS_SSL_KEY_LOCATION": "/etc/kafka/subscriber/client.key",
    }
    refs = {item.name: item.valueFrom for item in container.env if item.valueFrom}
    assert refs == {
        "GOLD_EVENTS_BOOTSTRAP_SERVERS": {"secretKeyRef": {"name": "kafka-subscriber", "key": "bootstrap"}},
        "GOLD_EVENTS_SKIP_FOREIGN_GROUP_CHECK": {
            "configMapKeyRef": {"name": "kafka-access-check", "key": "skip-foreign-group-check", "optional": True}
        },
    }
    assert [mount.mountPath for mount in container.volumeMounts] == ["/etc/kafka/subscriber"]


def test_job_matches_the_kubernetes_schema() -> None:
    """The Job has no unknown or wrong field for the Kubernetes API."""
    schema = json.loads(SCHEMA_FILE.read_text())
    for definition in schema["definitions"].values():
        if "properties" in definition:
            definition["additionalProperties"] = False
    validator = Draft7Validator({**schema, "$ref": "#/definitions/io.k8s.api.batch.v1.Job"})
    job = access_check_job(DEPLOYMENT)
    assert list(validator.iter_errors(job)) == []
    text = json.dumps(job).replace("automountServiceAccountToken", "automountServiceAcountToken")
    assert list(validator.iter_errors(json.loads(text)))


def test_complete_job_returns_the_log() -> None:
    """A complete Job gives its log and is deleted."""
    kubectl = FakeKubectl([("Complete", "True")])
    assert run_access_check_job(kubectl, "srdp", FakeClock()) == LOG
    assert kubectl.verbs() == ["get", "get", "create", "get", "logs", "delete"]
    assert _deleted(kubectl)
    assert json.loads(kubectl.created) == access_check_job(DEPLOYMENT)


def test_failed_job_shows_the_log() -> None:
    """A failed Job raises with its log and is deleted."""
    kubectl = FakeKubectl([("Failed", "True")])
    with pytest.raises(StackError, match="FAIL foreign_group_is_denied: x"):
        run_access_check_job(kubectl, "srdp", FakeClock())
    assert _deleted(kubectl)


@pytest.mark.parametrize("failing", [(), ("logs",), ("logs", "delete")])
def test_stuck_job_ends_at_the_limit(failing: tuple[str, ...]) -> None:
    """A Job without a true condition ends after 240 s, also when cleanup calls fail."""
    kubectl = FakeKubectl([("Complete", "False")], failing)
    clock = FakeClock()
    with pytest.raises(StackError, match="did not finish within 240 s"):
        run_access_check_job(kubectl, "srdp", clock)
    assert clock.now == 240
    assert _deleted(kubectl)


def test_deadline_shows_the_cause() -> None:
    """A Job that hit its deadline names the condition, also without a log."""
    message = "Job was active longer than specified deadline"

    class Expired(FakeKubectl):
        def __call__(self, argv: Sequence[str], stdin: bytes | None) -> bytes:
            out = super().__call__(argv, stdin)
            if argv[2:4] != ["get", JOB]:
                return out
            condition = {"type": "Failed", "status": "True", "reason": "DeadlineExceeded", "message": message}
            return json.dumps({"status": {"conditions": [condition]}}).encode()

    kubectl = Expired(failing=("logs",))
    with pytest.raises(StackError, match=f"DeadlineExceeded: {message}"):
        run_access_check_job(kubectl, "srdp", FakeClock())
    assert _deleted(kubectl)


def test_broken_status_still_deletes_job() -> None:
    """A status that cannot be parsed leaves no Job behind."""

    class Broken(FakeKubectl):
        def __call__(self, argv: Sequence[str], stdin: bytes | None) -> bytes:
            out = super().__call__(argv, stdin)
            return b"not json" if argv[2:4] == ["get", JOB] else out

    kubectl = Broken()
    with pytest.raises(ValueError, match="Invalid JSON"):
        run_access_check_job(kubectl, "srdp", FakeClock())
    assert _deleted(kubectl)


def test_failed_delete_keeps_the_result() -> None:
    """A delete that fails after a complete Job still returns the log."""
    kubectl = FakeKubectl([("Complete", "True")], ("delete",))
    assert run_access_check_job(kubectl, "srdp", FakeClock()) == LOG


def test_missing_secret_stops_before_the_job() -> None:
    """Without the Secret no Job is created."""
    kubectl = FakeKubectl(failing=("get secret",))
    with pytest.raises(StackError, match=r"kafka-subscriber.*-integration-up.*padd-kafka-up"):
        run_access_check_job(kubectl, "srdp", FakeClock())
    assert "create" not in kubectl.verbs()


def test_access_rules_run_on_kubernetes(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The test set runs the Job on kubernetes and does not skip."""
    namespaces: list[str] = []

    def fake_job(kubectl: object, namespace: str, clock: object) -> str:
        namespaces.append(namespace)
        return ""

    monkeypatch.setattr(testset, "run_access_check_job", fake_job)
    try:
        testset.test_kafka_access_rules(FakeKubectl(), TargetSettings(target="kubernetes"), FakeClock(), capsys)
    except pytest.skip.Exception as err:
        pytest.fail(f"skipped: {err}")
    assert namespaces == ["srdp"]


def test_skipped_checks_reads_the_skip_lines() -> None:
    """Only the lines that start with SKIP count."""
    log = "PASS a\nSKIP foreign_group_is_denied: reason\nFAIL b: SKIPPED\n"
    assert skipped_checks(log) == ["SKIP foreign_group_is_denied: reason"]


def test_access_rules_show_a_skipped_check(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The test set prints a skipped check of the Job on stderr."""
    line = "SKIP foreign_group_is_denied: reason"
    monkeypatch.setattr(testset, "run_access_check_job", lambda *_args: f"PASS a\n{line}\n")
    capture = SimpleNamespace(disabled=nullcontext)
    testset.test_kafka_access_rules(FakeKubectl(), TargetSettings(target="kubernetes"), FakeClock(), capture)
    assert f"\nNOT RUN: {line}\n" in capsys.readouterr().err
