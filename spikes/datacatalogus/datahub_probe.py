# SPDX-License-Identifier: MPL-2.0
"""Probe of DataHub v1.10.0 over GraphQL on the frontend, with the session cookie of the Zitadel sign-in."""

import time
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlencode

import httpx
from probe import TERM_FQN, CatalogTable, OidcApp, dump
from pydantic import JsonValue, SecretStr
from zitadel import Credentials, browser_login

FRONTEND = "http://datahub-frontend:9002"
GRAPHQL = "/api/v2/graphql"
TIMEOUT = 30.0
WAIT_TRIES = 60
WAIT_SECONDS = 5.0
URN_USER = "urn:li:corpuser:"
URN_TERM = "urn:li:glossaryTerm:"
URN_NODE = "urn:li:glossaryNode:"
URN_GROUP = "urn:li:corpGroup:"
ROLE_BY_LABEL = {"steward": "urn:li:dataHubRole:Editor", "reader": "urn:li:dataHubRole:Reader"}
TECHNICAL_OWNER = "urn:li:ownershipType:__system__technical_owner"
FIND_DATASET = """query($q: String!) { search(input: {type: DATASET, query: $q, start: 0, count: 10})
  { searchResults { entity { urn } } } }"""
MEMBERSHIPS = """query($u: String!) { corpUser(urn: $u) { relationships(input: {types: ["IsMemberOfRole",
  "IsMemberOfGroup"], direction: OUTGOING, start: 0, count: 20}) { relationships { entity { urn } } } } }"""
PRODUCING_RUNS = """query($u: String!) { dataset(urn: $u) { lastIngested properties { description }
  runs(start: 0, count: 1, direction: OUTGOING) { total runs { name } } } }"""
DATASET_FIELDS = """editableProperties { description }
  ownership { owners { owner { ... on CorpUser { username } } } }
  glossaryTerms { terms { term { urn } } }"""


class GraphQLError(RuntimeError):
    """A GraphQL call returned errors."""


def graphql(session: httpx.Client, query: str, variables: Mapping[str, JsonValue] | None = None) -> httpx.Response:
    """Post a GraphQL document to the frontend."""
    return session.post(GRAPHQL, json={"query": query, "variables": dict(variables or {})})


def graphql_status(session: httpx.Client, query: str, variables: Mapping[str, JsonValue] | None = None) -> int:
    """Return the HTTP status, or the error code that GraphQL gives in a 200 response.

    Raises:
        GraphQLError: If an error has no code, such as a validation error. The message holds the error message.
    """
    response = graphql(session, query, variables)
    errors = response.json().get("errors") if response.status_code == httpx.codes.OK else None
    if not errors:
        return response.status_code
    code = (errors[0].get("extensions") or {}).get("code")
    if code is None:
        msg = f"GraphQL error: {errors[0].get('message')}"
        raise GraphQLError(msg)
    return int(code)


def graphql_data(
    session: httpx.Client, query: str, variables: Mapping[str, JsonValue] | None = None
) -> dict[str, JsonValue]:
    """Return the ``data`` of a GraphQL call.

    Raises:
        GraphQLError: If the call returns errors. The message holds the first error message only.
    """
    response = graphql(session, query, variables)
    response.raise_for_status()
    body = response.json()
    if body.get("errors"):
        msg = f"GraphQL error: {body['errors'][0].get('message')}"
        raise GraphQLError(msg)
    return body["data"]


def dataset_urn(session: httpx.Client, table: str) -> str:
    """Return the URN of the dataset whose name is the table, such as ``(...,gold.hr_employee,PROD)``.

    Raises:
        LookupError: If the search finds no dataset with that exact name.
    """
    hits = graphql_data(session, FIND_DATASET, {"q": table.rsplit(".", 1)[-1]})["search"]["searchResults"]
    urns = [hit["entity"]["urn"] for hit in hits if f",{table}," in hit["entity"]["urn"]]
    if not urns:
        msg = f"no dataset for {table} in DataHub"
        raise LookupError(msg)
    return str(urns[0])


def producing_runs(session: httpx.Client, table: str) -> dict[str, JsonValue]:
    """Return ``lastIngested``, the ingestion ``description``, the ``total`` and the newest ``runs`` of the dataset.

    The Dagster plugin emits a data process instance per step run, with the dataset as output.
    """
    urn = dataset_urn(session, table)
    dataset = graphql_data(session, PRODUCING_RUNS, {"u": urn})["dataset"]
    runs = dataset["runs"]
    description = (dataset.get("properties") or {}).get("description")
    return {
        "lastIngested": dataset["lastIngested"],
        "description": description,
        "total": runs["total"],
        "runs": runs["runs"],
    }


class DataHubProbe:
    """Operations of the spike on DataHub."""

    export_api = "POST /api/v2/graphql dataset(urn) and glossaryTerm(urn)"
    steward_role = "Editor"
    ingestion_workaround = "custom asset_keys_to_dataset_urn_converter; the plugin default skips two-part asset keys"

    def __init__(self, app: OidcApp, login_token: SecretStr, root: Credentials) -> None:
        """Store the OIDC app, the token of the Zitadel login client and the root login of DataHub."""
        self.app = app
        self.login_token = login_token
        self.root = root

    def login(self, user: Credentials) -> httpx.Client:
        """Sign in through the OIDC flow of the frontend and return a client with its session cookie."""
        client = httpx.Client(base_url=FRONTEND, timeout=TIMEOUT)
        browser_login(client, f"{FRONTEND}/authenticate?{urlencode({'redirect_uri': '/'})}", user, self.login_token)
        return client

    def whoami(self, session: httpx.Client) -> str:
        """Return the user name that DataHub gives the session."""
        return str(graphql_data(session, "{ me { corpUser { username } } }")["me"]["corpUser"]["username"])

    def bootstrap_login(self) -> httpx.Client:
        """Sign in as the DataHub root user with the form login.

        Raises:
            httpx.HTTPStatusError: If the root login fails.
        """
        client = httpx.Client(base_url=FRONTEND, timeout=TIMEOUT)
        response = client.post(
            "/logIn", json={"username": self.root.username, "password": self.root.password.get_secret_value()}
        )
        response.raise_for_status()
        return client

    def bootstrap(self, admin: httpx.Client) -> str:
        """Create a personal access token for the root user and return it."""
        query = """mutation($input: CreateAccessTokenInput!) { createAccessToken(input: $input) { accessToken } }"""
        data = graphql_data(
            admin,
            query,
            {
                "input": {
                    "type": "PERSONAL",
                    "actorUrn": f"{URN_USER}{self.root.username}",
                    "duration": "ONE_DAY",
                    "name": "catalog-spike",
                }
            },
        )
        return str(data["createAccessToken"]["accessToken"])

    def assign_roles(self, admin: httpx.Client, users: Mapping[str, str]) -> str | None:  # noqa: ARG002
        """Give each user without its role that role as root.

        Returns:
            ``role set by hand`` with the groups that the SSO login gave the users, or None if no role was set.
        """
        root = self.bootstrap_login()
        query = "mutation($input: BatchAssignRoleInput!) { batchAssignRole(input: $input) }"
        manual = False
        groups: set[str] = set()
        for name, label in users.items():
            found = graphql_data(root, MEMBERSHIPS, {"u": f"{URN_USER}{name}"})["corpUser"]["relationships"]
            urns = {str(r["entity"]["urn"]) for r in found["relationships"]}
            groups |= {urn for urn in urns if urn.startswith(URN_GROUP)}
            if ROLE_BY_LABEL[label] in urns:
                continue
            graphql_data(root, query, {"input": {"roleUrn": ROLE_BY_LABEL[label], "actors": [f"{URN_USER}{name}"]}})
            manual = True
        if not manual:
            return None
        return (
            "role set by hand, because DataHub maps no OIDC claim to a role; "
            f"groups from the Zitadel roles claim: {', '.join(sorted(groups)) or 'none'}"
        )

    def ingestion_marker(self, admin: httpx.Client, table: str) -> str:
        """Return the name of the newest run that produced the dataset, which holds the Dagster run id, or ``none``."""
        latest = producing_runs(admin, table)["runs"]
        return str(latest[0]["name"]) if latest else "none"

    def ingestion_info(self, admin: httpx.Client, table: str) -> str:
        """Return ``lastIngested``, the ingestion description, the number of producing runs and the newest one."""
        runs = producing_runs(admin, table)
        latest = runs["runs"][0]["name"] if runs["runs"] else "none"
        return (
            f"lastIngested={runs['lastIngested']} ingestion description={runs['description']} "
            f"runs={runs['total']} latest={latest}"
        )

    def versions(self, admin: httpx.Client) -> str:
        """Return the application version of DataHub."""
        return str(graphql_data(admin, "{ appConfig { appVersion } }")["appConfig"]["appVersion"])

    def wait_for_table(self, admin: httpx.Client, table: str) -> None:
        """Poll until the search finds the dataset.

        Raises:
            TimeoutError: If the dataset does not appear.
        """
        for _ in range(WAIT_TRIES):
            try:
                dataset_urn(admin, table)
            except LookupError:
                time.sleep(WAIT_SECONDS)
            else:
                return
        msg = f"table {table} not in DataHub after {WAIT_TRIES * WAIT_SECONDS:.0f} s"
        raise TimeoutError(msg)

    def read_table(self, session: httpx.Client, table: str) -> CatalogTable:
        """Read the editable description, the owners and the glossary terms."""
        urn = dataset_urn(session, table)
        data = graphql_data(session, f"query($u: String!) {{ dataset(urn: $u) {{ {DATASET_FIELDS} }} }}", {"u": urn})
        dataset = data["dataset"]
        editable = dataset.get("editableProperties") or {}
        return CatalogTable(
            description=editable.get("description"),
            owners=[o["owner"]["username"] for o in (dataset.get("ownership") or {}).get("owners", [])],
            glossary_terms=[
                t["term"]["urn"].removeprefix(URN_TERM) for t in (dataset.get("glossaryTerms") or {}).get("terms", [])
            ],
        )

    def edit_table(self, session: httpx.Client, table: str, change: CatalogTable) -> int:
        """Set the description, and the owners and terms that the change names. Return the first status that is not 200."""
        urn = dataset_urn(session, table)
        calls = [
            (
                "mutation($i: DescriptionUpdateInput!) { updateDescription(input: $i) }",
                {"i": {"description": change.description, "resourceUrn": urn}},
            ),
            *(
                (
                    "mutation($i: AddOwnerInput!) { addOwner(input: $i) }",
                    {
                        "i": {
                            "ownerUrn": f"{URN_USER}{owner}",
                            "resourceUrn": urn,
                            "ownerEntityType": "CORP_USER",
                            "ownershipTypeUrn": TECHNICAL_OWNER,
                        }
                    },
                )
                for owner in change.owners
            ),
        ]
        if change.glossary_terms:
            calls.append(
                (
                    "mutation($i: AddTermsInput!) { addTerms(input: $i) }",
                    {"i": {"termUrns": [f"{URN_TERM}{t}" for t in change.glossary_terms], "resourceUrn": urn}},
                )
            )
        for query, variables in calls:
            code = graphql_status(session, query, variables)
            if code != httpx.codes.OK:
                return code
        return httpx.codes.OK

    def ensure_glossary_term(self, session: httpx.Client, glossary: str, term: str) -> int:
        """Create the glossary node and the term."""
        code = graphql_status(
            session,
            "mutation($i: CreateGlossaryEntityInput!) { createGlossaryNode(input: $i) }",
            {"i": {"id": glossary, "name": glossary}},
        )
        if code != httpx.codes.OK:
            return code
        return graphql_status(
            session,
            "mutation($i: CreateGlossaryEntityInput!) { createGlossaryTerm(input: $i) }",
            {"i": {"id": f"{glossary}.{term}", "name": term, "parentNode": f"{URN_NODE}{glossary}"}},
        )

    def asset_checks(self, session: httpx.Client, table: str) -> list[str]:
        """Return the description or URN of each assertion on the dataset."""
        urn = dataset_urn(session, table)
        query = """query($u: String!) { dataset(urn: $u) { assertions(start: 0, count: 50)
          { assertions { urn info { description } } } } }"""
        found = graphql_data(session, query, {"u": urn})["dataset"]["assertions"]["assertions"]
        return [str((a.get("info") or {}).get("description") or a["urn"]) for a in found]

    def import_contract(self, session: httpx.Client, table: str, source: Path) -> None:  # noqa: ARG002
        """Return None, because DataHub has no ODCS import in its GraphQL API."""
        return

    def contract_fields(self, session: httpx.Client, table: str) -> list[str]:
        """Return the assertion URNs of the data contract of the dataset, or an empty list without a contract."""
        urn = dataset_urn(session, table)
        query = """query($u: String!) { dataset(urn: $u) { contract { properties
          { schema { assertion { urn } } freshness { assertion { urn } } dataQuality { assertion { urn } } } } } }"""
        contract = graphql_data(session, query, {"u": urn})["dataset"].get("contract")
        if not contract:
            return []
        properties = contract["properties"]
        return [
            str(item["assertion"]["urn"])
            for kind in ("schema", "freshness", "dataQuality")
            for item in properties.get(kind) or []
        ]

    def export(self, session: httpx.Client, table: str, target: Path) -> Path:
        """Write the dataset and the glossary term to the target file."""
        urn = dataset_urn(session, table)
        dataset = graphql_data(
            session,
            f"query($u: String!) {{ dataset(urn: $u) {{ urn properties {{ name description }} {DATASET_FIELDS} }} }}",
            {"u": urn},
        )
        term = graphql_data(
            session,
            "query($u: String!) { glossaryTerm(urn: $u) { urn properties { name description } } }",
            {"u": f"{URN_TERM}{TERM_FQN}"},
        )
        target.write_text(dump({"table": dataset["dataset"], "glossary": term["glossaryTerm"]}))
        return target
