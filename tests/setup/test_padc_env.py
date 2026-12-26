"""Tests for the cluster steps of padc-up and padc-down."""

import io
import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from email.message import Message

import pytest

from srdp.setup.padc_env import (
    EXTERNAL_SECRET,
    HELM_CHART,
    HELM_RELEASE,
    HELM_REPOSITORY,
    KUSTOMIZATION,
    MADE_BY_LABEL,
    Cluster,
    DnsZone,
    Waiter,
    drain,
    sync,
)

ZONE = "stage.hhs.example.test"
KIND_NAMES = {
    KUSTOMIZATION: "kustomization",
    HELM_RELEASE: "release",
    EXTERNAL_SECRET: "secret",
    HELM_CHART: "chart",
    HELM_REPOSITORY: "repository",
}


def resource(namespace: str, name: str, **status: str) -> dict:
    """Return a Kubernetes object that is Ready."""
    return {
        "metadata": {"namespace": namespace, "name": name},
        "spec": {},
        "status": {"conditions": [{"type": "Ready", "status": "True", "message": "ok"}], **status},
    }


@dataclass
class FakeKubectl:
    """A cluster in memory that answers kubectl and records every change."""

    objects: dict[str, list[dict]]
    stuck: frozenset[str] = frozenset()
    events: list[str] = field(default_factory=list)

    def __call__(self, *args: str) -> str:
        """Run one kubectl call against the objects."""
        verb, kind = args[0], args[1]
        if verb == "get":
            return json.dumps({"items": self.objects.get(kind, [])})
        if verb == "rollout":
            self.events.append(f"rollout {args[2]}")
            return ""
        if "--all" in args:
            self.events.append(f"delete all {kind}")
            if kind not in self.stuck:
                self.objects[kind] = []
            if "persistentvolumes" not in self.stuck:
                self.objects["persistentvolumes"] = []
            return ""
        name = args[2]
        label = f"{KIND_NAMES[kind]} {name}"
        (item,) = [i for i in self.objects[kind] if i["metadata"]["name"] == name]
        assert args[args.index("--namespace") + 1] == item["metadata"]["namespace"]
        if verb == "patch":
            suspend = json.loads(args[args.index("--patch") + 1])["spec"]["suspend"]
            item["spec"]["suspend"] = suspend
            self.events.append(f"{'suspend' if suspend else 'resume'} {label}")
        elif verb == "annotate":
            self._annotate(item, label, args)
        elif verb == "delete":
            assert not item["spec"].get("suspend"), "a suspended HelmRelease is deleted without helm uninstall"
            self.objects[kind].remove(item)
            self.events.append(f"delete {label}")
            if name == "srdp" and "services" not in self.stuck:
                self.objects["services"] = []
        return ""

    def _annotate(self, item: dict, label: str, args: tuple[str, ...]) -> None:
        values = dict(a.split("=", 1) for a in args if "=" in a and not a.startswith("--"))
        self.events.append(f"refresh {label}")
        if label in self.stuck:
            return
        if "force-sync" in values:
            item["status"]["syncedResourceVersion"] = f"synced-{values['force-sync']}"
        else:
            assert values.get("reconcile.fluxcd.io/requestedAt")
            item["status"]["lastHandledReconcileAt"] = values["reconcile.fluxcd.io/requestedAt"]


def full_cluster() -> dict[str, list[dict]]:
    """Return the objects of a pad C environment that runs."""
    load_balancer = {
        "metadata": {"namespace": "srdp", "name": "srdp-traefik"},
        "spec": {"type": "LoadBalancer"},
        "status": {},
    }
    return {
        KUSTOMIZATION: [resource("flux-system", "infra"), resource("flux-system", "apps")],
        HELM_RELEASE: [
            resource("external-secrets", "external-secrets"),
            resource("srdp", "srdp"),
            resource("traefik-private", "srdp-traefik-private"),
            resource("external-dns", "external-dns-ingress"),
            resource("external-dns", "external-dns-traefik"),
        ],
        EXTERNAL_SECRET: [resource("srdp", "srdp-chart-values", syncedResourceVersion="1-old")],
        "services": [
            load_balancer,
            {"metadata": {"namespace": "srdp", "name": "web"}, "spec": {"type": "ClusterIP"}, "status": {}},
        ],
        "persistentvolumes": [{"metadata": {"name": "pvc-1"}, "spec": {}, "status": {}}],
        HELM_CHART: [resource("flux-system", "srdp-srdp")],
        HELM_REPOSITORY: [resource("flux-system", "srdp")],
    }


def waiter() -> Waiter:
    """Return a waiter that never sleeps."""
    return Waiter(attempts=3, interval_seconds=0, sleep=lambda _: None)


@dataclass
class FakeZone:
    """A zone whose records disappear after some reads."""

    kubectl: FakeKubectl
    answers: list[list[str]]

    def owned_records(self) -> list[str]:
        """Return the next answer and record the read."""
        self.kubectl.events.append("read zone")
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def run_drain(kubectl: FakeKubectl, *answers: list[str]) -> None:
    """Drain the fake cluster with a zone that gives the answers in order."""
    zone = FakeZone(kubectl, list(answers) or [[]])
    drain(Cluster(kubectl), lambda: zone, waiter())


def run_sync(kubectl: FakeKubectl) -> None:
    """Sync the fake cluster with a fixed token."""
    sync(Cluster(kubectl), waiter(), "token-1")


def test_sync_order() -> None:
    """Flux first, then the secrets, then the releases that read them, then Zitadel."""
    kubectl = FakeKubectl(full_cluster())
    run_sync(kubectl)
    events = kubectl.events
    order = [
        "resume kustomization infra",
        "refresh kustomization infra",
        "refresh kustomization apps",
        "refresh secret srdp-chart-values",
        "refresh release srdp",
        "rollout deployment/srdp-zitadel",
    ]
    assert [events.index(e) for e in order] == sorted(events.index(e) for e in order)


def test_sync_after_drain_resumes_releases() -> None:
    """A drain suspends each HelmRelease, and the next sync resumes it before it waits."""
    kubectl = FakeKubectl(full_cluster())
    run_drain(kubectl)
    kubectl.objects[HELM_RELEASE] = [resource("external-secrets", "external-secrets")]
    kubectl.objects[HELM_RELEASE][0]["spec"]["suspend"] = True
    kubectl.events.clear()
    run_sync(kubectl)
    events = kubectl.events
    assert events.index("resume release external-secrets") < events.index("refresh release external-secrets")


def test_sync_refreshes_every_release() -> None:
    """Each HelmRelease reconciles, so none keeps the values of the old Postgres."""
    kubectl = FakeKubectl(full_cluster())
    run_sync(kubectl)
    names = {i["metadata"]["name"] for i in kubectl.objects[HELM_RELEASE]}
    assert {e.removeprefix("refresh release ") for e in kubectl.events if e.startswith("refresh release")} == names


def test_sync_ignores_stale_ready() -> None:
    """A Ready condition from before the request does not count."""
    kubectl = FakeKubectl(full_cluster(), stuck=frozenset({"kustomization infra"}))
    with pytest.raises(TimeoutError, match="flux-system/infra"):
        run_sync(kubectl)
    assert "refresh kustomization apps" not in kubectl.events


def test_sync_waits_for_new_secret() -> None:
    """A secret that ESO did not read again stops the sync before a release reconciles."""
    kubectl = FakeKubectl(full_cluster(), stuck=frozenset({"secret srdp-chart-values"}))
    with pytest.raises(TimeoutError, match="srdp/srdp-chart-values"):
        run_sync(kubectl)
    assert not [e for e in kubectl.events if "release" in e]


def unmade_secret(name: str, recipe: str | None) -> dict:
    """Return an ExternalSecret whose path does not exist, with the label of the recipe that makes the path."""
    secret = resource("srdp", name)
    secret["status"]["conditions"][0] |= {"status": "False", "message": "path not found"}
    if recipe:
        secret["metadata"]["labels"] = {MADE_BY_LABEL: recipe}
    return secret


@pytest.mark.parametrize(
    ("name", "recipe"),
    [
        ("srdp-oauth2-proxy", "padc-oidc"),
        ("integration-gateway-entry", "padd-apply"),
        ("kafka-publisher", "padd-kafka-up"),
    ],
)
def test_sync_skips_secret_of_later_recipe(name: str, recipe: str, caplog: pytest.LogCaptureFixture) -> None:
    """The first build goes on without a path that a later recipe makes, and the output names both."""
    objects = full_cluster()
    objects[EXTERNAL_SECRET].append(unmade_secret(name, recipe))
    kubectl = FakeKubectl(objects, stuck=frozenset({f"secret {name}"}))
    with caplog.at_level(logging.INFO):
        run_sync(kubectl)
    assert f"refresh secret {name}" in kubectl.events
    assert kubectl.events[-1] == "rollout deployment/srdp-zitadel"
    (line,) = [r.getMessage() for r in caplog.records if name in r.getMessage()]
    assert f"just {recipe}" in line
    assert "path not found" in line


def test_sync_keeps_quiet_on_ready_skipped_secret(caplog: pytest.LogCaptureFixture) -> None:
    """A skipped secret that is Ready gives no line."""
    objects = full_cluster()
    ready = resource("srdp", "kafka-publisher")
    ready["metadata"]["labels"] = {MADE_BY_LABEL: "padd-kafka-up"}
    objects[EXTERNAL_SECRET].append(ready)
    with caplog.at_level(logging.INFO):
        run_sync(FakeKubectl(objects))
    assert "kafka-publisher" not in caplog.text


def test_sync_fails_on_unmade_secret_of_path_c() -> None:
    """An unlabelled secret that is not Ready stops the sync, and only that secret is named."""
    objects = full_cluster()
    objects[EXTERNAL_SECRET] += [
        unmade_secret("srdp-dagster", None),
        unmade_secret("kafka-publisher", "padd-kafka-up"),
    ]
    kubectl = FakeKubectl(objects, stuck=frozenset({"secret srdp-dagster", "secret kafka-publisher"}))
    with pytest.raises(TimeoutError, match="srdp/srdp-dagster: path not found") as err:
        run_sync(kubectl)
    assert "kafka-publisher" not in str(err.value)
    assert not [e for e in kubectl.events if "release" in e]


def test_sync_reports_the_failure_message() -> None:
    """The error names the message of the object that is not Ready."""
    objects = full_cluster()
    release = objects[HELM_RELEASE][1]
    release["status"]["conditions"][0] |= {"status": "False", "message": "setup job failed"}
    with pytest.raises(TimeoutError, match="srdp/srdp: setup job failed"):
        run_sync(FakeKubectl(objects))


def test_drain_order() -> None:
    """external-dns goes after its records, and the volumes go last."""
    kubectl = FakeKubectl(full_cluster())
    run_drain(kubectl, ["auth"], ["auth"], [])
    assert kubectl.events == [
        "read zone",
        "suspend kustomization apps",
        "suspend kustomization infra",
        "resume release srdp",
        "delete release srdp",
        "resume release srdp-traefik-private",
        "delete release srdp-traefik-private",
        "read zone",
        "read zone",
        "resume release external-dns-ingress",
        "delete release external-dns-ingress",
        "resume release external-dns-traefik",
        "delete release external-dns-traefik",
        "delete all persistentvolumeclaims",
        "suspend release external-secrets",
        f"delete all {HELM_CHART}",
        f"delete all {HELM_REPOSITORY}",
    ]


def test_drain_waits_for_flux_sources() -> None:
    """A HelmChart that stays fails the drain and is named."""
    kubectl = FakeKubectl(full_cluster(), stuck=frozenset({HELM_CHART}))
    with pytest.raises(TimeoutError, match="flux-system/srdp-srdp"):
        run_drain(kubectl)


def test_drain_keeps_external_dns_with_records() -> None:
    """external-dns stays when the zone still holds its records."""
    kubectl = FakeKubectl(full_cluster())
    with pytest.raises(TimeoutError, match="auth"):
        run_drain(kubectl, ["auth"])
    assert not [e for e in kubectl.events if e.startswith("delete release external-dns")]


def test_drain_waits_for_load_balancers() -> None:
    """A load balancer that stays stops the drain, and only that Service is named."""
    kubectl = FakeKubectl(full_cluster(), stuck=frozenset({"services"}))
    with pytest.raises(TimeoutError, match="srdp/srdp-traefik") as err:
        run_drain(kubectl)
    assert "srdp/web" not in str(err.value)
    assert not [e for e in kubectl.events if e.startswith("delete release external-dns")]


def test_drain_waits_for_volumes() -> None:
    """A volume that stays fails the drain, because it keeps costing money."""
    kubectl = FakeKubectl(full_cluster(), stuck=frozenset({"persistentvolumes"}))
    with pytest.raises(TimeoutError, match="pvc-1"):
        run_drain(kubectl)


def test_drain_deletes_nothing_with_bad_key() -> None:
    """A DNS key that fails stops the drain before the first change."""
    kubectl = FakeKubectl(full_cluster())

    def refuse() -> FakeZone:
        raise urllib.error.HTTPError(ZONE, 403, "Forbidden", Message(), None)

    with pytest.raises(urllib.error.HTTPError):
        drain(Cluster(kubectl), refuse, waiter())
    assert kubectl.events == []


def test_drain_of_an_empty_cluster() -> None:
    """A second drain succeeds when the releases are gone."""
    objects = full_cluster() | {HELM_RELEASE: [], "services": [], "persistentvolumes": []}
    kubectl = FakeKubectl(objects)
    run_drain(kubectl)
    assert not [e for e in kubectl.events if "release" in e]


def zone_opener(records: dict[int, dict[str, str] | None]) -> Callable[..., io.BytesIO]:
    """Return an opener for the OVHcloud DNS API; a None record answers 404."""

    def urlopen(request: urllib.request.Request, timeout: int) -> io.BytesIO:
        assert request.get_header("Authorization") == "Bearer test-token"
        base = f"https://eu.api.ovh.com/v1/domain/zone/{ZONE}/record"
        if request.full_url == f"{base}?fieldType=TXT":
            return io.BytesIO(json.dumps(list(records)).encode())
        record = records[int(request.full_url.removeprefix(f"{base}/"))]
        if record is None:
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", Message(), None)
        return io.BytesIO(json.dumps(record).encode())

    return urlopen


def test_zone_lists_only_external_dns_records() -> None:
    """Only TXT records with the external-dns mark count, and a record that just went is skipped."""
    owned = '"heritage=external-dns,external-dns/owner=padc-stage-ingress"'
    records = {
        1: {"subDomain": "a-auth", "target": owned},
        2: {"subDomain": "_acme-challenge", "target": '"token"'},
        3: None,
    }
    zone = DnsZone(ZONE, "test-token", zone_opener(records))
    assert zone.owned_records() == ["a-auth"]


def test_zone_raises_other_errors() -> None:
    """An error on the list of records is not read as an empty zone."""

    def refuse(request: urllib.request.Request, timeout: int) -> io.BytesIO:
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", Message(), None)

    with pytest.raises(urllib.error.HTTPError):
        DnsZone(ZONE, "test-token", refuse).owned_records()
