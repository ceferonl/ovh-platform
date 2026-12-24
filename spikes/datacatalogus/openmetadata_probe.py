# SPDX-License-Identifier: MPL-2.0
"""Probe of OpenMetadata 2.1.2 over its REST API, with a Bearer token from the Zitadel sign-in."""

import json
import time
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import httpx
from probe import GLOSSARY, CatalogTable, OidcApp, dump, out_dir
from pydantic import SecretStr
from zitadel import ROLES_CLAIM, ZITADEL_URL, Credentials, browser_login, read_credentials

OM_URL = "http://openmetadata:8585"
TABLE_PREFIX = "srdp_ducklake.ducklake."
INGEST_FILE = "om-ingest.json"
SCOPE = f"openid profile email {ROLES_CLAIM}"
TIMEOUT = 30.0
WAIT_TRIES = 60
WAIT_SECONDS = 5.0
JSON_PATCH = {"Content-Type": "application/json-patch+json"}
STEWARD_ROLE = "DataSteward"
READER_ROLE = "CatalogReader"
ROLE_BY_LABEL = {"steward": STEWARD_ROLE, "reader": READER_ROLE}
READER_POLICY = {
    "name": "CatalogReaderPolicy",
    "description": "View only, for the spike.",
    "rules": [{"name": "ViewOnly", "resources": ["All"], "operations": ["ViewAll"], "effect": "allow"}],
}


def table_fqn(table: str) -> str:
    """Return the fully qualified name of a DuckLake table in OpenMetadata."""
    return f"{TABLE_PREFIX}{table}"


def api_path(kind: str, fqn: str) -> str:
    """Return the ``/name/`` path of an entity."""
    return f"/api/v1/{kind}/name/{quote(fqn, safe='')}"


class OpenMetadataProbe:
    """Operations of the spike on OpenMetadata."""

    export_api = "GET /api/v1/tables/name/{fqn} and GET /api/v1/glossaries/name/HR/export"

    def __init__(self, app: OidcApp, login_token: SecretStr) -> None:
        """Store the OIDC app and the token of the Zitadel login client."""
        self.app = app
        self.login_token = login_token

    def login(self, user: Credentials) -> httpx.Client:
        """Sign in through the code flow and return a client with the ID token as Bearer token.

        Raises:
            RuntimeError: If the callback holds no code or Zitadel refuses the code.
        """
        client = httpx.Client(base_url=OM_URL, timeout=TIMEOUT)
        query = urlencode(
            {
                "client_id": self.app.client_id,
                "redirect_uri": f"{OM_URL}/callback",
                "response_type": "code",
                "scope": SCOPE,
                "state": "spike",
            }
        )
        last = browser_login(client, f"{ZITADEL_URL}/oauth/v2/authorize?{query}", user, self.login_token)
        codes = parse_qs(urlsplit(str(last.url)).query).get("code")
        if not codes:
            msg = f"no code in the callback, status {last.status_code}"
            raise RuntimeError(msg)
        tokens = client.post(
            f"{ZITADEL_URL}/oauth/v2/token",
            data={"grant_type": "authorization_code", "code": codes[0], "redirect_uri": f"{OM_URL}/callback"},
            auth=(self.app.client_id, self.app.client_secret.get_secret_value()),
        )
        if tokens.is_error:
            msg = f"Zitadel token endpoint: HTTP {tokens.status_code}"
            raise RuntimeError(msg)
        client.headers["Authorization"] = f"Bearer {tokens.json()['id_token']}"
        return client

    def whoami(self, session: httpx.Client) -> str:
        """Return the user name of the session."""
        response = session.get("/api/v1/users/loggedInUser")
        response.raise_for_status()
        return str(response.json()["name"])

    def bootstrap_login(self) -> httpx.Client:
        """Sign in as ``catalog-admin``, which the setting AUTHORIZER_ADMIN_PRINCIPALS makes an admin."""
        return self.login(read_credentials("ADMIN"))

    def bootstrap(self, admin: httpx.Client) -> str:
        """Return the JWT of the ingestion bot."""
        bot = admin.get(api_path("bots", "ingestion-bot"))
        bot.raise_for_status()
        mechanism = admin.get(f"/api/v1/users/auth-mechanism/{bot.json()['botUser']['id']}")
        mechanism.raise_for_status()
        return str(mechanism.json()["config"]["JWTToken"])

    def _role_id(self, admin: httpx.Client, role: str) -> str:
        response = admin.get(api_path("roles", role))
        response.raise_for_status()
        return str(response.json()["id"])

    def assign_roles(self, admin: httpx.Client, users: Mapping[str, str]) -> bool:
        """Give each user the role of its label when the claim did not. Return True if any role was set by hand."""
        policy = admin.put("/api/v1/policies", json=READER_POLICY)
        policy.raise_for_status()
        reader_role = admin.put(
            "/api/v1/roles",
            json={"name": READER_ROLE, "description": "View only", "policies": [READER_POLICY["name"]]},
        )
        reader_role.raise_for_status()
        manual = False
        for name, label in users.items():
            role = ROLE_BY_LABEL[label]
            user = admin.get(api_path("users", name), params={"fields": "roles"})
            user.raise_for_status()
            if any(r["name"] == role for r in user.json().get("roles", [])):
                continue
            manual = True
            patch = admin.patch(
                f"/api/v1/users/{user.json()['id']}",
                headers=JSON_PATCH,
                json=[{"op": "add", "path": "/roles", "value": [{"id": self._role_id(admin, role), "type": "role"}]}],
            )
            patch.raise_for_status()
        return manual

    def _table(self, session: httpx.Client, table: str, fields: str) -> httpx.Response:
        return session.get(api_path("tables", table_fqn(table)), params={"fields": fields})

    def ingestion_marker(self, admin: httpx.Client, table: str) -> str:  # noqa: ARG002
        """Return the run id that ``om_ingest`` wrote after its last PUT."""
        return str(json.loads((out_dir() / INGEST_FILE).read_text())["run_id"])

    def ingestion_info(self, admin: httpx.Client, table: str) -> str:
        """Return the version, the update time and the source hash of the table."""
        body = self._table(admin, table, "").json()
        return f"version={body.get('version')} updatedAt={body.get('updatedAt')} sourceHash={body.get('sourceHash')}"

    def versions(self, admin: httpx.Client) -> str:
        """Return the server version."""
        response = admin.get("/api/v1/system/version")
        response.raise_for_status()
        return str(response.json().get("version"))

    def wait_for_table(self, admin: httpx.Client, table: str) -> None:
        """Poll until the table exists.

        Raises:
            TimeoutError: If the table does not appear.
        """
        for _ in range(WAIT_TRIES):
            if self._table(admin, table, "").status_code == httpx.codes.OK:
                return
            time.sleep(WAIT_SECONDS)
        msg = f"table {table} not in OpenMetadata after {WAIT_TRIES * WAIT_SECONDS:.0f} s"
        raise TimeoutError(msg)

    def read_table(self, session: httpx.Client, table: str) -> CatalogTable:
        """Read description, owners and glossary terms."""
        response = self._table(session, table, "owners,tags")
        response.raise_for_status()
        body = response.json()
        return CatalogTable(
            description=body.get("description"),
            owners=[o["name"] for o in body.get("owners", [])],
            glossary_terms=[t["tagFQN"] for t in body.get("tags", []) if t.get("source") == "Glossary"],
        )

    def edit_table(self, session: httpx.Client, table: str, change: CatalogTable) -> int:
        """Patch description, owners and glossary tags. Return the HTTP status of the first failing call."""
        current = self._table(session, table, "owners,tags")
        if current.is_error:
            return current.status_code
        owners = []
        for name in change.owners:
            user = session.get(api_path("users", name))
            if user.is_error:
                return user.status_code
            owners.append({"id": user.json()["id"], "type": "user"})
        tags = [
            *current.json().get("tags", []),
            *(
                {"tagFQN": term, "source": "Glossary", "labelType": "Manual", "state": "Confirmed"}
                for term in change.glossary_terms
            ),
        ]
        patch = session.patch(
            f"/api/v1/tables/{current.json()['id']}",
            headers=JSON_PATCH,
            json=[
                {"op": "add", "path": "/description", "value": change.description},
                {"op": "add", "path": "/owners", "value": owners},
                {"op": "add", "path": "/tags", "value": tags},
            ],
        )
        return patch.status_code

    def ensure_glossary_term(self, session: httpx.Client, glossary: str, term: str) -> int:
        """Create or update the glossary and the term."""
        made = session.put(
            "/api/v1/glossaries", json={"name": glossary, "displayName": glossary, "description": "Spike glossary"}
        )
        if made.is_error:
            return made.status_code
        return session.put(
            "/api/v1/glossaryTerms",
            json={"glossary": glossary, "name": term, "displayName": term, "description": f"{term} of the spike"},
        ).status_code

    def asset_checks(self, session: httpx.Client, table: str) -> list[str]:
        """Return the names of the test cases on the table."""
        response = session.get(
            "/api/v1/dataQuality/testCases", params={"entityLink": f"<#E::table::{table_fqn(table)}>", "limit": 100}
        )
        response.raise_for_status()
        return [str(case["name"]) for case in response.json().get("data", [])]

    def import_contract(self, session: httpx.Client, table: str, source: Path) -> int:
        """Import the ODCS YAML file as the data contract of the table. Return the HTTP status."""
        found = self._table(session, table, "")
        found.raise_for_status()
        return session.put(
            "/api/v1/dataContracts/odcs/yaml",
            params={"entityId": found.json()["id"], "entityType": "table"},
            content=source.read_bytes(),
            headers={"Content-Type": "application/yaml"},
        ).status_code

    def contract_fields(self, session: httpx.Client, table: str) -> list[str]:
        """Return the schema fields of the data contract of the table, or an empty list without a contract."""
        found = self._table(session, table, "")
        found.raise_for_status()
        contract = session.get(
            "/api/v1/dataContracts/entity", params={"entityId": found.json()["id"], "entityType": "table"}
        )
        if contract.status_code == httpx.codes.NOT_FOUND:
            return []
        contract.raise_for_status()
        return [str(field["name"]) for field in contract.json().get("schema", [])]

    def export(self, session: httpx.Client, table: str, target: Path) -> Path:
        """Write the table and the glossary export to the target file."""
        entity = self._table(session, table, "owners,tags,description,columns")
        entity.raise_for_status()
        glossary = session.get(f"/api/v1/glossaries/name/{GLOSSARY}/export")
        glossary.raise_for_status()
        target.write_text(dump({"table": entity.json(), "glossary": glossary.text}))
        return target
