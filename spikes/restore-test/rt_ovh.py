# SPDX-License-Identifier: MPL-2.0
"""Read, clean up and name the OVHcloud resources of the recovery test."""

import ipaddress
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, TypeAdapter, ValidationError
from rt_state import RunState

API_URL = "https://eu.api.ovh.com"
TOKEN_URL = "https://www.ovh.com/auth/oauth2/token"  # noqa: S105
API_PREFIXES = ("/v1/", "/v2/")
PROJECT_IN_PATH = re.compile(r"(/project/)[^/]+")
NOT_FOUND = 404
GET = "GET"
CURSOR = "X-Pagination-Cursor"
NEXT_CURSOR = "X-Pagination-Cursor-Next"

DNS_ZONE = "stage.hhs.demo-platform.eu"
ZONE_PATH = f"/v1/domain/zone/{DNS_ZONE}"
RECORD_TTL = 60
APEX_TYPES = frozenset({"NS", "SOA"})
DEV_VLAN = 10
GATEWAY_PAGE = 50

# httpx logs every request URL at INFO level, and these URLs hold the project ID.
logging.getLogger("httpx").setLevel(logging.WARNING)


class OvhError(RuntimeError):
    """An OVHcloud call or check failed."""

    def __init__(self, message: str, status: int | None = None) -> None:
        """Keep the message and the HTTP status, if there is one."""
        super().__init__(message)
        self.status = status


class Api(Protocol):
    """The OVHcloud API."""

    def call(self, method: str, path: str, body: Mapping[str, object] | None = None) -> JsonValue:
        """Return the answer of one call."""
        ...


def _failed(method: str, path: str, reason: str, status: int | None = None) -> OvhError:
    """Return the error of one call, without the project ID."""
    return OvhError(f"{method} {PROJECT_IN_PATH.sub(r'\1{project}', path)}: {reason}", status)


class OvhApi:
    """Call the OVHcloud API with a bearer token."""

    def __init__(self, client: httpx.Client, token: SecretStr) -> None:
        """Keep the client and the token."""
        self._client = client
        self._token = token

    def call(self, method: str, path: str, body: Mapping[str, object] | None = None) -> JsonValue:
        """Return the JSON answer of one call, over all pages of a paginated list.

        Args:
            method: The HTTP method.
            path: The path, which starts with `/v1/` or `/v2/`.
            body: The JSON body.

        Returns:
            The parsed answer, or None for an empty answer.

        Raises:
            OvhError: The call fails or the answer is not JSON.
        """
        if not path.startswith(API_PREFIXES):
            raise _failed(method, path, "the path does not start with /v1/ or /v2/")
        answer, cursor = self._request(method, path, body, "")
        seen: set[str] = set()
        while cursor:
            if cursor in seen or not isinstance(answer, list):
                raise _failed(method, path, "the page cursor repeats or the answer is not a list")
            seen.add(cursor)
            page, cursor = self._request(method, path, body, cursor)
            if not isinstance(page, list):
                raise _failed(method, path, "a page is not a list")
            answer = [*answer, *page]
        return answer

    def _request(self, method: str, path: str, body: Mapping[str, object] | None, cursor: str) -> tuple[JsonValue, str]:
        """Return one answer and the cursor of the next page."""
        headers = {"Authorization": f"Bearer {self._token.get_secret_value()}"}
        if cursor:
            headers[CURSOR] = cursor
        try:
            response = self._client.request(method, f"{API_URL}{path}", json=body, headers=headers)
        except httpx.HTTPError as err:
            # The message of httpx can hold the URL, so the cause is dropped.
            raise _failed(method, path, type(err).__name__) from None
        status = response.status_code
        if not response.is_success:
            raise _failed(method, path, f"status {status}", status)
        if not response.content:
            return None, ""
        try:
            answer: JsonValue = response.json()
        except ValueError:
            raise _failed(method, path, f"status {status}, the answer is not JSON", status) from None
        return answer, response.headers.get(NEXT_CURSOR, "")


class _Token(BaseModel):
    """Answer of the token endpoint."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    access_token: SecretStr = Field(min_length=1)


def login(client: httpx.Client, client_id: SecretStr, client_secret: SecretStr) -> OvhApi:
    """Return the API with the token of an OAuth2 client.

    Raises:
        OvhError: The token request fails or the answer holds no token.
    """
    form = {
        "grant_type": "client_credentials",
        "scope": "all",
        "client_id": client_id.get_secret_value(),
        "client_secret": client_secret.get_secret_value(),
    }
    try:
        response = client.post(TOKEN_URL, data=form)
    except httpx.HTTPError as err:
        msg = f"login: {type(err).__name__}"
        raise OvhError(msg) from None
    if not response.is_success:
        msg = f"login: status {response.status_code}"
        raise OvhError(msg, response.status_code)
    try:
        token = _Token.model_validate_json(response.content)
    except ValidationError:
        msg = "login: the answer holds no access token"
        raise OvhError(msg) from None
    return OvhApi(client, token.access_token)


class _Answer(BaseModel):
    """Part of an API answer; unknown keys are ignored."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)


def _get[T](api: Api, path: str, shape: type[T]) -> T:
    """Return the answer of a GET in the expected shape.

    Raises:
        OvhError: The call fails or the answer has another shape.
    """
    answer = api.call(GET, path)
    try:
        return TypeAdapter(shape).validate_python(answer)
    except ValidationError:
        raise _failed(GET, path, "unexpected answer") from None


class Network(BaseModel):
    """Private network with its VLAN."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    vlan: int | None


class Snapshot(BaseModel):
    """State of one project."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    clusters: dict[str, str]
    networks: tuple[Network, ...]
    user_ids: tuple[str, ...]
    buckets: tuple[str, ...]


class Cluster(_Answer):
    """One MKS cluster."""

    id: str
    name: str
    region: str
    status: str


class _PrivateNetwork(_Answer):
    id: str
    name: str
    vlanId: int | None = None  # noqa: N815


class _User(_Answer):
    id: int


class _BucketSpec(_Answer):
    name: str


class _Bucket(_Answer):
    targetSpec: _BucketSpec  # noqa: N815


def read_networks(api: Api, project: str) -> tuple[Network, ...]:
    """Return the private networks of a project.

    Raises:
        OvhError: The read fails.
    """
    networks = _get(api, f"/v1/cloud/project/{project}/network/private", list[_PrivateNetwork])
    return tuple(Network(id=item.id, name=item.name, vlan=item.vlanId) for item in networks)


def _read_cluster(api: Api, project: str, cluster_id: str) -> Cluster | None:
    """Return one cluster, or None when its GET answers 404."""
    try:
        return _get(api, f"/v1/cloud/project/{project}/kube/{cluster_id}", Cluster)
    except OvhError as err:
        if err.status != NOT_FOUND:
            raise
        return None


def read_clusters(api: Api, project: str) -> tuple[Cluster, ...]:
    """Return the clusters of a project, without a listed one whose GET answers 404.

    Raises:
        OvhError: A read fails.
    """
    found = [_read_cluster(api, project, item) for item in _get(api, f"/v1/cloud/project/{project}/kube", list[str])]
    return tuple(cluster for cluster in found if cluster)


def read_snapshot(api: Api, project: str) -> Snapshot:
    """Return the clusters, private networks, users and buckets of a project.

    A listed cluster whose GET answers 404 is left out.

    Raises:
        OvhError: A read fails.
    """
    cloud = f"/v1/cloud/project/{project}"
    clusters = {item.id: f"{item.name} {item.region} {item.status}" for item in read_clusters(api, project)}
    networks = read_networks(api, project)
    users = _get(api, f"{cloud}/user", list[_User])
    buckets = _get(api, f"/v2/publicCloud/project/{project}/storage/object/bucket", list[_Bucket])
    return Snapshot(
        clusters=clusters,
        networks=networks,
        user_ids=tuple(str(user.id) for user in users),
        buckets=tuple(bucket.targetSpec.name for bucket in buckets),
    )


def snapshot_changes(before: Snapshot, after: Snapshot) -> list[str]:
    """Return one line for each cluster, network, user and bucket that was added, removed or changed."""
    kinds = (
        ("cluster", before.clusters, after.clusters),
        ("network", _described(before.networks), _described(after.networks)),
        ("user", dict.fromkeys(before.user_ids, ""), dict.fromkeys(after.user_ids, "")),
        ("bucket", dict.fromkeys(before.buckets, ""), dict.fromkeys(after.buckets, "")),
    )
    return [line for kind, old, new in kinds for line in _changes(kind, old, new)]


def _described(networks: Sequence[Network]) -> dict[str, str]:
    """Return the name and VLAN of each network by ID."""
    return {network.id: f"{network.name} vlan {network.vlan}" for network in networks}


def _changes(kind: str, before: Mapping[str, str], after: Mapping[str, str]) -> list[str]:
    """Return the differences of one kind."""
    lines = []
    for key in dict.fromkeys([*before, *after]):
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        if old is None:
            lines.append(f"{kind} added: {key}" + (f" ({new})" if new else ""))
        elif new is None:
            lines.append(f"{kind} removed: {key}" + (f" ({old})" if old else ""))
        else:
            lines.append(f"{kind} changed: {key} ({old} -> {new})")
    return lines


class Resource(BaseModel):
    """One resource of a region; a load balancer has its floating IP in `ip` and its own address in `vip`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    ip: str = ""
    vip: str = ""


class Region(BaseModel):
    """Everything the API lists in one region."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    instances: tuple[Resource, ...] = ()
    volumes: tuple[Resource, ...] = ()
    loadbalancers: tuple[Resource, ...] = ()
    floating_ips: tuple[Resource, ...] = ()
    gateways: tuple[Resource, ...] = ()
    networks: tuple[Resource, ...] = ()
    quota: dict[str, int] = {}


class _Named(_Answer):
    id: str
    name: str | None = None


class _Placed(_Named):
    region: str


class _Address(_Answer):
    ip: str


class _LoadBalancer(_Named):
    vipAddress: str  # noqa: N815
    floatingIp: _Address | None = None  # noqa: N815


class _FloatingIp(_Answer):
    id: str
    ip: str


class _RegionNetwork(_Named):
    visibility: str


class _InstanceQuota(_Answer):
    usedInstances: int | None  # noqa: N815
    usedCores: int | None  # noqa: N815


class _LoadbalancerQuota(_Answer):
    usedLoadbalancers: int | None  # noqa: N815


class _NetworkQuota(_Answer):
    usedGateways: int | None  # noqa: N815
    usedFloatingIPs: int | None  # noqa: N815


class _VolumeQuota(_Answer):
    volumeCount: int | None  # noqa: N815


class _Quota(_Answer):
    region: str
    instance: _InstanceQuota | None = None
    loadbalancer: _LoadbalancerQuota | None = None
    network: _NetworkQuota | None = None
    volume: _VolumeQuota | None = None


def _resource(item: _Named) -> Resource:
    """Return the resource of a named answer."""
    return Resource(id=item.id, name=item.name or "")


def _used(row: _Quota) -> dict[str, int]:
    """Return the used counts of a quota row, with 0 for a null value or an absent section."""
    instance, balancer, network, volume = row.instance, row.loadbalancer, row.network, row.volume
    counts = {
        "usedInstances": instance.usedInstances if instance else 0,
        "usedCores": instance.usedCores if instance else 0,
        "usedLoadbalancers": balancer.usedLoadbalancers if balancer else 0,
        "usedGateways": network.usedGateways if network else 0,
        "usedFloatingIPs": network.usedFloatingIPs if network else 0,
        "volumeCount": volume.volumeCount if volume else 0,
    }
    return {key: count or 0 for key, count in counts.items()}


def read_region(api: Api, project: str, region: str) -> Region:
    """Return the resources and the used quota of one region, with only the private networks.

    Raises:
        OvhError: A read fails, the quota answer has no row for the region, or the gateway list is a full page.
    """
    cloud = f"/v1/cloud/project/{project}"
    zonal = f"{cloud}/region/{region}"
    rows = [row for row in _get(api, f"{cloud}/quota", list[_Quota]) if row.region == region]
    if not rows:
        msg = f"no quota row for region {region}"
        raise OvhError(msg)
    instances = _get(api, f"{cloud}/instance", list[_Placed])
    volumes = _get(api, f"{cloud}/volume", list[_Placed])
    balancers = _get(api, f"{zonal}/loadbalancing/loadbalancer", list[_LoadBalancer])
    floating = _get(api, f"{zonal}/floatingip", list[_FloatingIp])
    gateways = _get(api, f"{zonal}/gateway", list[_Named])
    networks = _get(api, f"{zonal}/network", list[_RegionNetwork])
    if len(gateways) >= GATEWAY_PAGE:
        msg = f"the gateway list has {len(gateways)} entries, the page maximum, so it can be cut off"
        raise OvhError(msg)
    return Region(
        name=region,
        instances=tuple(_resource(item) for item in instances if item.region == region),
        volumes=tuple(_resource(item) for item in volumes if item.region == region),
        loadbalancers=tuple(
            Resource(
                id=item.id,
                name=item.name or "",
                ip=item.floatingIp.ip if item.floatingIp else "",
                vip=item.vipAddress,
            )
            for item in balancers
        ),
        floating_ips=tuple(Resource(id=item.id, name="", ip=item.ip) for item in floating),
        gateways=tuple(_resource(item) for item in gateways),
        networks=tuple(_resource(item) for item in networks if item.visibility == "private"),
        quota=_used(rows[0]),
    )


def in_use(region: Region) -> list[str]:
    """Return every resource and used quota of a region; empty means free."""
    kinds = (
        ("instance", region.instances),
        ("volume", region.volumes),
        ("load balancer", region.loadbalancers),
        ("floating IP", region.floating_ips),
        ("gateway", region.gateways),
        ("network", region.networks),
    )
    listed = [f"{kind} {item.name or item.id}" for kind, items in kinds for item in items]
    return listed + [f"quota {key}={count}" for key, count in region.quota.items() if count]


def _address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Return the parsed address, or None for another text."""
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def removable(region: Region, state: RunState) -> Region:
    """Return only the load balancers, floating IPs, volumes, gateways and networks of the run.

    Args:
        region: The resources of a region.
        state: The run state with the cluster IDs, volume IDs and load balancer addresses.
    """
    names = {f"k8s-cluster-{cluster_id}" for cluster_id in state.cluster_ids}
    volume_ids = set(state.volume_ids)
    addresses = {_address(value) for value in state.lb_ips} - {None}
    return Region(
        name=region.name,
        volumes=tuple(item for item in region.volumes if item.id in volume_ids),
        loadbalancers=tuple(
            item for item in region.loadbalancers if {_address(item.ip), _address(item.vip)} & addresses
        ),
        floating_ips=tuple(item for item in region.floating_ips if _address(item.ip) in addresses),
        gateways=tuple(item for item in region.gateways if item.name in names),
        networks=tuple(item for item in region.networks if item.name in names),
    )


def _failure(method: str, path: str, err: OvhError) -> str:
    """Return the line that reports a failed call."""
    reason = f"status {err.status}" if err.status else "no valid answer"
    return str(_failed(method, path, reason))


def _delete(api: Api, path: str) -> list[str]:
    """Delete one resource and return the failure, if any; a 404 counts as removed."""
    try:
        api.call("DELETE", path)
    except OvhError as err:
        if err.status != NOT_FOUND:
            return [_failure("DELETE", path, err)]
    return []


def _delete_with_parts(api: Api, path: str, part: str) -> list[str]:
    """Delete the parts of a resource, then the resource, and return the failures."""
    failures: list[str] = []
    try:
        parts = _get(api, f"{path}/{part}", list[_Named])
    except OvhError as err:
        parts = []
        if err.status != NOT_FOUND:
            failures.append(str(err))
    for item in parts:
        failures += _delete(api, f"{path}/{part}/{item.id}")
    return failures + _delete(api, path)


def remove(api: Api, project: str, region: Region, state: RunState) -> None:
    """Delete the load balancers, floating IPs, volumes, gateways and networks of the run, in that order.

    Args:
        api: The API.
        project: The project ID.
        region: The resources of a region; only those of the run are deleted.
        state: The run state that names the resources of the run.

    Raises:
        OvhError: A read or delete failed, after every resource was tried.
    """
    own = removable(region, state)
    cloud = f"/v1/cloud/project/{project}"
    zonal = f"{cloud}/region/{own.name}"
    failures: list[str] = []
    for item in own.loadbalancers:
        failures += _delete(api, f"{zonal}/loadbalancing/loadbalancer/{item.id}")
    for item in own.floating_ips:
        failures += _delete(api, f"{zonal}/floatingip/{item.id}")
    for item in own.volumes:
        failures += _delete(api, f"{cloud}/volume/{item.id}")
    for item in own.gateways:
        failures += _delete_with_parts(api, f"{zonal}/gateway/{item.id}", "interface")
    for item in own.networks:
        failures += _delete_with_parts(api, f"{zonal}/network/{item.id}", "subnet")
    if failures:
        msg = "removal failed: " + "; ".join(failures)
        raise OvhError(msg)


class Watch(BaseModel):
    """How long and how often to look."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    timeout: float = Field(default=900, ge=0)
    interval: float = Field(default=15, gt=0)


def wait_free(read: Callable[[], Region], watch: Watch, sleep: Callable[[float], None]) -> None:
    """Read a region until it is free.

    Args:
        read: Reads the region.
        watch: The timeout and interval, counted in slept seconds.
        sleep: Waits a number of seconds.

    Raises:
        OvhError: A read fails, or the region is still in use after the timeout.
    """
    waited = 0.0
    while left := in_use(read()):
        if waited >= watch.timeout:
            msg = f"region still in use after {watch.timeout:g} s: {', '.join(left)}"
            raise OvhError(msg)
        sleep(watch.interval)
        waited += watch.interval


def require_test_cluster(cluster_id: str, state: RunState) -> None:
    """Refuse a cluster that the run did not create.

    Raises:
        OvhError: The state does not hold the cluster ID.
    """
    if cluster_id not in state.cluster_ids:
        msg = f"refuse: cluster {cluster_id} is not a cluster of this run"
        raise OvhError(msg)


def delete_cluster(api: Api, project: str, cluster_id: str, state: RunState) -> bool:
    """Ask for the deletion of a cluster of the run, unless it is under way.

    Returns:
        True when the cluster is gone.

    Raises:
        OvhError: The cluster is not of this run, or the read or the delete fails.
    """
    require_test_cluster(cluster_id, state)
    cluster = _read_cluster(api, project, cluster_id)
    if cluster and cluster.status != "DELETING":
        failures = _delete(api, f"/v1/cloud/project/{project}/kube/{cluster_id}")
        if failures:
            raise OvhError(failures[0])
    return cluster is None


def dev_vlans(before: Snapshot, dev_networks: Sequence[Network]) -> frozenset[int]:
    """Return the VLANs a test network must not use: 10, those of `before` and those of dev."""
    networks = (*before.networks, *dev_networks)
    return frozenset({DEV_VLAN, *(network.vlan for network in networks if network.vlan is not None)})


def vlan_conflict(networks: Sequence[Network], cluster_id: str, forbidden: frozenset[int]) -> Network | None:
    """Return the network of the cluster that uses a forbidden VLAN, or None.

    Raises:
        OvhError: No network has the name of the cluster, or one has no VLAN.
    """
    name = f"k8s-cluster-{cluster_id}"
    own = [network for network in networks if network.name == name]
    if not own or any(network.vlan is None for network in own):
        msg = f"cannot check the VLAN: no network {name} with a VLAN"
        raise OvhError(msg)
    return next((network for network in own if network.vlan in forbidden), None)


class Record(BaseModel):
    """One DNS record; unknown keys are ignored."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    id: int
    fieldType: str  # noqa: N815
    subDomain: str | None = None  # noqa: N815
    target: str


def _own_subdomains(run_id: str) -> tuple[str, str]:
    """Return the two subdomains of a run.

    Raises:
        OvhError: The run ID is empty.
    """
    if not run_id:
        msg = "the run ID is empty"
        raise OvhError(msg)
    return f"rt-{run_id}", f"*.rt-{run_id}"


def _is_own(record: Record, subdomains: tuple[str, str]) -> bool:
    """Return True for an A record of the run."""
    return record.fieldType == "A" and record.subDomain in subdomains


def foreign_records(records: Sequence[Record], run_id: str) -> list[str]:
    """Return type and name of every record that is not apex NS or SOA and not one of the run.

    Raises:
        OvhError: The run ID is empty.
    """
    subdomains = _own_subdomains(run_id)
    return [
        f"{record.fieldType} {record.subDomain or '@'}"
        for record in records
        if not _is_own(record, subdomains) and not (record.fieldType in APEX_TYPES and not record.subDomain)
    ]


def read_records(api: Api) -> list[Record]:
    """Return every record of the zone.

    Raises:
        OvhError: A read fails.
    """
    ids = _get(api, f"{ZONE_PATH}/record", list[int])
    return [_get(api, f"{ZONE_PATH}/record/{record_id}", Record) for record_id in ids]


def _own_records(api: Api, subdomains: tuple[str, str]) -> list[Record]:
    """Return the records of the run in the zone."""
    return [record for record in read_records(api) if _is_own(record, subdomains)]


def set_records(api: Api, run_id: str, ip: str) -> None:
    """Point both A records of the run at an IPv4 address, then refresh the zone.

    Raises:
        OvhError: The run ID is empty, the address is no IPv4 address or a call fails.
    """
    subdomains = _own_subdomains(run_id)
    if not isinstance(_address(ip), ipaddress.IPv4Address):
        msg = "the DNS target is not an IPv4 address"
        raise OvhError(msg)
    own = _own_records(api, subdomains)
    for subdomain in subdomains:
        values = {"subDomain": subdomain, "target": ip, "ttl": RECORD_TTL}
        existing = [record for record in own if record.subDomain == subdomain]
        for record in existing:
            api.call("PUT", f"{ZONE_PATH}/record/{record.id}", values)
        if not existing:
            api.call("POST", f"{ZONE_PATH}/record", {"fieldType": "A", **values})
    api.call("POST", f"{ZONE_PATH}/refresh")


def remove_records(api: Api, run_id: str) -> None:
    """Delete the A records of the run, then refresh the zone.

    Raises:
        OvhError: The run ID is empty, a read fails, or a delete or the refresh fails after every record was tried.
    """
    own = _own_records(api, _own_subdomains(run_id))
    failures = [line for record in own for line in _delete(api, f"{ZONE_PATH}/record/{record.id}")]
    try:
        api.call("POST", f"{ZONE_PATH}/refresh")
    except OvhError as err:
        failures.append(_failure("POST", f"{ZONE_PATH}/refresh", err))
    if failures:
        msg = "removal failed: " + "; ".join(failures)
        raise OvhError(msg)
