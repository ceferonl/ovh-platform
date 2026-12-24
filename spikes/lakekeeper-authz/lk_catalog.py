# SPDX-License-Identifier: MPL-2.0
"""Warehouse, roles and privileges of the Lakekeeper authorization spike (#389) in Lakekeeper.

Every lookup goes by name, so a new process finds the objects of an earlier one.
"""

import logging
from dataclasses import dataclass, field
from urllib.parse import quote, urlencode

import lk_http
from pyarrow import fs

logger = logging.getLogger(__name__)

LAKEKEEPER_URL = "http://lakekeeper:8181"
S3_ENDPOINT = "http://silo:9000"
S3_REGION = "local-01"
BUCKET = "lakekeeper-authz-spike"
WAREHOUSE = "spike"
LAKEKEEPER_PROJECT_ID = "00000000-0000-0000-0000-000000000000"


@dataclass(frozen=True)
class S3Keys:
    """The own S3 key of the spike.

    Attributes:
        access_key_id: The key id.
        secret_access_key: The secret key.
    """

    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)


def _file_system(s3: S3Keys) -> fs.S3FileSystem:
    """Return the object store of the spike, with the own key."""
    return fs.S3FileSystem(
        access_key=s3.access_key_id,
        secret_key=s3.secret_access_key,
        endpoint_override=S3_ENDPOINT,
        region=S3_REGION,
        force_virtual_addressing=False,
        allow_bucket_creation=True,
    )


def count_objects(s3: S3Keys) -> int:
    """Return the number of objects in the bucket."""
    selector = fs.FileSelector(BUCKET, recursive=True)
    return sum(info.type == fs.FileType.File for info in _file_system(s3).get_file_info(selector))


def user_id(subject: str) -> str:
    """Return the Lakekeeper id of a user that logs in with OIDC."""
    return f"oidc~{subject}"


def _named(entries: object, name: str, kind: str) -> dict[str, object]:
    """Return the entry of a JSON array with this name.

    Raises:
        LookupError: No entry has the name.
    """
    for entry in lk_http.objects(entries):
        if entry.get("name") == name:
            return entry
    msg = f"Lakekeeper has no {kind} {name!r}"
    raise LookupError(msg)


class Catalog:
    """Calls of the Lakekeeper administrator."""

    def __init__(self, admin_token: str) -> None:
        """Keep the token of the administrator."""
        self._token = admin_token

    def _call(self, method: str, path: str, body: dict[str, object] | None = None) -> dict[str, object]:
        """Call Lakekeeper and return the body of a successful answer."""
        reply = lk_http.call(method, f"{LAKEKEEPER_URL}{path}", self._token, body)
        return lk_http.checked(reply, f"Lakekeeper {method} {path}")

    def prefix(self) -> str:
        """Return the path of the catalog API of the warehouse."""
        config = self._call("GET", f"/catalog/v1/config?{urlencode({'warehouse': WAREHOUSE})}")
        for source in ("overrides", "defaults"):
            values = config.get(source)
            if isinstance(values, dict) and "prefix" in values:
                return f"/catalog/v1/{values['prefix']}"
        msg = f"Lakekeeper gives no prefix for warehouse {WAREHOUSE!r}"
        raise LookupError(msg)

    def bootstrap(self) -> None:
        """Make the caller the first administrator and operator of an empty Lakekeeper."""
        self._call("POST", "/management/v1/bootstrap", {"accept-terms-of-use": True, "is-operator": True})

    def create_warehouse(self, s3: S3Keys) -> str:
        """Create the bucket and a warehouse without STS and without remote signing.

        Args:
            s3: The S3 key for the bucket and the warehouse.

        Returns:
            The id of the warehouse.
        """
        _file_system(s3).create_dir(BUCKET)
        self._call(
            "POST",
            "/management/v1/warehouse",
            {
                "warehouse-name": WAREHOUSE,
                "project-id": LAKEKEEPER_PROJECT_ID,
                "storage-profile": {
                    "type": "s3",
                    "bucket": BUCKET,
                    "key-prefix": WAREHOUSE,
                    "endpoint": S3_ENDPOINT,
                    "region": S3_REGION,
                    "path-style-access": True,
                    "flavor": "s3-compat",
                    "sts-enabled": False,
                    "remote-signing-enabled": False,
                },
                "storage-credential": {
                    "type": "s3",
                    "credential-type": "access-key",
                    "aws-access-key-id": s3.access_key_id,
                    "aws-secret-access-key": s3.secret_access_key,
                },
                "delete-profile": {"type": "hard"},
            },
        )
        return self.warehouse_id()

    def warehouse_id(self) -> str:
        """Return the id of the warehouse."""
        warehouses = self._call("GET", "/management/v1/warehouse").get("warehouses")
        return str(_named(warehouses, WAREHOUSE, "warehouse")["id"])

    def create_namespace(self, name: str) -> str:
        """Create a namespace and return its id."""
        self._call("POST", f"{self.prefix()}/namespaces", {"namespace": [name]})
        return self.namespace_id(name)

    def namespace_id(self, name: str) -> str:
        """Return the id of a namespace."""
        namespace = self._call("GET", f"{self.prefix()}/namespaces/{quote(name)}")
        properties = namespace.get("properties")
        if not isinstance(properties, dict) or "namespace_id" not in properties:
            msg = f"Lakekeeper gives no id for namespace {name!r}"
            raise LookupError(msg)
        return str(properties["namespace_id"])

    def table_id(self, namespace: str, table: str) -> str:
        """Return the uuid of a table."""
        loaded = self._call("GET", f"{self.prefix()}/namespaces/{quote(namespace)}/tables/{quote(table)}")
        metadata = loaded.get("metadata")
        if not isinstance(metadata, dict) or "table-uuid" not in metadata:
            msg = f"Lakekeeper gives no uuid for table {namespace}.{table}"
            raise LookupError(msg)
        return str(metadata["table-uuid"])

    def create_role(self, name: str, provider: str = "") -> str:
        """Create a role.

        Args:
            name: The name of the role.
            provider: The identity provider that knows the role under the same name, or empty for a role without provider.

        Returns:
            The id of the role.
        """
        source: dict[str, object] = {"provider-id": provider, "source-id": name} if provider else {}
        return str(self._call("POST", "/management/v1/role", {"name": name, **source})["id"])

    def role_id(self, name: str) -> str:
        """Return the id of a role."""
        roles = self._call("GET", f"/management/v1/role?{urlencode({'name': name})}").get("roles")
        return str(_named(roles, name, "role")["id"])

    def add_member(self, role: str, user: str) -> None:
        """Make a user a member of a role.

        Args:
            role: The id of the role.
            user: The Lakekeeper id of the user.
        """
        self._call("POST", f"/management/v1/role/{role}/members", {"members": [{"type": "user", "id": user}]})

    def grant_namespace(self, namespace_id: str, user: str, relations: list[str]) -> None:
        """Give a user privileges on a namespace.

        Args:
            namespace_id: The id of the namespace.
            user: The Lakekeeper id of the user.
            relations: The privileges, such as ``select`` or ``create``.
        """
        writes = [{"type": relation, "user": user} for relation in relations]
        self._call("POST", f"/management/v1/permissions/namespace/{namespace_id}/assignments", {"writes": writes})

    def _table_path(self, table_id: str) -> str:
        """Return the path of the assignments of a table."""
        return f"/management/v1/permissions/warehouse/{self.warehouse_id()}/table/{table_id}/assignments"

    def grant_table(self, table_id: str, role: str, relation: str) -> None:
        """Give a role a privilege on a table.

        Args:
            table_id: The uuid of the table.
            role: The id of the role.
            relation: The privilege, such as ``select`` or ``modify``.
        """
        self._call("POST", self._table_path(table_id), {"writes": [{"type": relation, "role": role}]})

    def table_assignments(self, table_id: str) -> list[dict[str, str]]:
        """Return the direct assignments of a table, each with a type and a role or user."""
        found = self._call("GET", self._table_path(table_id)).get("assignments")
        return [{key: str(value) for key, value in entry.items()} for entry in lk_http.objects(found)]
