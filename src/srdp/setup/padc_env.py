"""Bring the cluster of one pad C environment in sync after an apply, or drain it before a destroy.

``sync`` waits for Flux, lets External Secrets read Secret Manager again and reconciles each HelmRelease.
``drain`` removes the HelmReleases, and waits until the load balancers, the DNS records and the volumes are gone.
It also removes the HelmCharts and HelmRepositories, so none stays behind with a finalizer.
Both commands can run again after a failure.

Run through ``just padc-up <env>`` and ``just padc-down <env>``.
"""

import json
import logging
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from http.client import HTTPResponse
from pathlib import Path
from typing import Protocol, TypedDict

from srdp.setup.okms_secrets import REQUEST_TIMEOUT_SECONDS, fetch_token, read_dns_key

logger = logging.getLogger(__name__)

KUSTOMIZATION = "kustomizations.kustomize.toolkit.fluxcd.io"
HELM_RELEASE = "helmreleases.helm.toolkit.fluxcd.io"
HELM_CHART = "helmcharts.source.toolkit.fluxcd.io"
HELM_REPOSITORY = "helmrepositories.source.toolkit.fluxcd.io"
EXTERNAL_SECRET = "externalsecrets.external-secrets.io"  # noqa: S105
SERVICE = "services"
VOLUME = "persistentvolumes"
VOLUME_CLAIM = "persistentvolumeclaims"

# The Kustomizations of a leaf, in the order in which they depend on each other.
KUSTOMIZATIONS = ("infra", "apps")
APP_RELEASES = ("openmetadata", "openmetadata-search", "srdp", "srdp-traefik-private")
DNS_RELEASES = ("external-dns-ingress", "external-dns-traefik")
# An ExternalSecret carries this label when a recipe makes its path after ``sync``. The value is the name of the recipe.
MADE_BY_LABEL = "srdp-made-by"

DNS_API = "https://eu.api.ovh.com/v1/domain/zone"
EXTERNAL_DNS_MARK = "heritage=external-dns"
WAIT_ATTEMPTS = 90
WAIT_INTERVAL_SECONDS = 10
WAIT_TIMEOUT = f"{WAIT_ATTEMPTS * WAIT_INTERVAL_SECONDS}s"


class _Metadata(TypedDict, total=False):
    namespace: str
    name: str
    labels: dict[str, str]


class _Spec(TypedDict, total=False):
    type: str


class _Condition(TypedDict, total=False):
    type: str
    status: str
    message: str


class _Status(TypedDict, total=False):
    conditions: list[_Condition]
    lastHandledReconcileAt: str
    syncedResourceVersion: str


class _Item(TypedDict, total=False):
    metadata: _Metadata
    spec: _Spec
    status: _Status


class _Record(TypedDict):
    subDomain: str
    target: str


@dataclass(frozen=True)
class Resource:
    """The parts of a Kubernetes object that the two commands read."""

    namespace: str
    name: str
    service_type: str
    ready: bool
    message: str
    handled_request: str
    synced_version: str
    made_by: str

    @property
    def label(self) -> str:
        """Return the namespace and the name, or only the name of a cluster-wide object."""
        return f"{self.namespace}/{self.name}" if self.namespace else self.name


def parse_resource(item: _Item) -> Resource:
    """Read one object from the JSON output of kubectl."""
    metadata, status = item["metadata"], item.get("status", {})
    ready = next((c for c in status.get("conditions", []) if c.get("type") == "Ready"), _Condition())
    return Resource(
        namespace=metadata.get("namespace", ""),
        name=metadata["name"],
        service_type=item.get("spec", {}).get("type", ""),
        ready=ready.get("status") == "True",
        message=ready.get("message", "no status yet"),
        handled_request=status.get("lastHandledReconcileAt", ""),
        synced_version=status.get("syncedResourceVersion", ""),
        made_by=metadata.get("labels", {}).get(MADE_BY_LABEL, ""),
    )


class Cluster:
    """The kubectl calls of the two commands, on the cluster of the current kubeconfig."""

    def __init__(self, kubectl: Callable[..., str]) -> None:
        """Store the function that runs kubectl and returns its output."""
        self._kubectl = kubectl

    def list(self, kind: str) -> tuple[Resource, ...]:
        """Return every object of a kind in all namespaces."""
        output = json.loads(self._kubectl("get", kind, "--all-namespaces", "--output", "json"))
        return tuple(parse_resource(item) for item in output["items"])

    def suspend(self, kind: str, resource: Resource, *, suspended: bool) -> None:
        """Suspend or resume a Flux object."""
        patch = json.dumps({"spec": {"suspend": suspended}})
        self._on(resource, "patch", kind, "--type", "merge", "--patch", patch)

    def annotate(self, kind: str, resource: Resource, values: dict[str, str]) -> None:
        """Set annotations on an object."""
        self._on(resource, "annotate", kind, "--overwrite", *(f"{key}={value}" for key, value in values.items()))

    def delete(self, kind: str, resource: Resource) -> None:
        """Delete an object and wait until its finalizers are done."""
        self._on(resource, "delete", kind, "--timeout", WAIT_TIMEOUT)

    def delete_all(self, kind: str) -> None:
        """Delete every object of a kind in all namespaces and wait until they are gone."""
        self._kubectl("delete", kind, "--all", "--all-namespaces", "--timeout", WAIT_TIMEOUT)

    def wait_for_deployment(self, namespace: str, name: str) -> None:
        """Wait until the rollout of a Deployment is complete."""
        self._kubectl("rollout", "status", f"deployment/{name}", "--namespace", namespace, "--timeout", WAIT_TIMEOUT)

    def _on(self, resource: Resource, verb: str, kind: str, *args: str) -> None:
        self._kubectl(verb, kind, resource.name, "--namespace", resource.namespace, *args)


@dataclass(frozen=True)
class Waiter:
    """The limit of each wait step."""

    attempts: int = WAIT_ATTEMPTS
    interval_seconds: float = WAIT_INTERVAL_SECONDS
    sleep: Callable[[float], None] = time.sleep

    def until_empty(self, what: str, pending: Callable[[], list[str]]) -> None:
        """Call ``pending`` until it returns nothing.

        Args:
            what: The thing to wait for, for the log and the error.
            pending: Returns the items that are not done yet.

        Raises:
            TimeoutError: If items remain after the last attempt. The message names them.
        """
        logger.info("waiting for %s", what)
        left: list[str] = []
        for attempt in range(self.attempts):
            if attempt:
                self.sleep(self.interval_seconds)
            left = pending()
            if not left:
                return
        msg = f"timeout while waiting for {what}: {', '.join(left)}"
        raise TimeoutError(msg)


class Zone(Protocol):
    """A DNS zone of one environment."""

    def owned_records(self) -> list[str]:
        """Return the names of the records that external-dns owns."""
        ...


class DnsZone:
    """The records of one zone in the OVHcloud DNS API."""

    def __init__(self, name: str, token: str, urlopen: Callable[..., HTTPResponse] = urllib.request.urlopen) -> None:
        """Store the zone name, the bearer token and the opener."""
        self._base = f"{DNS_API}/{name}/record"
        self._token = token
        self._urlopen = urlopen

    def owned_records(self) -> list[str]:
        """Return the names of the TXT records with which external-dns marks its records.

        Raises:
            urllib.error.HTTPError: If the zone does not answer to the key.
        """
        ids: list[int] = json.loads(self._get(f"{self._base}?fieldType=TXT"))
        records = (self._record(record_id) for record_id in ids)
        return [r["subDomain"] for r in records if r is not None and EXTERNAL_DNS_MARK in r["target"]]

    def _record(self, record_id: int) -> _Record | None:
        """Return a record, or None when it went away after the list call."""
        try:
            return json.loads(self._get(f"{self._base}/{record_id}"))
        except urllib.error.HTTPError as err:
            if err.code == HTTPStatus.NOT_FOUND:
                return None
            raise

    def _get(self, url: str) -> bytes:
        request = urllib.request.Request(  # noqa: S310  # fixed https URL
            url, headers={"Authorization": f"Bearer {self._token}"}
        )
        with self._urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return response.read()


def _named(resources: tuple[Resource, ...], names: tuple[str, ...]) -> list[Resource]:
    """Return the resources with one of the names, in the order of the names."""
    return [r for name in names for r in resources if r.name == name]


def _reconcile(cluster: Cluster, waiter: Waiter, kind: str, targets: list[Resource], token: str) -> None:
    """Ask Flux to reconcile the targets, and wait until each one handled this request and is Ready."""
    values = {"reconcile.fluxcd.io/requestedAt": token, "reconcile.fluxcd.io/resetAt": token}
    for target in targets:
        cluster.annotate(kind, target, values)
    labels = {t.label for t in targets}

    def pending() -> list[str]:
        found = [r for r in cluster.list(kind) if r.label in labels]
        return [f"{r.label}: {r.message}" for r in found if not r.ready or r.handled_request != token]

    waiter.until_empty(f"{kind.split('.', maxsplit=1)[0]} {', '.join(sorted(labels))}", pending)


def _refresh_secrets(cluster: Cluster, waiter: Waiter, token: str) -> None:
    """Let External Secrets read every path again, and wait for each Secret without ``MADE_BY_LABEL``.

    A Secret with that label that is not Ready gives a warning with its name and its recipe.
    """
    secrets = cluster.list(EXTERNAL_SECRET)
    before = {s.label: s.synced_version for s in secrets if not s.made_by}
    for secret in secrets:
        cluster.annotate(EXTERNAL_SECRET, secret, {"force-sync": token})

    def pending() -> list[str]:
        found = [r for r in cluster.list(EXTERNAL_SECRET) if r.label in before]
        return [f"{r.label}: {r.message}" for r in found if not r.ready or r.synced_version == before[r.label]]

    waiter.until_empty("a new read of every ExternalSecret that no later recipe makes", pending)
    for secret in cluster.list(EXTERNAL_SECRET):
        if secret.made_by and not secret.ready:
            logger.warning("not ready, just %s makes it later: %s: %s", secret.made_by, secret.label, secret.message)


def sync(cluster: Cluster, waiter: Waiter, token: str) -> None:
    """Resume and reconcile Flux, refresh the secrets, then resume and reconcile the HelmReleases.

    The sync resumes each Kustomization and each HelmRelease, because a drain leaves them suspended.

    Args:
        cluster: The cluster of the environment.
        waiter: The limit of each wait step.
        token: A value that is new for each run, to tell this request from an older one.

    Raises:
        TimeoutError: If a step does not finish. The message names the objects and their status.
    """
    for kustomization in _named(cluster.list(KUSTOMIZATION), KUSTOMIZATIONS):
        cluster.suspend(KUSTOMIZATION, kustomization, suspended=False)
        _reconcile(cluster, waiter, KUSTOMIZATION, [kustomization], token)
    _refresh_secrets(cluster, waiter, token)
    # A drain leaves each remaining HelmRelease suspended, and a suspended release never handles the token.
    for release in cluster.list(HELM_RELEASE):
        cluster.suspend(HELM_RELEASE, release, suspended=False)
    # A rebuilt environment can hold a release that read the values of the old Postgres.
    _reconcile(cluster, waiter, HELM_RELEASE, list(cluster.list(HELM_RELEASE)), token)
    logger.info("waiting for deployment srdp/srdp-zitadel")
    cluster.wait_for_deployment("srdp", "srdp-zitadel")


def _delete_releases(cluster: Cluster, names: tuple[str, ...]) -> None:
    """Delete the HelmReleases that exist, each after its helm uninstall."""
    for release in _named(cluster.list(HELM_RELEASE), names):
        # helm-controller deletes a suspended HelmRelease without a helm uninstall.
        cluster.suspend(HELM_RELEASE, release, suspended=False)
        logger.info("deleting HelmRelease %s", release.label)
        cluster.delete(HELM_RELEASE, release)


def drain(cluster: Cluster, open_zone: Callable[[], Zone], waiter: Waiter) -> None:
    """Remove everything from the cluster that keeps a paid or public resource outside it.

    The drain leaves no HelmChart or HelmRepository with a finalizer behind.

    Args:
        cluster: The cluster of the environment.
        open_zone: Opens the DNS zone with a new token, because the first token can expire during the drain.
        waiter: The limit of each wait step.

    Raises:
        TimeoutError: If a load balancer, a DNS record, a volume or a Flux source remains. The message names it.
        urllib.error.HTTPError: If the DNS key does not work. Before the first change this stops the drain.
    """
    open_zone().owned_records()
    for kustomization in reversed(_named(cluster.list(KUSTOMIZATION), KUSTOMIZATIONS)):
        cluster.suspend(KUSTOMIZATION, kustomization, suspended=True)
    _delete_releases(cluster, APP_RELEASES)
    waiter.until_empty(
        "the load balancers to go", lambda: [r.label for r in cluster.list(SERVICE) if r.service_type == "LoadBalancer"]
    )
    waiter.until_empty("external-dns to remove its records", open_zone().owned_records)
    _delete_releases(cluster, DNS_RELEASES)
    cluster.delete_all(VOLUME_CLAIM)
    waiter.until_empty("the volumes to go", lambda: [r.label for r in cluster.list(VOLUME)])
    # A HelmRelease that remains must not delete its chart again, so it is suspended before the sources go.
    for release in cluster.list(HELM_RELEASE):
        cluster.suspend(HELM_RELEASE, release, suspended=True)
    cluster.delete_all(HELM_CHART)
    cluster.delete_all(HELM_REPOSITORY)
    waiter.until_empty(
        "the Flux sources to go",
        lambda: [r.label for kind in (HELM_CHART, HELM_REPOSITORY) for r in cluster.list(kind)],
    )


def run_kubectl(*args: str) -> str:
    """Run kubectl and return its output.

    Raises:
        FileNotFoundError: If kubectl is not on PATH.
        RuntimeError: If kubectl fails. The message holds its error output.
    """
    kubectl = shutil.which("kubectl")
    if kubectl is None:
        msg = "kubectl is not on PATH"
        raise FileNotFoundError(msg)
    done = subprocess.run([kubectl, *args], capture_output=True, text=True, check=False)  # noqa: S603
    if done.returncode != 0:
        msg = f"kubectl {' '.join(args[:3])} failed: {done.stderr.strip()}"
        raise RuntimeError(msg)
    return done.stdout


def main(argv: list[str]) -> None:
    """Run ``sync``, or ``drain <env> <zone> <dns_file>``, on the cluster in ``KUBECONFIG``."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    cluster = Cluster(run_kubectl)
    match argv:
        case ["sync"]:
            sync(cluster, Waiter(), str(time.time_ns()))
        case ["drain", env, zone, dns_file]:
            key = read_dns_key(Path(dns_file), env)
            drain(cluster, lambda: DnsZone(zone, fetch_token(key["client-id"], key["client-secret"])), Waiter())
        case _:
            msg = "usage: padc_env sync | drain <env> <zone> <dns_file>"
            raise SystemExit(msg)


if __name__ == "__main__":
    main(sys.argv[1:])
