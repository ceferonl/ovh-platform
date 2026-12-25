# SPDX-License-Identifier: MPL-2.0
"""Find out which pods and Jobs of the platform fail, and which of them use the Secrets of Zitadel."""

import logging
from collections.abc import Callable, Sequence

from pydantic import BaseModel, ConfigDict, JsonValue
from rt_cluster import NAMESPACE, Context, kubectl
from rt_findings import LINE_LENGTH
from rt_report import Finding
from rt_secrets import ZITADEL_SECRETS
from rt_shell import ShellError

logger = logging.getLogger(__name__)

LOG_LINES = 20
EVENTS = 3
WORKLOADS = "deployment,statefulset,job,cronjob"
# Recipes on the host that read a Secret of Zitadel from the cluster.
HOST_READERS = {"iam-admin-pat": "prod-demo-accounts en `local_secrets.py oidc-kind` op de host"}


class _Part(BaseModel):
    """Part of an answer of kubectl; unknown keys are ignored."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)


class _Owner(_Part):
    kind: str
    name: str


class _Metadata(_Part):
    name: str
    ownerReferences: tuple[_Owner, ...] = ()  # noqa: N815


class _Condition(_Part):
    type: str
    status: str = ""
    reason: str = ""
    message: str = ""


class _Waiting(_Part):
    reason: str = ""
    message: str = ""


class _Terminated(_Part):
    exitCode: int = 0  # noqa: N815
    reason: str = ""
    message: str = ""


class _State(_Part):
    waiting: _Waiting | None = None
    running: dict[str, JsonValue] | None = None
    terminated: _Terminated | None = None


class _Container(_Part):
    name: str
    ready: bool = False
    state: _State = _State()
    lastState: _State = _State()  # noqa: N815


class _Status(_Part):
    phase: str = ""
    reason: str = ""
    message: str = ""
    conditions: tuple[_Condition, ...] = ()
    initContainerStatuses: tuple[_Container, ...] = ()  # noqa: N815
    containerStatuses: tuple[_Container, ...] = ()  # noqa: N815


class Item(_Part):
    """One pod or workload."""

    kind: str = "Pod"
    metadata: _Metadata
    spec: dict[str, JsonValue] = {}
    status: _Status = _Status()

    @property
    def active(self) -> bool:
        """Tell whether a pod runs or is going to run."""
        return self.status.phase not in {"Succeeded", "Failed"}

    @property
    def healthy(self) -> bool:
        """Tell whether a pod is ready or ended well."""
        ready = any(item.type == "Ready" and item.status == "True" for item in self.status.conditions)
        return ready or self.status.phase == "Succeeded"


class _Items(_Part):
    items: tuple[Item, ...]


class _Event(_Part):
    reason: str = ""
    message: str = ""


class _Events(_Part):
    items: tuple[_Event, ...]


def read_pods(ctx: Context, run: Callable[..., str] = kubectl) -> tuple[Item, ...]:
    """Return every pod of the platform; a check in a poll passes `kubectl_once`."""
    return _Items.model_validate_json(run(ctx, "get", "pods", "-n", NAMESPACE, "-o", "json")).items


def read_workloads(ctx: Context, run: Callable[..., str] = kubectl) -> tuple[Item, ...]:
    """Return every Deployment, StatefulSet, Job and CronJob; a check in a poll passes `kubectl_once`."""
    return _Items.model_validate_json(run(ctx, "get", WORKLOADS, "-n", NAMESPACE, "-o", "json")).items


def _jobs_with(workloads: Sequence[Item], result: str) -> list[tuple[Item, _Condition]]:
    """Return each Job that ended in a way, with the condition that tells it."""
    return [
        (item, condition)
        for item in workloads
        for condition in item.status.conditions
        if item.kind == "Job" and condition.type == result and condition.status == "True"
    ]


def unhealthy_pods(pods: Sequence[Item], workloads: Sequence[Item]) -> list[Item]:
    """Return the pods that are not healthy, without the failed pods of a Job that completed in a later pod."""
    done = {("Job", job.metadata.name) for job, _ in _jobs_with(workloads, "Complete")}

    def replaced(pod: Item) -> bool:
        owners = {(owner.kind, owner.name) for owner in pod.metadata.ownerReferences}
        return pod.status.phase == "Failed" and bool(owners & done)

    return [pod for pod in pods if not pod.healthy and not replaced(pod)]


def _reads(value: JsonValue, secret: str) -> bool:
    """Tell whether a part of a pod spec mounts a Secret or reads a key of it."""
    if isinstance(value, list):
        return any(_reads(item, secret) for item in value)
    if not isinstance(value, dict):
        return False
    if value.get("secretName") == secret:
        return True
    named = (value.get(key) for key in ("secretKeyRef", "secretRef", "secret"))
    return any(isinstance(item, dict) and item.get("name") == secret for item in named) or any(
        _reads(item, secret) for item in value.values()
    )


def _writes(value: JsonValue, secret: str) -> bool:
    """Tell whether a script in a pod spec creates a Secret."""
    if isinstance(value, str):
        return f"create secret generic {secret} " in value
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return any(_writes(item, secret) for item in items)


def _join(*parts: str) -> str:
    """Return the parts that are not empty, with a space between them."""
    return " ".join(part for part in parts if part)


def _reason(pod: Item) -> list[str]:
    """Return why a pod is not healthy, from its status."""
    status = pod.status
    lines = [_join("fase", status.phase, status.reason, status.message)]
    lines += [
        _join(f"{item.type}:", item.reason, item.message)
        for item in status.conditions
        if item.status == "False" and item.message
    ]
    for item in (*status.initContainerStatuses, *status.containerStatuses):
        waiting = item.state.waiting
        if waiting:
            lines.append(_join(f"container {item.name}:", waiting.reason, waiting.message))
        for ended in (item.state.terminated, item.lastState.terminated):
            if ended and ended.exitCode:
                lines.append(_join(f"container {item.name}: exitcode {ended.exitCode}", ended.reason, ended.message))
    return lines


def _failed_container(pod: Item) -> tuple[str, bool] | None:
    """Return the first container that ran and is not ready, and whether the failed run is its previous one."""
    for item in (*pod.status.initContainerStatuses, *pod.status.containerStatuses):
        ended = item.state.terminated
        if item.ready or (ended and not ended.exitCode):
            continue
        if ended or item.state.running or item.lastState.terminated:
            return item.name, bool(item.state.waiting)
    return None


def _read_events(ctx: Context, pod: str) -> list[str]:
    """Return the last different warnings about a pod."""
    selector = f"involvedObject.name={pod},type=Warning"
    text = kubectl(ctx, "get", "events", "-n", NAMESPACE, "--field-selector", selector, "-o", "json")
    lines = [f"{item.reason}: {item.message}" for item in _Events.model_validate_json(text).items]
    return list(dict.fromkeys(lines))[-EVENTS:]


def _read_log(ctx: Context, pod: Item) -> list[str]:
    """Return the last log lines of the failing container of a pod."""
    found = _failed_container(pod)
    if found is None:
        return []
    container, previous = found
    options = ("-c", container, f"--tail={LOG_LINES}", *(("--previous",) if previous else ()))
    lines = kubectl(ctx, "logs", pod.metadata.name, "-n", NAMESPACE, *options).splitlines()
    return [f"laatste regels van container {container}:", *lines[-LOG_LINES:]]


def pod_problems(ctx: Context, workloads: Sequence[Item]) -> list[Finding]:
    """Return a finding for each pod that is not healthy, with its reason, its warnings and the end of its log."""
    found: list[Finding] = []
    for pod in unhealthy_pods(read_pods(ctx), workloads):
        lines = _reason(pod)
        for read in (lambda item: _read_events(ctx, item.metadata.name), lambda item: _read_log(ctx, item)):
            try:
                lines += read(pod)
            except ShellError as err:
                logger.warning("Cannot read more about pod %s: %s", pod.metadata.name, err)
        # Masked before the cut, because a part of a value is not recognised.
        masked = ctx.shell.clean("\n".join(lines)).splitlines()
        detail = "\n".join(line[:LINE_LENGTH] for line in masked)
        found.append(Finding(step=f"Pod {pod.metadata.name}", ok=False, detail=detail))
    return found


def job_problems(workloads: Sequence[Item]) -> list[Finding]:
    """Return a finding for each Job that failed."""
    return [
        Finding(step=f"Job {item.metadata.name}", ok=False, detail=f"{condition.reason}: {condition.message}")
        for item, condition in _jobs_with(workloads, "Failed")
    ]


def secret_presence(ctx: Context) -> list[Finding]:
    """Return for each Secret that Zitadel makes whether it exists."""
    found = kubectl(ctx, "get", "secret", *ZITADEL_SECRETS, "-n", NAMESPACE, "--ignore-not-found", "-o", "name")
    present = {line.removeprefix("secret/") for line in found.split()}
    return [
        Finding(
            step=f"Secret {name}",
            ok=name in present,
            detail="gelezen na de installatie",
            result="aanwezig" if name in present else "afwezig",
        )
        for name in ZITADEL_SECRETS
    ]


def _describe(secret: str, workloads: Sequence[Item], broken: Sequence[Item]) -> str:
    """Return which workloads use a Secret and which pods that need it are not healthy."""

    def names(items: list[Item]) -> str:
        return ", ".join(f"{item.kind}/{item.metadata.name}" for item in items) or "geen pod of Job"

    readers = [item for item in workloads if _reads(item.spec, secret)]
    writers = [item for item in workloads if _writes(item.spec, secret)]
    lines = [
        f"gelezen door: {names(readers)}",
        f"gemaakt door: {names(writers)}",
    ]
    if secret in HOST_READERS:
        lines.append(f"ook gelezen door: {HOST_READERS[secret]}")
    lines += [f"niet gezond: {item.metadata.name}: {'; '.join(_reason(item))}" for item in broken]
    return "\n".join(lines)


def secret_usage(ctx: Context, workloads: Sequence[Item]) -> list[Finding]:
    """Return for each Secret that Zitadel makes what uses it, and which pods that need it are not healthy."""
    unhealthy = unhealthy_pods(read_pods(ctx), workloads)
    found: list[Finding] = []
    for name in ZITADEL_SECRETS:
        broken = [pod for pod in unhealthy if _reads(pod.spec, name)]
        result = f"{len(broken)} ongezonde pods die het nodig hebben"
        detail = _describe(name, workloads, broken)
        found.append(Finding(step=f"Gebruik van Secret {name}", ok=not broken, detail=detail, result=result))
    return found
