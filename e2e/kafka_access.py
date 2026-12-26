"""Run the Kafka access check on Kubernetes in a short-lived Job."""

import json
import logging
from collections.abc import Mapping

from pydantic import BaseModel, Field, JsonValue

from stack import DAGSTER_CONTAINER, Clock, Runner, StackError
from targets import KUBERNETES_WORKLOADS

SECRET_NAME = "kafka-subscriber"  # noqa: S105
SECRET_MOUNT = "/etc/kafka/subscriber"  # noqa: S105
CODE_CONTAINER = "dagster-user-deployments"
CONFIG_MAP_NAME = "kafka-access-check"
SKIP_PREFIX = "SKIP "
NAME_PREFIX = "kafka-access-check-"
DEADLINE_SECONDS = 180
TTL_SECONDS = 600
WAIT_SECONDS = 240
POLL_SECONDS = 3
CHECK_COMMAND = ("python", "-m", "srdp.events.access_check")
CERT_FILES = {
    "GOLD_EVENTS_SSL_CA_LOCATION": "ca.crt",
    "GOLD_EVENTS_SSL_CERTIFICATE_LOCATION": "client.crt",
    "GOLD_EVENTS_SSL_KEY_LOCATION": "client.key",
}

logger = logging.getLogger(__name__)


class _Container(BaseModel):
    name: str
    image: str
    imagePullPolicy: str = "IfNotPresent"  # noqa: N815


class _PodSpec(BaseModel):
    containers: list[_Container]
    imagePullSecrets: list[dict[str, str]] = []  # noqa: N815
    securityContext: dict[str, JsonValue] = {}  # noqa: N815


class _PodTemplate(BaseModel):
    spec: _PodSpec


class _DeploymentSpec(BaseModel):
    template: _PodTemplate


class _Deployment(BaseModel):
    spec: _DeploymentSpec


class _Condition(BaseModel):
    type: str
    status: str
    reason: str = ""
    message: str = ""


class _JobStatus(BaseModel):
    conditions: list[_Condition] = []


class _JobState(BaseModel):
    status: _JobStatus = Field(default_factory=_JobStatus)


def access_check_job(deployment: Mapping[str, object]) -> dict[str, object]:
    """Build the Job that runs the access check with the certificate of `subscriber`.

    Args:
        deployment: The Deployment of the HR code location, as the API returns it.

    Returns:
        The Job manifest.

    Raises:
        StackError: The Deployment has no code container.
        ValueError: The Deployment does not have the expected shape.
    """
    pod = _Deployment.model_validate(deployment).spec.template.spec
    code = next((container for container in pod.containers if container.name == CODE_CONTAINER), None)
    if code is None:
        msg = f"the Deployment has no container {CODE_CONTAINER}"
        raise StackError(msg)
    bootstrap = {
        "name": "GOLD_EVENTS_BOOTSTRAP_SERVERS",
        "valueFrom": {"secretKeyRef": {"name": SECRET_NAME, "key": "bootstrap"}},
    }
    skip_group_check = {
        "name": "GOLD_EVENTS_SKIP_FOREIGN_GROUP_CHECK",
        "valueFrom": {
            "configMapKeyRef": {"name": CONFIG_MAP_NAME, "key": "skip-foreign-group-check", "optional": True}
        },
    }
    paths = [{"name": name, "value": f"{SECRET_MOUNT}/{file}"} for name, file in CERT_FILES.items()]
    container = {
        "name": "access-check",
        "image": code.image,
        "imagePullPolicy": code.imagePullPolicy,
        "command": list(CHECK_COMMAND),
        "env": [bootstrap, {"name": "GOLD_EVENTS_SECURITY_PROTOCOL", "value": "SSL"}, *paths, skip_group_check],
        "securityContext": {
            "allowPrivilegeEscalation": False,
            "readOnlyRootFilesystem": True,
            "capabilities": {"drop": ["ALL"]},
        },
        "volumeMounts": [{"name": SECRET_NAME, "mountPath": SECRET_MOUNT, "readOnly": True}],
    }
    pod_spec: dict[str, object] = {
        "restartPolicy": "Never",
        "automountServiceAccountToken": False,
        "securityContext": {**pod.securityContext, "runAsNonRoot": True},
        "containers": [container],
        "volumes": [
            {
                "name": SECRET_NAME,
                "secret": {
                    "secretName": SECRET_NAME,
                    "items": [{"key": file, "path": file} for file in CERT_FILES.values()],
                },
            }
        ],
    }
    if pod.imagePullSecrets:
        pod_spec["imagePullSecrets"] = pod.imagePullSecrets
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"generateName": NAME_PREFIX},
        "spec": {
            "backoffLimit": 0,
            "activeDeadlineSeconds": DEADLINE_SECONDS,
            "ttlSecondsAfterFinished": TTL_SECONDS,
            "template": {"spec": pod_spec},
        },
    }


def skipped_checks(log: str) -> list[str]:
    """Return the lines of the Job log that report a skipped check.

    Args:
        log: The log of the access check Job.

    Returns:
        The lines that start with `SKIP `.
    """
    return [line for line in log.splitlines() if line.startswith(SKIP_PREFIX)]


def _log_or_reason(kubectl: Runner, namespace: str, job: str) -> str:
    """Return the log of the Job, or why it cannot be read."""
    try:
        return kubectl(["-n", namespace, "logs", job], None).decode(errors="replace")
    except StackError as err:
        return f"log not available: {err}"


def _await_job(kubectl: Runner, namespace: str, job: str, clock: Clock) -> str:
    """Wait for the Job to end and return its log."""
    deadline = clock.monotonic() + WAIT_SECONDS
    while True:
        out = kubectl(["-n", namespace, "get", job, "-o", "json"], None)
        conditions = _JobState.model_validate_json(out).status.conditions
        ended = {condition.type: condition for condition in conditions if condition.status == "True"}
        if "Complete" in ended:
            return kubectl(["-n", namespace, "logs", job], None).decode(errors="replace")
        if failed := ended.get("Failed"):
            log = _log_or_reason(kubectl, namespace, job)
            msg = f"the Kafka access check failed ({failed.reason}: {failed.message}):\n{log}"
            raise StackError(msg)
        if clock.monotonic() >= deadline:
            log = _log_or_reason(kubectl, namespace, job)
            msg = f"the Kafka access check did not finish within {WAIT_SECONDS} s:\n{log}"
            raise StackError(msg)
        clock.sleep(POLL_SECONDS)


def run_access_check_job(kubectl: Runner, namespace: str, clock: Clock) -> str:
    """Run the access check in a Job, wait for it and delete it.

    Args:
        kubectl: Runner that calls `kubectl`.
        namespace: Namespace of the release and of the Secret.
        clock: Clock that waits between the polls.

    Returns:
        The log of the Job.

    Raises:
        StackError: The Secret cannot be read, a `kubectl` call failed, or the check failed or did not finish.
        ValueError: `kubectl` returned an object of an unexpected shape.
    """
    try:
        kubectl(["-n", namespace, "get", "secret", SECRET_NAME, "-o", "name"], None)
    except StackError as err:
        msg = (
            f"cannot read Secret {SECRET_NAME} in namespace {namespace}, "
            f"run the recipe `<cloud>-integration-up`, or `padd-kafka-up` on OVHcloud: {err}"
        )
        raise StackError(msg) from err
    workload = KUBERNETES_WORKLOADS[DAGSTER_CONTAINER]
    deployment = json.loads(kubectl(["-n", namespace, "get", workload, "-o", "json"], None))
    manifest = json.dumps(access_check_job(deployment)).encode()
    job = kubectl(["-n", namespace, "create", "-f", "-", "-o", "name"], manifest).decode().strip()
    try:
        return _await_job(kubectl, namespace, job, clock)
    finally:
        try:
            kubectl(["-n", namespace, "delete", job, "--wait=false"], None)
        except StackError as err:
            logger.warning("cannot delete %s, its TTL removes it: %s", job, err)
